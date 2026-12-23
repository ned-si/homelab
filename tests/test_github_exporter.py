"""platform/github-exporter/exporter.py: collect() against canned API answers."""
from __future__ import annotations

import importlib.util
import re
import time
import urllib.error
from datetime import datetime, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SRC = REPO / "platform" / "github-exporter" / "exporter.py"


def load():
    spec = importlib.util.spec_from_file_location("github_exporter", SRC)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def iso(offset: float) -> str:
    return datetime.fromtimestamp(time.time() - offset, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def run(name, conclusion, branch, age, duration):
    return {"name": name, "status": "completed", "conclusion": conclusion, "head_branch": branch,
            "event": "push", "created_at": iso(age), "run_started_at": iso(age),
            "updated_at": iso(age - duration)}


def pr(number, login, created_age, closed_age=None, merged=False, labels=()):
    return {"number": number, "user": {"login": login}, "head": {"ref": f"b{number}"}, "draft": False,
            "created_at": iso(created_age), "closed_at": iso(closed_age) if closed_age is not None else None,
            "merged_at": iso(closed_age) if merged else None, "labels": [{"name": n} for n in labels]}


ANSWERS = {
    "/workflows?": {"workflows": [{"id": 1, "name": "ci", "state": "active", "path": ".github/workflows/ci.yaml"},
                                  {"id": 2, "name": "graph", "state": "active", "path": "dynamic/x"}]},
    "/workflows/1/runs": {"workflow_runs": [run("ci", "success", "main", 100, 60),
                                            run("ci", "failure", "feat", 50, 30),
                                            run("ci", "cancelled", "feat", 200, 5)]},
    "state=open": [pr(7, "renovate[bot]", 3600), pr(8, "someone", 60, labels=("auto-rollback",))],
    "state=closed": [pr(5, "renovate[bot]", 7200, 3600, merged=True),
                     pr(4, "renovate[bot]", 7200, 3600),
                     pr(3, "someone", 7200, 3600, merged=True, labels=("auto-rollback",)),
                     pr(2, "someone", 90 * 86400, 60 * 86400, merged=True)],
    "/issues": [{"title": "Dependency Dashboard",
                 "body": "## Open\n - [ ] <!-- rebase-branch=a -->a\n - [ ] <!-- rebase-branch=b -->b\n"
                         "## Rate-Limited\n - [ ] <!-- unlimit-branch=c -->c\n---\n - [ ] <!-- manual job -->Check"}],
}


def fake_get(path):
    for key in sorted(ANSWERS, key=lambda k: k != "/issues"):  # issues first: its query has state=open
        value = ANSWERS[key]
        if key in path:
            return value, {"X-RateLimit-Remaining": "42"}
    raise AssertionError(path)


def metrics(text: str) -> dict[str, float]:
    out = {}
    for line in text.splitlines():
        if line and not line.startswith("#"):
            name, value = line.rsplit(" ", 1)
            out[name] = float(value)
    return out


def test_collect():
    mod = load()
    mod.get = fake_get
    text = mod.collect()
    m = metrics(text)
    assert m['github_workflow_runs{conclusion="success",workflow="ci"}'] == 1
    assert m['github_workflow_runs{conclusion="failure",workflow="ci"}'] == 1
    assert m['github_workflow_last_success{conclusion="failure",event="push",scope="any",workflow="ci"}'] == 0
    assert m['github_workflow_last_success{conclusion="success",event="push",scope="main",workflow="ci"}'] == 1
    assert m['github_workflow_last_run_duration_seconds{scope="main",workflow="ci"}'] == 60
    assert not any("graph" in k for k in m)
    assert m['github_pull_requests_open{author="renovate"}'] == 1
    assert m['github_pull_requests_closed_30d{author="renovate",state="merged"}'] == 1
    assert m['github_pull_requests_closed_30d{author="renovate",state="closed"}'] == 1
    assert m['github_pull_requests_closed_30d{author="other",state="merged"}'] == 1
    assert m["github_auto_rollback_pull_requests_30d"] == 1
    assert m["github_auto_rollback_pull_requests_open"] == 1
    assert m['github_renovate_dashboard_entries{section="Open"}'] == 2
    assert m['github_renovate_dashboard_entries{section="Rate-Limited"}'] == 1
    assert m["github_ratelimit_remaining"] == 42


def wf_run(name, run_id, age, event, title, branch="main", conclusion="success"):
    return dict(run(name, conclusion, branch, age, 60), id=run_id, event=event, display_title=title,
                html_url=f"https://github.com/o/r/actions/runs/{run_id}")


EVENTS = {
    "/workflows?": {"workflows": [
        # Disabled for a planned window: its history still counts.
        {"id": 3, "name": "auto-rollback", "state": "disabled_manually", "path": ".github/workflows/auto-rollback.yaml"},
        {"id": 4, "name": "tofu", "state": "active", "path": ".github/workflows/tofu.yaml"}]},
    "/workflows/3/runs": {"workflow_runs": [
        wf_run("auto-rollback", 11, 600, "repository_dispatch", "auto-rollback home"),
        wf_run("auto-rollback", 12, 700, "repository_dispatch", "auto-rollback mealie"),
        wf_run("auto-rollback", 13, 10 * 86400, "repository_dispatch", "auto-rollback old")]},
    "/workflows/4/runs": {"workflow_runs": [
        wf_run("tofu", 21, 900, "schedule", "tofu"),
        wf_run("tofu", 22, 300, "pull_request", "tofu", branch="feat"),
        wf_run("tofu", 23, 1200, "push", "tofu", conclusion="failure")]},
    "/runs/11/jobs": {"jobs": [{"name": "decide", "conclusion": "success"}, {"name": "act", "conclusion": "success"}]},
    "/runs/12/jobs": {"jobs": [{"name": "decide", "conclusion": "success"}, {"name": "act", "conclusion": "skipped"}]},
    "/runs/21/jobs": {"jobs": [{"name": "plan", "conclusion": "success", "steps": []},
                               {"name": "apply", "conclusion": "success",
                                "steps": [{"name": "Drift corrected", "conclusion": "success"}]}]},
    "/runs/23/jobs": {"jobs": [{"name": "plan", "conclusion": "failure", "steps": []}]},
    "/issues": [],
    "state=open": [],
    "state=closed": [
        dict(pr(9, "renovate[bot]", 7200, 3600, merged=True), title="chore(deps): update x", html_url="https://github.com/o/r/pull/9"),
        dict(pr(10, "someone", 7200, 600, merged=True, labels=("auto-rollback",)),
             title="revert: feat(home): y (auto)", html_url="https://github.com/o/r/pull/10"),
        dict(pr(8, "someone", 30 * 86400, 20 * 86400, merged=True), title="feat(old): z", html_url="https://github.com/o/r/pull/8")],
}


def events_get(path):
    for key in sorted(EVENTS, key=lambda k: k != "/issues"):
        if key in path:
            return EVENTS[key], {"X-RateLimit-Remaining": "40"}
    raise AssertionError(path)


def event_labels(text: str) -> list[dict[str, str]]:
    out = []
    for line in text.splitlines():
        if line.startswith("automation_event_timestamp_seconds{"):
            out.append(dict(re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', line)))
    return out


def test_automation_events_from_github(tmp_path):
    mod = load()
    mod.get = events_get
    mod.SA_DIR = str(tmp_path / "none")
    ev = {(e["kind"], e["app"], e["result"]): e for e in event_labels(mod.collect())}
    assert ev[("renovate", "deps", "merged")]["what"] == "#9 chore(deps): update x"
    assert ev[("renovate", "deps", "merged")]["url"] == "https://github.com/o/r/pull/9"
    assert ("auto-rollback", "home", "merged") in ev
    assert ev[("auto-rollback", "home", "reverted")]["url"] == "https://github.com/o/r/actions/runs/11"
    assert ("auto-rollback", "mealie", "not reverted") in ev
    assert ("tofu-drift", "aws", "drift corrected") in ev
    assert ("tofu-apply", "aws", "failed") in ev
    # Older than the window, or a pull request's plan: not on the timeline.
    assert not any(e["app"] in ("old",) for e in ev.values())
    assert sum(1 for k in ev if k[0].startswith("tofu")) == 2


def test_jobs_reads_are_budgeted(tmp_path):
    mod = load()
    mod.get = events_get
    mod.SA_DIR = str(tmp_path / "none")
    mod.JOBS_PER_CYCLE = 1
    ev = {(e["kind"], e["app"], e["result"]) for e in event_labels(mod.collect())}
    # The newest run gets its jobs read; the next successful one says success
    # until a later collection, and a failed run is failed either way.
    assert ("auto-rollback", "home", "reverted") in ev
    assert ("auto-rollback", "mealie", "success") in ev
    assert ("tofu-drift", "aws", "success") in ev
    assert ("tofu-apply", "aws", "failed") in ev
    ev = {(e["kind"], e["app"], e["result"]) for e in event_labels(mod.collect())}
    assert ("auto-rollback", "mealie", "not reverted") in ev


def test_argocd_and_silence_events():
    mod = load()
    now = time.time()
    o = mod.Out()
    mod.argocd_events(o, {"items": [{"metadata": {"name": "mealie"}, "status": {
        "history": [{"deployedAt": iso(600), "revision": "a" * 40, "initiatedBy": {"automated": True}},
                    {"deployedAt": iso(400), "revisions": ["92.9.0", "c" * 40], "initiatedBy": {}},
                    # The same revision synced again: one series, not two.
                    {"deployedAt": iso(300), "revision": "a" * 40, "initiatedBy": {"automated": True}}],
        "operationState": {"phase": "Failed", "finishedAt": iso(60),
                           "syncResult": {"revisions": ["92.9.0", "b" * 40]}}}}]}, now)
    mod.silence_events(o, [{"startsAt": "2000-01-01T00:00:00.000Z", "endsAt": "2000-01-01T01:00:00.000Z",
                            "comment": "too old", "matchers": [], "status": {"state": "expired"}},
                           {"startsAt": iso(3600).replace("Z", ".276Z"), "endsAt": iso(0),
                            "comment": "maintenance: restart, PR #1",
                            "matchers": [{"name": "namespace", "value": "immich", "isEqual": True}],
                            "status": {"state": "expired"}}], now)
    ev = event_labels(o.text())
    assert {"source": "argocd", "kind": "sync", "app": "mealie", "what": "sync aaaaaaa", "result": "deployed",
            "url": "https://github.com/ned-si/homelab/commit/" + "a" * 40} in ev
    assert any(e["what"] == "sync ccccccc (manual)" for e in ev)
    assert {"source": "argocd", "kind": "sync", "app": "mealie", "what": "sync bbbbbbb", "result": "failed",
            "url": "https://argo.lilalala.com/applications/argo/mealie"} in ev
    assert {"source": "alertmanager", "kind": "silence", "app": "immich", "what": "maintenance: restart, PR #1 (1.0 h)",
            "result": "expired", "url": ""} in ev
    assert len(ev) == 4


def test_families_are_contiguous():
    mod = load()
    mod.get = fake_get
    seen, last = set(), None
    for line in mod.collect().splitlines():
        if line.startswith("#"):
            continue
        name = re.match(r"[a-z_0-9]+", line).group(0)
        if name != last:
            assert name not in seen, f"{name} split across the output"
            seen.add(name)
            last = name


def scan_run(run_id, age, conclusion="success", event="schedule", branch="main"):
    return wf_run("vuln-scan", run_id, age, event, "vuln-scan", branch=branch, conclusion=conclusion)


def scan_jobs(scan="success", classify="success", tracked="skipped"):
    return {"jobs": [{"name": "Vulnerability scan", "conclusion": "success", "steps": [
        {"name": "Scan", "conclusion": scan},
        {"name": "Classify", "conclusion": classify},
        {"name": "Tracked by Renovate", "conclusion": tracked},
        {"name": None, "conclusion": "success"}]}]}


def scan_get(runs, jobs, calls, annotations=None):
    answers = {"/workflows?": {"workflows": [
                   {"id": 5, "name": "vuln-scan", "state": "active", "path": ".github/workflows/vuln-scan.yaml"}]},
               "/workflows/5/runs": {"workflow_runs": runs},
               "/issues": [], "state=open": [], "state=closed": []}

    def get(path):
        m = re.search(r"/check-runs/(\d+)/annotations", path)
        if m:
            calls.append(f"annotations {m.group(1)}")
            answer = (annotations or {})[int(m.group(1))]
            if isinstance(answer, Exception):
                raise answer
            return answer, {}
        m = re.search(r"/runs/(\d+)/jobs", path)
        if m:
            calls.append(int(m.group(1)))
            answer = jobs[int(m.group(1))]
            if isinstance(answer, Exception):
                raise answer
            return answer, {}
        for key in sorted(answers, key=lambda k: k != "/issues"):
            if key in path:
                return answers[key], {"X-RateLimit-Remaining": "40"}
        raise AssertionError(path)
    return get


def steps(text: str, view: str) -> set[tuple[str, str, str]]:
    out = set()
    for line in text.splitlines():
        if line.startswith("github_workflow_run_step{"):
            lab = dict(re.findall(r'(\w+)="((?:[^"\\]|\\.)*)"', line))
            assert lab["workflow"] == "vuln-scan" and line.endswith(" 1")
            if lab["run"] == view:
                out.add((lab["job"], lab["step"], lab["conclusion"]))
    return out


def scan_collect(mod, runs, jobs, calls=None):
    mod.get = scan_get(runs, jobs, [] if calls is None else calls)
    return mod.collect()


JOB = "Vulnerability scan"


def test_step_series_of_the_newest_run():
    mod = load()
    runs = [scan_run(101, 3600), scan_run(100, 90000), {**scan_run(102, 60), "status": "in_progress"}]
    text = scan_collect(mod, runs, {101: scan_jobs(tracked="success"), 100: scan_jobs()})
    want = {(JOB, "Scan", "success"), (JOB, "Classify", "success"), (JOB, "Tracked by Renovate", "success")}
    assert steps(text, "latest") == want
    assert steps(text, "classified") == want
    m = metrics(text)
    assert m['github_workflow_last_complete_run_timestamp_seconds{workflow="vuln-scan"}'] == mod.started(runs[0])


def test_failed_classify_keeps_classified_on_the_older_run():
    mod = load()
    jobs = {102: scan_jobs(classify="failure"), 101: scan_jobs(tracked="success")}
    text = scan_collect(mod, [scan_run(102, 60, "failure"), scan_run(101, 3600)], jobs)
    assert (JOB, "Classify", "failure") in steps(text, "latest")
    assert (JOB, "Tracked by Renovate", "success") in steps(text, "classified")


def test_cancelled_and_timed_out_runs_count():
    for concl in ("cancelled", "timed_out"):
        mod = load()
        jobs = {102: scan_jobs(scan="cancelled", classify="cancelled"), 101: scan_jobs()}
        text = scan_collect(mod, [scan_run(102, 60, concl), scan_run(101, 3600)], jobs)
        assert (JOB, "Scan", "cancelled") in steps(text, "latest")
        assert (JOB, "Classify", "success") in steps(text, "classified")
        m = metrics(text)
        assert m['github_workflow_last_complete_run_timestamp_seconds{workflow="vuln-scan"}'] == mod.ts(iso(60))


def test_run_without_steps_publishes_the_run_conclusion():
    mod = load()
    jobs = {102: {"jobs": []}, 101: scan_jobs()}
    text = scan_collect(mod, [scan_run(102, 60, "startup_failure"), scan_run(101, 3600)], jobs)
    assert steps(text, "latest") == {("(run)", "(run)", "startup_failure")}
    assert (JOB, "Classify", "success") in steps(text, "classified")


def test_skipped_and_pull_request_runs_are_ignored():
    mod = load()
    calls = []
    runs = [scan_run(103, 30, "skipped"), scan_run(102, 60, "failure", event="pull_request", branch="feat"),
            scan_run(101, 3600)]
    text = scan_collect(mod, runs, {101: scan_jobs()}, calls)
    assert calls == [101]
    assert (JOB, "Scan", "success") in steps(text, "latest")
    m = metrics(text)
    assert m['github_workflow_last_complete_run_timestamp_seconds{workflow="vuln-scan"}'] == mod.ts(iso(3600))


def test_unread_runs_keep_the_previous_series():
    mod = load()
    jobs = {101: scan_jobs(tracked="success"), 102: scan_jobs(scan="failure", classify="skipped")}
    scan_collect(mod, [scan_run(101, 3600)], jobs)
    mod.STEP_JOBS_PER_CYCLE = 0
    text = scan_collect(mod, [scan_run(102, 60, "failure"), scan_run(101, 3600)], jobs)
    assert (JOB, "Tracked by Renovate", "success") in steps(text, "latest")
    assert (JOB, "Tracked by Renovate", "success") in steps(text, "classified")
    # A failed read: logged, retried next cycle, the previous series stay.
    mod.STEP_JOBS_PER_CYCLE = 2
    jobs[102] = urllib.error.HTTPError("u", 502, "bad gateway", {}, None)
    text = scan_collect(mod, [scan_run(102, 60, "failure"), scan_run(101, 3600)], jobs)
    assert (JOB, "Tracked by Renovate", "success") in steps(text, "latest")
    jobs[102] = scan_jobs(scan="failure", classify="skipped")
    text = scan_collect(mod, [scan_run(102, 60, "failure"), scan_run(101, 3600)], jobs)
    assert (JOB, "Scan", "failure") in steps(text, "latest")
    assert (JOB, "Scan", "success") in steps(text, "classified")


def test_step_reads_have_their_own_restart_budget():
    mod = load()
    mod.JOBS_PER_CYCLE = 0
    calls = []
    runs = [scan_run(103, 60, "failure"), scan_run(102, 600, "failure"), scan_run(101, 3600)]
    jobs = {103: scan_jobs(classify="failure"), 102: scan_jobs(classify="failure"), 101: scan_jobs()}
    text = scan_collect(mod, runs, jobs, calls)
    assert calls == [103, 102]
    assert (JOB, "Classify", "failure") in steps(text, "latest")
    assert steps(text, "classified") == set()
    text = scan_collect(mod, runs, jobs, calls)
    assert calls == [103, 102, 101]
    assert (JOB, "Classify", "success") in steps(text, "classified")


def test_counts_of_the_classified_run():
    mod = load()
    calls = []
    jobs = {102: scan_jobs(classify="failure"), 101: scan_jobs()}
    jobs[102]["jobs"][0]["id"], jobs[101]["jobs"][0]["id"] = 902, 901
    notice = {"title": "vuln-scan counts", "message": "page=0 review=30 info=0 listed=10 waived=0 applicable=0 all=40"}
    annotations = {901: [{"title": "other", "message": "applicable=9"}, notice],
                   902: urllib.error.HTTPError("u", 502, "bad gateway", {}, None)}
    runs = [scan_run(102, 60, "failure"), scan_run(101, 3600)]
    mod.get = scan_get(runs, jobs, calls, annotations)
    m = metrics(mod.collect())
    assert m['github_vuln_scan_findings{count="applicable",workflow="vuln-scan"}'] == 0
    assert m['github_vuln_scan_findings{count="all",workflow="vuln-scan"}'] == 40
    assert m['github_vuln_scan_findings{count="review",workflow="vuln-scan"}'] == 30
    assert calls.count("annotations 901") == 1 and "annotations 902" not in calls
    mod.collect()
    assert calls.count("annotations 901") == 1
    # A run before the notice, or a malformed one: no series.
    for bad in ([], [{"title": "vuln-scan counts", "message": "applicable=x"}]):
        mod = load()
        annotations[901] = bad
        mod.get = scan_get(runs, jobs, [], annotations)
        assert "github_vuln_scan_findings" not in mod.collect()


def test_counts_title_matches_vuln_scan():
    text = (REPO / "scripts" / "ci" / "vuln_scan.py").read_text()
    assert f'COUNTS_TITLE = "{load().COUNTS_TITLE}"' in text


def counting(calls):
    def get(path):
        calls.append(path)
        return fake_get(path)
    return get


def test_cold_start_waits_for_the_reset_instead_of_spending_the_quota():
    mod = load()
    calls = []
    mod.get = counting(calls)
    reset = time.time() + 1200
    mod.rate_limit = lambda: {"limit": 60, "remaining": mod.FIRST_CALLS - 1, "reset": reset}
    wait = mod.cycle()
    assert calls == []
    # Inside keep_firing_for (1h) of the VulnScan alerts.
    assert 1200 <= wait <= 1210
    assert mod._metrics == "# no data yet\n"
    mod.rate_limit = lambda: {"limit": 60, "remaining": 60, "reset": reset + 3600}
    wait = mod.cycle()
    assert calls
    m = metrics(mod._metrics)
    assert m["github_exporter_up"] == 1
    assert m['github_workflow_runs{conclusion="success",workflow="ci"}'] == 1
    assert wait >= mod.INTERVAL - 5


def test_cold_start_with_the_token_collects_at_once():
    mod = load()
    calls = []
    mod.get = counting(calls)
    mod.rate_limit = lambda: {"limit": 5000, "remaining": 4990, "reset": time.time() + 3000}
    mod.cycle()
    assert calls
    assert metrics(mod._metrics)["github_exporter_up"] == 1


def test_warm_collection_needs_the_last_count_and_the_jobs_budgets():
    mod = load()
    mod.get = fake_get
    mod._last_calls = 26
    need = 26 + mod.JOBS_PER_CYCLE + mod.STEP_JOBS_PER_CYCLE
    mod.rate_limit = lambda: {"limit": 60, "remaining": need - 1, "reset": time.time() + 600}
    assert 600 <= mod.quota_wait() <= 610
    mod.rate_limit = lambda: {"limit": 60, "remaining": need, "reset": time.time() + 600}
    assert mod.quota_wait() == 0
    # A reset already past (clock skew) retries soon, never at once in a loop.
    mod.rate_limit = lambda: {"limit": 60, "remaining": 0, "reset": time.time() - 60}
    assert mod.quota_wait() == 5


def test_quota_read_failure_is_a_failed_collection():
    mod = load()

    def down():
        raise urllib.error.URLError("unreachable")
    mod.rate_limit = down
    assert mod.cycle() >= 60
    assert metrics(mod._metrics)["github_exporter_up"] == 0


class Answer:
    def __init__(self, body):
        self.body, self.headers = body, {"ETag": '"e"'}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, *args):
        return self.body


def test_token_is_sent_when_mounted(tmp_path, monkeypatch):
    mod = load()
    sent = []

    def urlopen(req, timeout=None, context=None):
        sent.append(req)
        return Answer(b'{"resources": {"core": {"limit": 5000, "remaining": 5000, "reset": 0}}}')
    monkeypatch.setattr(mod.urllib.request, "urlopen", urlopen)
    mod.TOKEN_FILE = str(tmp_path / "none")
    mod.get("/x")
    assert sent[-1].get_header("Authorization") is None
    (tmp_path / "token").write_text("t0ken\n")
    mod.TOKEN_FILE = str(tmp_path / "token")
    mod.get("/y")
    assert sent[-1].get_header("Authorization") == "Bearer t0ken"
    assert mod.rate_limit()["limit"] == 5000
    assert sent[-1].get_header("Authorization") == "Bearer t0ken"
    assert sent[-1].full_url.endswith("/rate_limit")
    # The quota read is not a collection request.
    assert mod._calls == 2
    # The sealed sentinel before the token exists: anonymous.
    (tmp_path / "token").write_text("PENDING-GITHUB_EXPORTER_GITHUB_TOKEN\n")
    mod.get("/z")
    assert sent[-1].get_header("Authorization") is None
