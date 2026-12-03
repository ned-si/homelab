#!/usr/bin/env python3
"""Live check: one Paperless member cannot see another member's documents.

Run inside the Paperless pod, over the tailnet:

    kubectl -n paperless exec -i deploy/paperless -c paperless -- \\
      python3 - < scripts/paperless-isolation-check.py

Through the ORM it creates the throwaway accounts isolation-a, isolation-b
(both in `members`) and isolation-r (`members` and `readers`), each with an
API token held in memory, then runs the cases of the spec through the REST
API at http://localhost:8000. Nothing leaves the pod and only the case table
is printed: statuses and counts, never a name, title or token.

Cleanup, always: A deletes its document (and empties it from the trash) and
its correspondent through the API; then the rows the three accounts still
own are counted. Leftovers keep the accounts, so nothing becomes ownerless.
Exit 0 when every case passed and the cleanup is complete, 1 when a case
failed, 2 when the cleanup is incomplete or accounts of an earlier run exist.

Not during the nightly run (04:40 UTC) or a sync of `paperless`: apply.py
would take isolation-r out of `readers`. Needs Django, Pillow and img2pdf
(the Paperless image). Spec: .kiro/specs/paperless-personal-spaces
(design.md "The live check").
"""
from __future__ import annotations

import io
import json
import os
import secrets
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Optional

BASE = "http://localhost:8000"
API_VERSION = "10"
ACCOUNTS = {"a": "isolation-a", "b": "isolation-b", "r": "isolation-r"}
DEADLINE_SECONDS = 900
TASK_SECONDS = 600
SEARCH_SECONDS = 180
POLL_SECONDS = 5

# request(who, method, path, body=None, data=None, content_type=None) -> (status, payload)
Request = Callable[..., "tuple[int, Any]"]
# task_result(task_id) -> (status, document id or None), read through the ORM
TaskResult = Callable[[str], "tuple[Optional[str], Optional[int]]"]


def ok(status: int) -> bool:
    return 200 <= status < 300


def count(payload: Any) -> int:
    return payload.get("count", -1) if isinstance(payload, dict) else -1


def multipart(filename: str, title: str, pdf: bytes) -> tuple[bytes, str]:
    boundary = "isolation" + secrets.token_hex(12)
    parts = [
        f'--{boundary}\r\nContent-Disposition: form-data; name="title"\r\n\r\n{title}\r\n'.encode(),
        (f'--{boundary}\r\nContent-Disposition: form-data; name="document"; filename="{filename}"\r\n'
         "Content-Type: application/pdf\r\n\r\n").encode() + pdf + b"\r\n",
        f"--{boundary}--\r\n".encode(),
    ]
    return b"".join(parts), f"multipart/form-data; boundary={boundary}"


class Cases:
    """The case table: one row per case, failing rows kept with what was seen."""

    def __init__(self) -> None:
        self.rows: list[tuple[int, str, bool, str]] = []

    def check(self, number: int, who: str, passed: bool, seen: str) -> bool:
        self.rows.append((number, who, passed, seen))
        return passed

    def passed(self) -> bool:
        return bool(self.rows) and all(r[2] for r in self.rows)

    def table(self) -> str:
        lines = [f"{'#':>2}  {'as':<6} {'result':<6} seen"]
        lines += [f"{n:>2}  {who:<6} {'PASS' if p else 'FAIL':<6} {seen}" for n, who, p, seen in self.rows]
        return "\n".join(lines)


def run_cases(request: Request, task_result: TaskResult, ctx: dict, number: str, pdf: bytes,
              cases: Cases, created: dict,
              clock: Callable[[], float] = time.monotonic,
              sleep: Callable[[float], None] = time.sleep) -> None:
    """Run the 17 cases into `cases`; what A creates goes into `created` at once
    ("document", "correspondent"), so the cleanup finds it even after an error.

    `ctx` holds account and object ids read through the ORM: a, b, r, statement,
    finance and household (an editor's document without `private`, or None)."""
    deadline = clock() + DEADLINE_SECONDS

    def wait(seconds: float, probe: Callable[[], bool]) -> bool:
        end = min(clock() + seconds, deadline)
        while True:
            if probe():
                return True
            if clock() + POLL_SECONDS > end:
                return False
            sleep(POLL_SECONDS)

    # 1. A uploads; the file task is read through the ORM (members have no task view).
    data, ctype = multipart(f"isolation-{number}.pdf", f"isolation {number}", pdf)
    status, task_id = request("a", "POST", "/api/documents/post_document/", data=data, content_type=ctype)
    result: dict = {}

    def consumed() -> bool:
        result["status"], result["document"] = task_result(task_id)
        return result["status"] in ("success", "failure", "revoked")
    done = ok(status) and isinstance(task_id, str) and wait(TASK_SECONDS, consumed)
    doc = result.get("document") if done and result.get("status") == "success" else None
    if not cases.check(1, "A", doc is not None, f"{status}, task {result.get('status')}"):
        return
    created["document"] = doc
    path = f"/api/documents/{doc}/"

    # 2. Owned by A, filed by the shared taxonomy.
    status, body = request("a", "GET", path)
    body = body if isinstance(body, dict) else {}
    filed = body.get("owner") == ctx["a"] and body.get("document_type") == ctx["statement"] \
        and ctx["finance"] in (body.get("tags") or [])
    cases.check(2, "A", ok(status) and filed, f"{status}, owner A {body.get('owner') == ctx['a']}, "
                f"Statement {body.get('document_type') == ctx['statement']}, "
                f"finance {ctx['finance'] in (body.get('tags') or [])}")

    # 3. B cannot read, download or read the notes.
    seen = [request("b", "GET", path + suffix)[0] for suffix in ("", "download/", "notes/")]
    cases.check(3, "B", not any(ok(s) for s in seen), ", ".join(map(str, seen)))

    # 4. Full-text search and autocomplete: A finds it, B does not.
    query = "/api/documents/?" + urllib.parse.urlencode({"query": number, "fields": "id"})
    term = "/api/search/autocomplete/?" + urllib.parse.urlencode({"term": number[:6]})

    def found(who: str) -> tuple[int, bool]:
        hits = count(request(who, "GET", query)[1])
        words = request(who, "GET", term)[1]
        return hits, isinstance(words, list) and any(str(w).startswith(number[:6]) for w in words)
    a_found: dict = {}

    def a_finds() -> bool:
        a_found["hits"], a_found["word"] = found("a")
        return a_found["hits"] == 1 and a_found["word"]
    a_ok = wait(SEARCH_SECONDS, a_finds)
    b_hits, b_word = found("b")
    cases.check(4, "A, B", a_ok and b_hits == 0 and not b_word,
                f"A count {a_found['hits']} match {a_found['word']}; B count {b_hits} match {b_word}")

    # 5. The list path without full-text search.
    b_list = count(request("b", "GET", f"/api/documents/?id__in={doc}&fields=id")[1])
    cases.check(5, "B", b_list == 0, f"count {b_list}")

    # 6. B cannot delete it in bulk.
    status, _ = request("b", "POST", "/api/documents/bulk_edit/", {"documents": [doc], "method": "delete"})
    after = request("a", "GET", path)[0]
    cases.check(6, "B; A", not ok(status) and after == 200, f"{status}; {after}")

    # 7-9. A member's upload is not for `readers`; the household rule still is.
    status = request("r", "GET", path)[0]
    cases.check(7, "R", not ok(status), str(status))
    household = ctx.get("household")
    if household is None:
        cases.check(8, "R", False, "no editor's document without private")
        cases.check(9, "B", False, "no editor's document without private")
    else:
        status = request("r", "GET", f"/api/documents/{household}/?fields=id")[0]
        cases.check(8, "R", status == 200, str(status))
        status = request("b", "GET", f"/api/documents/{household}/?fields=id")[0]
        cases.check(9, "B", not ok(status), str(status))

    # 10-11. A's correspondent is A's only.
    name = f"isolation-{number}"
    status, body = request("a", "POST", "/api/correspondents/", {"name": name})
    body = body if isinstance(body, dict) else {}
    if ok(status) and "id" in body:
        created["correspondent"] = body["id"]
    cases.check(10, "A", status == 201 and body.get("owner") == ctx["a"],
                f"{status}, owner A {body.get('owner') == ctx['a']}")
    lookup = "/api/correspondents/?" + urllib.parse.urlencode({"name__iexact": name})
    counts = {who: count(request(who, "GET", lookup)[1]) for who in ("a", "b", "r")}
    cases.check(11, "A, B, R", counts == {"a": 1, "b": 0, "r": 0},
                f"A {counts['a']}, B {counts['b']}, R {counts['r']}")

    # 12-14. Share with B (view only), then take it back.
    def share(users: list) -> int:
        return request("a", "PATCH", path, {"set_permissions": {
            "view": {"users": users, "groups": []}, "change": {"users": [], "groups": []}}})[0]
    status = share([ctx["b"]])
    cases.check(12, "A", status == 200, str(status))
    read = request("b", "GET", path)[0]
    edit = request("b", "PATCH", path, {"title": f"isolation {number} b"})[0]
    cases.check(13, "B", read == 200 and not ok(edit), f"{read}; {edit}")
    status = share([])
    read = request("b", "GET", path)[0]
    cases.check(14, "A; B", status == 200 and not ok(read), f"{status}; {read}")

    # 15-17. No taxonomy writes, no share links, no file tasks; the share dialog's list.
    tag = request("b", "POST", "/api/tags/", {"name": name})[0]
    link = request("a", "POST", "/api/share_links/", {"document": doc})[0]
    cases.check(15, "B; A", tag == 403 and link == 403, f"{tag}; {link}")
    status = request("b", "GET", "/api/tasks/")[0]
    cases.check(16, "B", status == 403, str(status))
    status = request("a", "GET", "/api/users/?page_size=1")[0]
    cases.check(17, "A", status == 200, str(status))


def api_cleanup(request: Request, created: dict) -> list[str]:
    """A removes what it created; returns the calls that failed (paths without ids)."""
    failed = []
    doc = created.get("document")
    if doc is not None:
        if not ok(request("a", "DELETE", f"/api/documents/{doc}/")[0]):
            failed.append("DELETE document")
        if not ok(request("a", "POST", "/api/trash/", {"action": "empty", "documents": [doc]})[0]):
            failed.append("POST trash")
    if created.get("correspondent") is not None:
        if not ok(request("a", "DELETE", f"/api/correspondents/{created['correspondent']}/")[0]):
            failed.append("DELETE correspondent")
    return failed


def make_pdf(number: str) -> bytes:
    """The canary's page with a second line: `Kontoauszug` matches Statement and finance."""
    import img2pdf
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("L", (1240, 1754), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=140)
    for y, text in ((600, number), (800, "Kontoauszug")):
        left, _, right, _ = draw.textbbox((0, 0), text, font=font)
        draw.text(((1240 - (right - left)) / 2, y), text, fill=0, font=font)
    png = io.BytesIO()
    image.save(png, format="PNG", dpi=(150, 150))
    return img2pdf.convert(png.getvalue())


def http_request(tokens: dict) -> Request:
    def request(who: str, method: str, path: str, body: Any = None,
                data: bytes | None = None, content_type: str | None = None) -> tuple[int, Any]:
        headers = {"Authorization": f"Token {tokens[who]}",
                   "Accept": f"application/json; version={API_VERSION}"}
        if body is not None:
            data, content_type = json.dumps(body).encode(), "application/json"
        if content_type:
            headers["Content-Type"] = content_type
        req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                status, raw = resp.status, resp.read()
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read()
        except (urllib.error.URLError, OSError):
            return 0, None
        try:
            return status, json.loads(raw) if raw.strip() else None
        except ValueError:
            return status, None
    return request


def main() -> int:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "paperless.settings")
    import django
    django.setup()
    from django.contrib.auth.models import Group, User
    from documents.models import Correspondent, Document, DocumentType, Note, PaperlessTask, \
        ShareLink, Tag
    from rest_framework.authtoken.models import Token

    if User.objects.filter(username__in=ACCOUNTS.values()).exists():
        print("FAIL: isolation accounts of an earlier run exist; remove their objects, then the accounts")
        return 2
    # Every lookup that can fail runs before the accounts exist.
    members, readers = Group.objects.get(name="members"), Group.objects.get(name="readers")
    ctx = {"statement": DocumentType.objects.get(name="Statement").id,
           "finance": Tag.objects.get(name="finance").id,
           "household": Document.objects.filter(owner__groups__name="editors")
           .exclude(tags__name="private").order_by("id").values_list("id", flat=True).first()}
    users, tokens = {}, {}
    for who, username in ACCOUNTS.items():
        account = User.objects.create_user(username=username)
        account.groups.add(members, *([readers] if who == "r" else []))
        users[who] = account
        tokens[who] = Token.objects.create(user=account).key
        ctx[who] = account.id

    def task_result(task_id: str) -> tuple[Optional[str], Optional[int]]:
        task = PaperlessTask.objects.filter(task_id=task_id).first()
        if task is None:
            return None, None
        return task.status, (task.result_data or {}).get("document_id")

    request = http_request(tokens)
    number = str(secrets.randbelow(9 * 10**11) + 10**11)
    cases, created = Cases(), {}
    try:
        run_cases(request, task_result, ctx, number, make_pdf(number), cases, created)
    except Exception as exc:  # the cleanup below runs whatever failed
        cases.check(0, "-", False, f"stopped: {type(exc).__name__}")
    print(cases.table())

    failed = api_cleanup(request, created)
    owned = list(users.values())
    upload_task = PaperlessTask.objects.filter(owner=users["a"],
                                               task_type=PaperlessTask.TaskType.CONSUME_FILE)
    leftovers = {
        "documents": Document.global_objects.filter(owner__in=owned).count(),
        "correspondents": Correspondent.objects.filter(owner__in=owned).count(),
        "notes": Note.global_objects.filter(user__in=owned).count(),
        "tags": Tag.objects.filter(owner__in=owned).count(),
        "share links": ShareLink.global_objects.filter(owner__in=owned).count(),
        "tasks": PaperlessTask.objects.filter(owner__in=owned)
                                      .exclude(pk__in=upload_task.values("pk")).count(),
    }
    if failed or any(leftovers.values()):
        # Document.owner and PaperlessTask.owner are SET_NULL: deleting the
        # accounts now would make the leftovers visible to every member.
        print("cleanup: INCOMPLETE; " + ", ".join(failed + [f"{v} {k}" for k, v in leftovers.items() if v])
              + "; the isolation accounts are kept")
        return 2
    upload_task.delete()
    for account in owned:
        account.delete()
    print("cleanup: complete")
    return 0 if cases.passed() else 1


if __name__ == "__main__":
    sys.exit(main())
