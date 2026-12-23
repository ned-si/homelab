"""Unit tests for platform/truenas-exporter/snapshot_janitor.py: the env check,
which snapshots are destroyed, the backup gate and the pushed figures, against
a fake API, a fake Prometheus and a fake Pushgateway. No network."""
from __future__ import annotations

import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location(
    "snapshot_janitor", REPO / "platform" / "truenas-exporter" / "snapshot_janitor.py")
janitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(janitor)

NOW = 1_800_000_000
DAY = 86400
LIMIT = 14 * DAY
ENV = {"SNAPSHOT_ROOT": "homelab", "MAX_AGE_HOURS": "336", "PROM_URL": "http://prom", "PUSHGATEWAY": "http://pgw"}
V = "homelab/k8s/v"


def snap(name, age, used=1024, userrefs="0", numclones="0", creation=True):
    dataset, _, short = name.partition("@")
    props = {"used": {"rawvalue": str(used)}, "userrefs": {"value": userrefs},
             "numclones": {"value": numclones}, "guid": {"value": "123"}}
    if creation:
        props["creation"] = {"rawvalue": str(NOW - age)}
    return {"name": name, "dataset": dataset, "snapshot_name": short, "pool": dataset.split("/")[0],
            "createtxg": "42", "properties": props}


def fresh_answer(*values):
    """slo:backup_fresh with one restic and one cnpg series, or the given ones."""
    series = values or (("restic", "1"), ("cnpg", "1"))
    return {"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {"kind": k, "namespace": "ns", "target": f"t{i}"}, "value": [NOW, v]}
        for i, (k, v) in enumerate(series)]}}


class FakeApi:
    def __init__(self, snapshots, delete_answer=True, fail=None):
        self.snapshots, self.delete_answer, self.fail = snapshots, delete_answer, fail
        self.calls = []

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if self.fail and method == self.fail[0]:
            if len([c for c in self.calls if c[0] == method]) > self.fail[1]:
                raise self.fail[2]
        if method == "GET" and path == "pool/snapshot?pool=homelab&limit=0":
            return self.snapshots
        if method == "DELETE" and path.startswith("pool/snapshot/id/"):
            answer = self.delete_answer
            return answer.pop(0) if isinstance(answer, list) else answer
        raise AssertionError(f"unexpected call {method} {path}")

    def deletes(self):
        return [c for c in self.calls if c[0] == "DELETE"]


class FakeProm:
    def __init__(self, answer=None, error=None):
        self.answer = fresh_answer() if answer is None else answer
        self.error, self.calls = error, []

    def __call__(self, base, query):
        self.calls.append((base, query))
        if self.error:
            raise self.error
        return self.answer


class FakePush:
    def __init__(self, error=None):
        self.error, self.pushes = error, {}

    def __call__(self, base, group, text):
        if self.error:
            raise self.error
        self.pushes[group] = text


def go(snapshots, env=None, prom=None, push=None, **api_kw):
    api = FakeApi(snapshots, **api_kw)
    prom, push = prom or FakeProm(), push or FakePush()
    code = janitor.run(env or ENV, api, prom, push, now=NOW)
    return code, api, prom, push


def logs(capsys):
    return [json.loads(line) for line in capsys.readouterr().out.splitlines()]


def http_error(code):
    return urllib.error.HTTPError("https://nas/api", code, "x", {}, io.BytesIO(b""))


def figure(text, name):
    for line in text.splitlines():
        if line.startswith(name + " "):
            return float(line.split()[1])
    raise AssertionError(f"no {name}")


@pytest.mark.parametrize("key, value", [
    ("SNAPSHOT_ROOT", "boot-pool"), ("SNAPSHOT_ROOT", "boot-pool/ROOT"), ("SNAPSHOT_ROOT", ""),
    ("SNAPSHOT_ROOT", "homelab@x"), ("SNAPSHOT_ROOT", "homelab/"), ("SNAPSHOT_ROOT", "homelabx"),
    ("MAX_AGE_HOURS", ""), ("MAX_AGE_HOURS", "0"), ("MAX_AGE_HOURS", "-1"), ("MAX_AGE_HOURS", "14d"),
    ("MAX_AGE_HOURS", "nan"), ("MAX_AGE_HOURS", "inf"),
])
def test_bad_env_makes_no_call(key, value, capsys):
    code, api, prom, push = go([snap(f"{V}/a@pre-x-20260101", 20 * DAY)], env={**ENV, key: value})
    assert code == 1
    assert api.calls == [] and prom.calls == [] and push.pushes == {}
    assert logs(capsys)[-1]["msg"] == "bad environment"


def test_expired_deleted_fresh_and_limit_kept(capsys):
    snaps = [snap(f"{V}/a@pre-x-20260101", LIMIT + 1, used=3 * 1024 ** 3),
             snap(f"{V}/b@pre-x-20260110", LIMIT),
             snap(f"{V}/c@pre-x-20260115", DAY)]
    code, api, prom, push = go(snaps)
    assert code == 0
    assert api.deletes() == [("DELETE", "pool/snapshot/id/homelab%2Fk8s%2Fv%2Fa%40pre-x-20260101",
                              {"recursive": False, "defer": False})]
    assert prom.calls == [("http://prom", "slo:backup_fresh")]
    out = logs(capsys)
    destroy = [r for r in out if r["msg"] == "destroy"]
    assert destroy == [{**destroy[0], "snapshot": f"{V}/a@pre-x-20260101", "guid": "123", "createtxg": "42",
                        "used": 3 * 1024 ** 3, "creation": janitor.iso(NOW - LIMIT - 1)}]
    assert out[-1]["msg"] == "done" and out[-1]["deleted"] == 1 and out[-1]["fresh"] == 2
    text = push.pushes["nas-snapshot-janitor"]
    assert figure(text, "nas_snapshot_janitor_deleted") == 1
    assert figure(text, "nas_snapshot_janitor_deleted_bytes") == 3 * 1024 ** 3
    assert figure(text, 'nas_snapshot_janitor_snapshots{class="expired"}') == 0
    assert figure(text, "nas_snapshot_janitor_last_run_timestamp_seconds") == NOW
    event = push.pushes["nas-snapshot-janitor-event"]
    assert 'source="nas-snapshot-janitor",kind="snapshot-expiry",app="nas"' in event
    assert f'what="1 expired snapshots destroyed: {V}/a@pre-x-20260101, 3.0 GiB"' in event
    assert 'result="ok",url="/d/homelab-storage"' in event


def test_held_and_cloned_kept_and_counted():
    snaps = [snap(f"{V}/a@pre-x-20260101", 20 * DAY, userrefs="1"),
             snap(f"{V}/b@pre-x-20260101", 20 * DAY, numclones="1"),
             snap(f"{V}/c@pre-x-20261201", DAY, userrefs="1")]
    code, api, prom, push = go(snaps)
    assert code == 0 and api.deletes() == [] and prom.calls == []
    text = push.pushes["nas-snapshot-janitor"]
    assert figure(text, 'nas_snapshot_janitor_snapshots{class="held"}') == 1
    assert figure(text, 'nas_snapshot_janitor_snapshots{class="cloned"}') == 1
    assert figure(text, 'nas_snapshot_janitor_snapshots{class="fresh"}') == 1
    assert "nas-snapshot-janitor-event" not in push.pushes


@pytest.mark.parametrize("name", ["pre-talos", "pre-X-20261201", "pre--20261201", "pre-x-2026120",
                                  "manual-2026-12-01_10-00", "pre-x-20261201-", "auto-pre-x-20261201"])
def test_names_outside_the_rule_never_deleted(name):
    old = go([snap(f"{V}/a@{name}", 20 * DAY)])
    assert old[0] == 0 and old[1].deletes() == [] and old[2].calls == []
    assert figure(old[3].pushes["nas-snapshot-janitor"], 'nas_snapshot_janitor_snapshots{class="unmanaged"}') == 1
    young = go([snap(f"{V}/a@{name}", DAY)])
    text = young[3].pushes["nas-snapshot-janitor"]
    assert all(figure(text, f'nas_snapshot_janitor_snapshots{{class="{c}"}}') == 0 for c in janitor.CLASSES)


def test_update_and_outside_root_ignored():
    snaps = [snap("homelab/.system/samba4@update--2024-11-25-20-30--13.0-U6.2", 700 * DAY),
             snap("boot-pool/ROOT/default@pre-x-20260101", 700 * DAY),
             snap("homelab/other@pre-x-20260101", 700 * DAY),
             snap("homelabx/a@pre-x-20260101", 700 * DAY)]
    code, api, prom, push = go(snaps, env={**ENV, "SNAPSHOT_ROOT": "homelab/k8s"})
    assert code == 0 and api.deletes() == [] and prom.calls == []
    text = push.pushes["nas-snapshot-janitor"]
    assert all(figure(text, f'nas_snapshot_janitor_snapshots{{class="{c}"}}') == 0 for c in janitor.CLASSES)


def test_update_snapshot_without_creation_is_ignored():
    code, api, _, _ = go([snap("homelab/.system@update--x", 0, creation=False)])
    assert code == 0 and api.deletes() == []


def test_deepest_dataset_first():
    snaps = [snap(f"{V}@pre-x-20260101", 20 * DAY), snap("homelab/k8s/nfs@pre-x-20260101", 20 * DAY),
             snap(f"{V}/b@pre-x-20260101", 20 * DAY), snap(f"{V}/a@pre-x-20260101", 20 * DAY),
             snap("homelab@pre-x-20260101", 20 * DAY)]
    code, api, _, push = go(snaps)
    assert code == 0
    paths = [c[1].removeprefix("pool/snapshot/id/") for c in api.deletes()]
    assert [janitor.urllib.parse.unquote(p) for p in paths] == [
        f"{V}/a@pre-x-20260101", f"{V}/b@pre-x-20260101", "homelab/k8s/nfs@pre-x-20260101",
        f"{V}@pre-x-20260101", "homelab@pre-x-20260101"]
    event = push.pushes["nas-snapshot-janitor-event"]
    assert f'what="5 expired snapshots destroyed: {V}/a@pre-x-20260101, {V}/b@pre-x-20260101, ' \
           'homelab/k8s/nfs@pre-x-20260101 +2, 0.0 GiB"' in event


@pytest.mark.parametrize("answer, stale", [
    (fresh_answer(("restic", "1"), ("restic", "0"), ("cnpg", "1")), ["restic/ns/t1"]),
    (fresh_answer(("restic", "1")), ["no cnpg series"]),
    (fresh_answer(("cnpg", "1")), ["no restic series"]),
])
def test_gate_not_fresh_deletes_nothing(answer, stale, capsys):
    code, api, _, push = go([snap(f"{V}/a@pre-x-20260101", 20 * DAY)], prom=FakeProm(answer))
    assert code == 0 and api.deletes() == []
    text = push.pushes["nas-snapshot-janitor"]
    assert figure(text, "nas_snapshot_janitor_blocked") == 1
    assert figure(text, 'nas_snapshot_janitor_snapshots{class="expired"}') == 1
    assert "nas-snapshot-janitor-event" not in push.pushes
    out = logs(capsys)
    assert [r["stale"] for r in out if r["level"] == "warning"] == [stale]


@pytest.mark.parametrize("prom", [
    FakeProm(error=OSError("connection refused")),
    FakeProm({"status": "error"}),
    FakeProm({"status": "success", "data": {"resultType": "matrix", "result": []}}),
    FakeProm({"status": "success", "data": {"resultType": "vector", "result": [{"metric": {}}]}}),
    FakeProm([]),
])
def test_prometheus_error_deletes_nothing(prom, capsys):
    code, api, _, push = go([snap(f"{V}/a@pre-x-20260101", 20 * DAY)], prom=prom)
    assert code == 1 and api.deletes() == []
    assert figure(push.pushes["nas-snapshot-janitor"], "nas_snapshot_janitor_blocked") == 0
    assert any(r["msg"] == "prometheus query failed" for r in logs(capsys))


def test_nothing_expired_never_calls_prometheus():
    code, api, prom, push = go([snap(f"{V}/a@pre-x-20261201", DAY)])
    assert code == 0 and prom.calls == [] and api.deletes() == []
    assert set(push.pushes) == {"nas-snapshot-janitor"}


@pytest.mark.parametrize("kw", [
    {"delete_answer": [True, False]},
    {"delete_answer": [True, {"error": "x"}]},
    {"fail": ("DELETE", 1, http_error(422))},
    {"fail": ("DELETE", 1, TimeoutError("timed out"))},
])
def test_refused_delete_stops_the_loop(kw, capsys):
    snaps = [snap(f"{V}/{c}@pre-x-20260101", 20 * DAY) for c in "abc"]
    code, api, _, push = go(snaps, **kw)
    assert code == 1
    assert len(api.deletes()) == 2
    text = push.pushes["nas-snapshot-janitor"]
    assert figure(text, "nas_snapshot_janitor_deleted") == 1
    assert figure(text, 'nas_snapshot_janitor_snapshots{class="expired"}') == 2
    assert 'result="failed"' in push.pushes["nas-snapshot-janitor-event"]
    assert any(r["msg"] == "delete refused" for r in logs(capsys))


@pytest.mark.parametrize("bad", [
    snap(f"{V}/b@pre-x-20260101", 20 * DAY, creation=False),
    {**snap(f"{V}/b@pre-x-20260101", 20 * DAY), "name": f"{V}/b"},
    {**snap(f"{V}/b@pre-x-20260101", 20 * DAY), "dataset": None},
    {**snap(f"{V}/b@pre-x-20260101", 20 * DAY), "properties": {"creation": {"rawvalue": "soon"}}},
    {**snap(f"{V}/b@pre-x-20260101", 20 * DAY), "properties": {"creation": {"rawvalue": str(NOW - 20 * DAY)}}},
])
def test_unreadable_snapshot_stops_before_any_delete(bad, capsys):
    code, api, prom, push = go([snap(f"{V}/a@pre-x-20260101", 20 * DAY), bad])
    assert code == 1 and api.deletes() == [] and prom.calls == [] and push.pushes == {}
    assert logs(capsys)[-1]["msg"] == "unexpected answer"


def test_non_list_answer_exits_1(capsys):
    code, api, _, push = go({"error": "x"})
    assert code == 1 and push.pushes == {}
    assert logs(capsys)[-1]["msg"] == "unexpected answer"


@pytest.mark.parametrize("error, msg", [(http_error(401), "api key rejected"), (http_error(500), "api call failed"),
                                        (TimeoutError("timed out"), "api call failed")])
def test_list_errors_exit_1(error, msg, capsys):
    code, api, _, push = go([], fail=("GET", 0, error))
    assert code == 1 and push.pushes == {}
    assert logs(capsys)[-1]["msg"] == msg


def test_delete_401_logs_api_key_rejected(capsys):
    code, _, _, _ = go([snap(f"{V}/a@pre-x-20260101", 20 * DAY)], fail=("DELETE", 0, http_error(401)))
    assert code == 1
    assert any(r["msg"] == "api key rejected" for r in logs(capsys))


def test_metrics_text_has_every_class():
    code, _, _, push = go([])
    assert code == 0
    text = push.pushes["nas-snapshot-janitor"]
    for c in janitor.CLASSES:
        assert figure(text, f'nas_snapshot_janitor_snapshots{{class="{c}"}}') == 0
    assert figure(text, "nas_snapshot_janitor_blocked") == 0


def test_failed_push_exits_1(capsys):
    code, _, _, _ = go([], push=FakePush(OSError("refused")))
    assert code == 1
    assert any(r["msg"] == "push failed" for r in logs(capsys))


def test_read_api_key(tmp_path):
    cfg = tmp_path / "c.yaml"
    cfg.write_text("driver: freenas-iscsi\nhttpConnection:\n  apiKey: \"1-abc\"\n")
    assert janitor.read_api_key(str(cfg)) == "1-abc"
    cfg.write_text("driver: freenas-iscsi\n")
    with pytest.raises(ValueError):
        janitor.read_api_key(str(cfg))


def test_api_verifies_against_the_nas_ca():
    import ssl
    ctx = janitor.Api("https://nas", "/nonexistent", str(REPO / "platform" / "truenas-exporter" / "nas-ca.crt")).ctx
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname
    assert len(ctx.get_ca_certs()) == 1


class FakeResponse(io.BytesIO):
    def __init__(self, body=b"", status=200):
        super().__init__(body)
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def test_http_helpers(monkeypatch, tmp_path):
    seen = []

    def urlopen(req, timeout=None, context=None):
        seen.append(req)
        if isinstance(req, str):
            return FakeResponse(json.dumps(fresh_answer()).encode())
        if req.full_url.endswith("/metrics/job/bad"):
            return FakeResponse(status=500)
        return FakeResponse(b"true")

    monkeypatch.setattr(janitor.urllib.request, "urlopen", urlopen)
    assert janitor.prom_query("http://prom/", "slo:backup_fresh") == fresh_answer()
    assert seen[-1] == "http://prom/api/v1/query?query=slo%3Abackup_fresh"
    janitor.push_metrics("http://pgw", "nas-snapshot-janitor", "x 1\n")
    assert seen[-1].get_method() == "PUT" and seen[-1].full_url == "http://pgw/metrics/job/nas-snapshot-janitor"
    with pytest.raises(OSError):
        janitor.push_metrics("http://pgw", "bad", "x 1\n")
    cfg = tmp_path / "c.yaml"
    cfg.write_text("httpConnection:\n  apiKey: k\n")
    api = janitor.Api("https://nas/", str(cfg))
    assert api("DELETE", "pool/snapshot/id/a%40b", {"recursive": False, "defer": False}) is True
    assert seen[-1].full_url == "https://nas/api/v2.0/pool/snapshot/id/a%40b"
    assert json.loads(seen[-1].data) == {"recursive": False, "defer": False}
