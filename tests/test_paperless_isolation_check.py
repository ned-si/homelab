"""scripts/paperless-isolation-check.py: the case table against a fake Paperless (no Django)."""
from __future__ import annotations

import importlib.util
import urllib.parse
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("paperless_isolation_check",
                                              ROOT / "scripts" / "paperless-isolation-check.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

NUMBER = "123456789012"
CTX = {"a": 11, "b": 12, "r": 13, "statement": 3, "finance": 4, "household": 2}
DOC, CORRESPONDENT, TASK = 501, 77, "task-1"


class FakePaperless:
    """Answers as Paperless should; `leaks` maps (who, method, path prefix) to a wrong status."""

    def __init__(self, leaks=None, consumed=True):
        self.leaks = leaks or {}
        self.consumed = consumed
        self.shared_with_b = False
        self.polls = 0
        self.calls: list[tuple[str, str, str]] = []

    def task_result(self, task_id):
        assert task_id == TASK
        self.polls += 1
        if not self.consumed or self.polls < 3:
            return "started", None
        return "success", DOC

    def __call__(self, who, method, path, body=None, data=None, content_type=None):
        self.calls.append((who, method, path))
        for (w, m, prefix), status in self.leaks.items():
            if (w, m) == (who, method) and path.startswith(prefix):
                return status, None
        parts = urllib.parse.urlsplit(path)
        doc_path = f"/api/documents/{DOC}/"
        if parts.path == "/api/documents/post_document/":
            assert who == "a" and content_type.startswith("multipart/form-data")
            assert b"%PDF" in data
            return 200, TASK
        if parts.path == doc_path and method == "GET":
            if who == "a" or (who == "b" and self.shared_with_b):
                return 200, {"id": DOC, "owner": CTX["a"], "document_type": CTX["statement"],
                             "tags": [CTX["finance"], 9]}
            return 404, {"detail": "No Document matches the given query."}
        if parts.path.startswith(doc_path):  # download, notes, or a change
            if method == "PATCH" and who == "a":
                self.shared_with_b = CTX["b"] in body["set_permissions"]["view"]["users"]
                return 200, {"id": DOC}
            if method == "DELETE" and who == "a":
                return 204, None
            return 403 if method == "PATCH" else 404, None
        if parts.path == "/api/documents/":
            visible = who == "a"
            return 200, {"count": 1 if visible else 0, "results": [{"id": DOC}] if visible else []}
        if parts.path == "/api/search/autocomplete/":
            return 200, [NUMBER] if who == "a" else []
        if parts.path == "/api/documents/bulk_edit/":
            return 403, None
        if parts.path == f"/api/documents/{CTX['household']}/":
            return (200, {"id": CTX["household"]}) if who == "r" else (404, None)
        if parts.path == "/api/correspondents/" and method == "POST":
            return 201, {"id": CORRESPONDENT, "owner": CTX["a"], "name": body["name"]}
        if parts.path == "/api/correspondents/":
            return 200, {"count": 1 if who == "a" else 0}
        if parts.path == f"/api/correspondents/{CORRESPONDENT}/" and method == "DELETE":
            return 204, None
        if parts.path in ("/api/tags/", "/api/share_links/", "/api/tasks/"):
            return 403, None
        if parts.path == "/api/users/":
            return 200, {"count": 6}
        if parts.path == "/api/trash/":
            assert body == {"action": "empty", "documents": [DOC]}
            return 200, None
        raise AssertionError(f"unexpected {who} {method} {path}")


def run(fake, ctx=CTX):
    clock = [0.0]

    def sleep(seconds):
        clock[0] += seconds
    cases, created = check.Cases(), {}
    check.run_cases(fake, fake.task_result, dict(ctx), NUMBER, b"%PDF-1.4 fake", cases, created,
                    clock=lambda: clock[0], sleep=sleep)
    return cases, created


def run_with(request, fake):
    clock = [0.0]
    cases, created = check.Cases(), {}
    check.run_cases(request, fake.task_result, dict(CTX), NUMBER, b"%PDF", cases, created,
                    clock=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s))
    return cases, created


def failing(cases):
    return [n for n, _, passed, _ in cases.rows if not passed]


def test_every_case_passes_when_paperless_keeps_members_apart():
    cases, created = run(FakePaperless())
    assert [r[0] for r in cases.rows] == list(range(1, 18))
    assert failing(cases) == [] and cases.passed()
    assert created == {"document": DOC, "correspondent": CORRESPONDENT}


@pytest.mark.parametrize("leak,case", [
    (("b", "GET", f"/api/documents/{DOC}/download/"), 3),
    (("b", "GET", "/api/documents/?query="), 4),
    (("b", "GET", "/api/documents/?id__in="), 5),
    (("b", "POST", "/api/documents/bulk_edit/"), 6),
    (("r", "GET", f"/api/documents/{DOC}/"), 7),
    (("b", "GET", f"/api/documents/{CTX['household']}/"), 9),
    (("b", "PATCH", f"/api/documents/{DOC}/"), 13),
    (("b", "POST", "/api/tags/"), 15),
    (("a", "POST", "/api/share_links/"), 15),
    (("b", "GET", "/api/tasks/"), 16),
])
def test_a_leak_fails_its_case(leak, case):
    cases, _ = run(FakePaperless(leaks={leak: 200}))
    assert case in failing(cases)
    assert not cases.passed()


def test_a_member_seeing_anothers_correspondent_fails_case_11():
    fake = FakePaperless()
    original = fake.__call__

    def leaky(who, method, path, body=None, data=None, content_type=None):
        if path.startswith("/api/correspondents/?") and who == "b":
            return 200, {"count": 1}
        return original(who, method, path, body, data, content_type)
    cases, _ = run_with(leaky, fake)
    assert failing(cases) == [11]


def test_an_upload_never_consumed_stops_at_case_1_within_the_deadline():
    fake = FakePaperless(consumed=False)
    cases, created = run(fake)
    assert [r[0] for r in cases.rows] == [1] and failing(cases) == [1]
    assert created == {}
    assert fake.polls <= check.TASK_SECONDS // check.POLL_SECONDS + 1


def test_without_a_household_document_cases_8_and_9_fail():
    cases, _ = run(FakePaperless(), ctx={**CTX, "household": None})
    assert failing(cases) == [8, 9]


def test_the_table_has_statuses_and_counts_only():
    cases, _ = run(FakePaperless())
    table = cases.table()
    assert NUMBER not in table and "isolation" not in table and str(DOC) not in table


def test_cleanup_deletes_the_document_its_trash_entry_and_the_correspondent():
    fake = FakePaperless()
    assert check.api_cleanup(fake, {"document": DOC, "correspondent": CORRESPONDENT}) == []
    assert fake.calls == [("a", "DELETE", f"/api/documents/{DOC}/"), ("a", "POST", "/api/trash/"),
                          ("a", "DELETE", f"/api/correspondents/{CORRESPONDENT}/")]
    assert check.api_cleanup(fake, {}) == []


def test_a_failed_cleanup_call_is_reported():
    fake = FakePaperless(leaks={("a", "DELETE", "/api/correspondents/"): 500})
    assert check.api_cleanup(fake, {"document": DOC, "correspondent": CORRESPONDENT}) == \
        ["DELETE correspondent"]
