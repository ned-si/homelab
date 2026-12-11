"""apps/theater/qbittorrent-watchdog.yaml: the download-stall watchdog.
Unit tests import watchdog.py from the ConfigMap. Integration tests run main() against one fake
server that answers as qBittorrent, the Kubernetes API and the Pushgateway and records every call.
The stall tests reproduce the stalls of 2026-12-11 (issue #2495).
"""
import http.server
import importlib.util
import json
import socket
import subprocess
import threading
import time
import urllib.parse
import pytest
from conftest import REPO

MANIFEST = REPO / "apps/theater/qbittorrent-watchdog.yaml"
NOW = time.time()


def docs():
    out = subprocess.run(["yq", "-o=json", "-I=0", ".", str(MANIFEST)],
                         capture_output=True, text=True, check=True).stdout
    return [json.loads(line) for line in out.splitlines() if line.strip()]


DOCS = docs()
SOURCE = next(d for d in DOCS if d["kind"] == "ConfigMap")["data"]["watchdog.py"]


def load(tmp_path):
    path = tmp_path / "watchdog.py"
    path.write_text(SOURCE)
    spec = importlib.util.spec_from_file_location("watchdog", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def wd(tmp_path, monkeypatch):
    mod = load(tmp_path)
    sa = tmp_path / "sa"
    sa.mkdir()
    (sa / "token").write_text("fake-token\n")
    monkeypatch.setattr(mod, "SA_DIR", str(sa))
    monkeypatch.setattr(mod, "INTERVAL", 0)
    monkeypatch.delenv("DRY_RUN", raising=False)
    return mod


def torrent(state="downloading", swarm=50, seeds=0, active=60, progress=0.5):
    return {"state": state, "num_complete": swarm, "num_seeds": seeds, "progress": progress,
            "last_activity": int(NOW - active)}


# Stall 2 of 2026-12-11: the downloads of healthy swarms, none connected to a seed.
STALLED = [torrent(swarm=130), torrent(swarm=99), torrent("forcedDL", swarm=67), torrent("stalledDL", swarm=40)]
# The stall of 16:28Z the same day: seeds still listed, under 1 MiB/s arriving.
SEEDED_STALL = [torrent(swarm=100, seeds=7), torrent(swarm=86, seeds=6), torrent("forcedDL", swarm=18, seeds=2),
                torrent(swarm=24)]
# The same downloads 5 minutes after the restart (live sample of 2026-12-11).
FLOWING = [torrent(swarm=130, seeds=9), torrent(swarm=99, seeds=8), torrent("forcedDL", swarm=67, seeds=9),
           torrent("stalledDL", swarm=40)]


def transfer(data=10**9, status="connected"):
    return {"connection_status": status, "dl_info_data": data, "dl_info_speed": 0}


# judge(): one sample.

def test_downloads_that_should_move_are_active(wd):
    """Seeds or none, the bytes between samples decide."""
    assert wd.judge(transfer(), STALLED, NOW) == ("active", 4, 0)
    assert wd.judge(transfer(), FLOWING, NOW) == ("active", 4, 3)


@pytest.mark.parametrize("excluded", [
    torrent("queuedDL"), torrent("stoppedDL"), torrent("metaDL"), torrent("uploading", progress=1),
    torrent("stalledUP", progress=1), torrent("forcedUP", progress=1), torrent(progress=1),
    torrent(swarm=9), torrent(swarm=-1), torrent(active=7300), {"state": "downloading"}, "junk",
])
def test_never_a_download_that_should_move(wd, excluded):
    """Seeding, queued, stopped, metadata-less, dead or malformed: an idle session."""
    assert wd.judge(transfer(), [torrent(), torrent(), excluded], NOW) == ("idle", 2, 0)


def test_seeding_only_is_idle(wd):
    torrents = [torrent("stalledUP", progress=1) for _ in range(50)] + [torrent("queuedDL") for _ in range(200)]
    assert wd.judge(transfer(), torrents, NOW) == ("idle", 0, 0)


def test_disconnected_is_offline(wd):
    assert wd.judge(transfer(status="disconnected"), STALLED, NOW)[0] == "offline"


def test_parse_time(wd):
    assert wd.parse_time("2026-12-11T13:58:36Z") == 1796997516


def test_restarts_annotation(wd):
    assert wd.restarts("1797000000,1797001200") == [1797000000, 1797001200]
    assert wd.restarts(" 1797000000,junk,") == [1797000000]
    assert wd.restarts(None) == []


def stat(tid, name, ticks, state="S"):
    return f"{tid} ({name}) {state} " + " ".join(["0"] * 10 + [str(ticks), "0", "0", "0"])


def test_thread_cpu_busiest_first(wd):
    text = "\n".join([stat(1, "s6-svscan", 5), stat(40, "qbittorrent-nox", 1000), stat(41, "a (b) c", 50),
                      "--", stat(1, "s6-svscan", 5), stat(40, "qbittorrent-nox", 1300, "R"),
                      stat(41, "a (b) c", 80), stat(99, "cat", 1)])
    assert wd.thread_cpu(text, 3, clk=100) == [(100.0, "40", "qbittorrent-nox", "R"), (10.0, "41", "a (b) c", "S"),
                                                (0.0, "1", "s6-svscan", "S")]
    assert wd.thread_cpu("junk\n--\n", 3) == []


# main() against the fake server.

class Fake:
    def __init__(self):
        self.transfers = [transfer()]
        self.torrents = [STALLED]
        self.started = NOW - 3600
        self.ready = "True"
        self.annotations = {}
        self.pods = None
        self.exec_status = 101
        self.exec_out = "\n".join([stat(40, "qbittorrent-nox", 1000), "--", stat(40, "qbittorrent-nox", 1300, "R")])
        # CPU seconds per read; with INTERVAL 0 the watchdog divides by 1 s, so this is
        # the cores between samples. The stalls of 2026-12-11 ran at about 1.
        self.usage = 5000.0
        self.cpu_step = 1.0
        self.qbt_status = 200
        self.patch_status = 200
        self.delay = 0
        self.calls = []
        self.pushes = []

    def pods_json(self):
        if self.pods is not None:
            return self.pods
        started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.started))
        return {"items": [{"metadata": {"name": "qbittorrent-x", "annotations": self.annotations}, "status": {
            "podIP": "127.0.0.1", "conditions": [{"type": "Ready", "status": self.ready}],
            "containerStatuses": [{"name": "qbittorrent", "ready": self.ready == "True",
                                   "state": {"running": {"startedAt": started}}}]}}]}

    def cpu_stat(self):
        """/sys/fs/cgroup/cpu.stat of a cgroup v2 container."""
        usec = int(self.usage * 1e6)
        self.usage += self.cpu_step
        return f"usage_usec {usec}\nuser_usec {usec - 1000}\nsystem_usec 1000\nnr_throttled 0\n"


def pop(series):
    return series.pop(0) if len(series) > 1 else series[0]


@pytest.fixture
def fake(wd, monkeypatch):
    state = Fake()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def reply(self, status, body=None):
            data = json.dumps(body).encode() if body is not None else b""
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def exec_reply(self):
            """The exec API's WebSocket: 101, the stdout frames, a close frame."""
            command = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)["command"]
            out = state.exec_out
            if command == ["cat", "/sys/fs/cgroup/cpu.stat"]:
                out = state.cpu_stat()
            self.send_response(state.exec_status)
            self.send_header("Upgrade", "websocket")
            self.send_header("Connection", "Upgrade")
            self.end_headers()
            if state.exec_status == 101:
                data = b"\x01" + out.encode()
                head = bytes([0x82, 126]) + len(data).to_bytes(2, "big") if len(data) > 125 else bytes([0x82, len(data)])
                self.wfile.write(head + data + bytes([0x82, 2]) + b"\x02x" + bytes([0x88, 0]))
            self.close_connection = True

        def do_GET(self):
            state.calls.append(("GET", self.path, self.headers.get("Authorization")))
            if self.path.startswith("/api/v1/namespaces/theater/pods/qbittorrent-x/exec?"):
                return self.exec_reply()
            if self.path.startswith("/api/v2/"):
                time.sleep(state.delay)
                if state.qbt_status != 200:
                    return self.reply(state.qbt_status)
                if self.path == "/api/v2/transfer/info":
                    return self.reply(200, pop(state.transfers))
                if self.path == "/api/v2/torrents/info?filter=downloading":
                    return self.reply(200, pop(state.torrents))
            if self.path == "/api/v1/namespaces/theater/pods?labelSelector=app.kubernetes.io%2Fname%3Dqbittorrent":
                return self.reply(200, state.pods_json())
            self.reply(404)

        def do_PATCH(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            state.calls.append(("PATCH", self.path, self.headers.get("Authorization"),
                                self.headers.get("Content-Type"), body))
            self.reply(state.patch_status, {})

        def push(self):
            text = self.rfile.read(int(self.headers["Content-Length"])).decode()
            state.pushes.append((self.command, self.path, text))
            self.reply(200)

        do_PUT = do_POST = push

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}"
    for name in ("KUBE", "PUSHGATEWAY"):
        monkeypatch.setattr(wd, name, url)
    monkeypatch.setattr(wd, "QBT_PORT", srv.server_port)
    yield state
    srv.shutdown()


def patches(fake):
    return [c for c in fake.calls if c[0] == "PATCH"]


def execs(fake):
    return [urllib.parse.parse_qs(urllib.parse.urlsplit(c[1]).query) for c in fake.calls if "/exec?" in c[1]]


def figures(fake):
    return {line.split()[0]: line.split()[1] for _, path, text in fake.pushes
            if path == "/metrics/job/qbittorrent-watchdog" for line in text.splitlines() if not line.startswith("#")}


def test_stall_restarts_and_records(wd, fake, capsys):
    """Stall 2 of 2026-12-11: under 2 MiB/s in both intervals restarts the Deployment."""
    fake.transfers = [transfer(10**9), transfer(10**9 + 2**20), transfer(10**9 + 2 * 2**20)]
    assert wd.main() == 0
    (patch,) = patches(fake)
    assert patch[1] == "/apis/apps/v1/namespaces/theater/deployments/qbittorrent?fieldManager=qbittorrent-watchdog"
    assert patch[2] == "Bearer fake-token"
    assert patch[3] == "application/strategic-merge-patch+json"
    annotations = patch[4]["spec"]["template"]["metadata"]["annotations"]
    stamp = annotations["kubectl.kubernetes.io/restartedAt"]
    assert abs(wd.parse_time(stamp) - time.time()) < 5
    marks = wd.restarts(annotations["homelab.lilalala.com/watchdog-restarts"])
    assert len(marks) == 1 and abs(marks[0] - time.time()) < 5
    *cpu, cmd = execs(fake)
    assert [c["command"] for c in cpu] == [["cat", "/sys/fs/cgroup/cpu.stat"]] * 3
    assert cmd["container"] == ["qbittorrent"] and cmd["command"][:2] == ["sh", "-c"]
    assert "/proc/[0-9]*/task/[0-9]*/stat" in cmd["command"][2]
    out = capsys.readouterr().out
    assert "sample 3/3: stalled, 0 of 4 downloads with a seed, 1.00 MiB/s, 1.00 cores" in out
    assert "threads over 3 s (1): 40 qbittorrent-nox R" in out
    assert out.index("threads over") < out.index("restarted qBittorrent")
    assert [p[:2] for p in fake.pushes] == [("PUT", "/metrics/job/qbittorrent-watchdog-event"),
                                            ("POST", "/metrics/job/qbittorrent-watchdog")]
    assert ('source="qbittorrent-watchdog",kind="restart",app="theater",'
            'what="qBittorrent restarted: downloads stalled",result="ok"') in fake.pushes[0][2]
    got = figures(fake)
    assert got["qbittorrent_watchdog_stalled"] == "1"
    assert got["qbittorrent_watchdog_restart_timestamp_seconds"] == got["qbittorrent_watchdog_last_run_timestamp_seconds"]
    assert sum(1 for c in fake.calls if c[1] == "/api/v2/transfer/info") == 3


def test_stall_with_seeds_connected_is_restarted(wd, fake):
    """The stall of 16:28Z on 2026-12-11: seeds listed, under 1 MiB/s arriving."""
    fake.torrents = [SEEDED_STALL]
    fake.transfers = [transfer(10**9), transfer(10**9 + 2**19), transfer(10**9 + 2**20)]
    assert wd.main() == 0
    assert len(patches(fake)) == 1
    assert figures(fake)["qbittorrent_watchdog_stalled"] == "1"


def test_restart_budget(wd, fake, capsys):
    """Two restarts in the last hour: no third, the page speaks."""
    fake.annotations = {"homelab.lilalala.com/watchdog-restarts": f"{int(NOW - 3000)},{int(NOW - 1200)}"}
    assert wd.main() == 0
    assert not patches(fake)
    assert [c["command"][0] for c in execs(fake)] == ["cat"] * 3
    assert [p[1] for p in fake.pushes] == ["/metrics/job/qbittorrent-watchdog"]
    got = figures(fake)
    assert got["qbittorrent_watchdog_stalled"] == "1"
    assert "qbittorrent_watchdog_restart_timestamp_seconds" not in got
    assert "no restart: 2 in the last hour already" in capsys.readouterr().out


def test_restart_budget_forgets_after_an_hour(wd, fake):
    fake.annotations = {"homelab.lilalala.com/watchdog-restarts": f"{int(NOW - 4000)},{int(NOW - 1200)}"}
    assert wd.main() == 0
    (patch,) = patches(fake)
    marks = wd.restarts(patch[4]["spec"]["template"]["metadata"]["annotations"]["homelab.lilalala.com/watchdog-restarts"])
    assert len(marks) == 2 and marks[0] == int(NOW - 1200)


def test_failed_exec_still_restarts(wd, fake, capsys):
    """No CPU read: the bytes alone decide, as before the CPU rule; no thread sample."""
    fake.exec_status = 403
    assert wd.main() == 0
    assert len(patches(fake)) == 1
    out = capsys.readouterr().out
    assert out.count("WARNING cpu read: exec: HTTP 403") == 3
    assert "WARNING thread sample: exec: HTTP 403" in out


def test_cpu_stat_without_usage_falls_back_to_the_bytes(wd, fake, capsys):
    fake.cpu_stat = lambda: "nr_periods 0\n"
    assert wd.main() == 0
    assert len(patches(fake)) == 1
    assert "WARNING cpu read: no usage_usec in /sys/fs/cgroup/cpu.stat" in capsys.readouterr().out


@pytest.mark.parametrize("cores, restarted", [(0.17, False), (0.49, False), (0.5, True), (1.21, True)])
def test_low_bytes_restart_only_a_busy_container(wd, fake, capsys, cores, restarted):
    """Slow sessions of 2026-12-07 to 12-10 used 0.17 cores at most, the stalls of 2026-12-11
    0.84 to 1.21: a slow but idle session is left alone and pushes no stall."""
    fake.cpu_step = cores
    fake.transfers = [transfer(10**9), transfer(10**9 + 2**20), transfer(10**9 + 2 * 2**20)]
    assert wd.main() == 0
    assert len(patches(fake)) == int(restarted)
    assert figures(fake)["qbittorrent_watchdog_stalled"] == str(int(restarted))
    out = capsys.readouterr().out
    if not restarted:
        assert f"sample 2/3: slow, 0 of 4 downloads with a seed, 1.00 MiB/s, {cores:.2f} cores" in out
        assert sum(1 for c in fake.calls if c[1] == "/api/v2/transfer/info") == 2
        assert not [p for p in fake.pushes if p[1] == "/metrics/job/qbittorrent-watchdog-event"]


def test_flowing_reads_the_cpu_once(wd, fake):
    """The CPU is read where it can decide: the first sample, not after bytes that flow."""
    fake.torrents = [FLOWING]
    fake.transfers = [transfer(0), transfer(10 * 2**30)]
    assert wd.main() == 0
    assert [c["command"] for c in execs(fake)] == [["cat", "/sys/fs/cgroup/cpu.stat"]]


def test_stalled_pod_out_of_the_service_is_restarted(wd, fake):
    """Stall 2 of 2026-12-11: the pod was NotReady (out of the Service) and its WebUI still answered."""
    fake.ready = "False"
    assert wd.main() == 0
    assert len(patches(fake)) == 1
    assert sum(1 for c in fake.calls if c[1] == "/api/v2/transfer/info") == 3
    assert figures(fake)["qbittorrent_watchdog_stalled"] == "1"


def test_flowing_stops_at_the_second_sample(wd, fake):
    fake.torrents = [FLOWING]
    fake.transfers = [transfer(0), transfer(10 * 2**30)]
    assert wd.main() == 0
    assert not patches(fake)
    assert sum(1 for c in fake.calls if c[1] == "/api/v2/transfer/info") == 2
    got = figures(fake)
    assert got["qbittorrent_watchdog_stalled"] == "0"
    assert "qbittorrent_watchdog_restart_timestamp_seconds" not in got
    assert [p[1] for p in fake.pushes] == ["/metrics/job/qbittorrent-watchdog"]


def test_bytes_arriving_are_no_stall(wd, fake):
    """No seed counted, but 2 MiB/s or more arrived: the counts lag, the bytes do not."""
    fake.transfers = [transfer(0), transfer(10 * 2**30)]
    assert wd.main() == 0
    assert not patches(fake)
    assert figures(fake)["qbittorrent_watchdog_stalled"] == "0"


def test_seeds_alone_are_no_flow(wd, fake):
    fake.torrents = [FLOWING]
    assert wd.main() == 0
    assert len(patches(fake)) == 1


def test_stall_that_clears_in_the_last_sample(wd, fake):
    fake.transfers = [transfer(0), transfer(2**20), transfer(10 * 2**30)]
    assert wd.main() == 0
    assert not patches(fake)
    assert figures(fake)["qbittorrent_watchdog_stalled"] == "0"


def test_seeding_only_session_is_left_alone(wd, fake):
    fake.torrents = [[torrent("stalledUP", progress=1)] * 20 + [torrent("queuedDL")] * 100]
    assert wd.main() == 0
    assert not patches(fake)
    assert figures(fake)["qbittorrent_watchdog_stalled"] == "0"


def test_fresh_session_is_in_grace(wd, fake):
    fake.started = NOW - 300
    assert wd.main() == 0
    assert not [c for c in fake.calls if c[1].startswith("/api/v2/")]
    assert not patches(fake)
    got = figures(fake)
    assert "qbittorrent_watchdog_stalled" not in got
    assert "qbittorrent_watchdog_last_run_timestamp_seconds" in got


@pytest.mark.parametrize("pods", [
    {"items": []},
    {"items": [{"metadata": {"deletionTimestamp": "x"}, "status": {"containerStatuses": [
        {"name": "qbittorrent", "state": {"running": {"startedAt": "2026-12-11T10:00:00Z"}}}]}}]},
    {"items": [{"status": {"containerStatuses": [{"name": "qbittorrent", "state": {"waiting": {}}}]}}]},
    {"items": [{"status": {"containerStatuses": [
        {"name": "qbittorrent", "state": {"running": {"startedAt": "2026-12-11T10:00:00Z"}}}]}}]},
    {"items": [{"status": {"podIP": "127.0.0.1", "containerStatuses": [
        {"name": "qbittorrent", "state": {"running": {"startedAt": "2026-12-11T10:00:00Z"}}}]}}] * 2},
])
def test_not_one_running_container_is_not_judged(wd, fake, pods):
    fake.pods = pods
    assert wd.main() == 0
    assert not [c for c in fake.calls if c[1].startswith("/api/v2/")]
    assert "qbittorrent_watchdog_stalled" not in figures(fake)


def test_nothing_listening_on_the_pod_is_left_to_kubernetes(wd, fake, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed = s.getsockname()[1]
    monkeypatch.setattr(wd, "QBT_PORT", closed)
    assert wd.main() == 0
    assert not patches(fake)
    assert "qbittorrent_watchdog_stalled" not in figures(fake)


def test_unresponsive_webui_is_restarted(wd, fake, monkeypatch):
    monkeypatch.setattr(wd, "TIMEOUT", 0.2)
    fake.delay = 0.5
    assert wd.main() == 0
    assert len(patches(fake)) == 1
    assert figures(fake)["qbittorrent_watchdog_stalled"] == "1"


def test_session_restarted_during_the_check(wd, fake):
    fake.transfers = [transfer(10**9), transfer(10**3)]
    assert wd.main() == 0
    assert not patches(fake)
    assert "qbittorrent_watchdog_stalled" not in figures(fake)


def test_failed_restart_fails_the_run_and_stays_stalled(wd, fake):
    fake.patch_status = 403
    assert wd.main() == 1
    assert len(patches(fake)) == 1
    assert 'result="failed"' in fake.pushes[0][2]
    got = figures(fake)
    assert got["qbittorrent_watchdog_stalled"] == "1"
    assert "qbittorrent_watchdog_restart_timestamp_seconds" not in got


def test_missing_session_bytes_fail_without_a_push(wd, fake):
    fake.transfers = [{"connection_status": "connected"}]
    assert wd.main() == 1
    assert not patches(fake)
    assert not fake.pushes


def test_webui_error_fails_without_a_push(wd, fake):
    fake.qbt_status = 403
    assert wd.main() == 1
    assert not patches(fake)
    assert not fake.pushes


def test_dry_run_only_reads(wd, fake, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "1")
    assert wd.main() == 0
    assert not patches(fake)
    assert not fake.pushes


def test_bad_dry_run(wd, monkeypatch):
    monkeypatch.setenv("DRY_RUN", "yes")
    assert wd.main() == 2


# The manifest.

def test_role_is_least_privilege():
    role = next(d for d in DOCS if d["kind"] == "Role")
    assert role["rules"] == [
        {"apiGroups": [""], "resources": ["pods"], "verbs": ["list"]},
        {"apiGroups": [""], "resources": ["pods/exec"], "verbs": ["get", "create"]},
        {"apiGroups": ["apps"], "resources": ["deployments"], "resourceNames": ["qbittorrent"], "verbs": ["patch"]},
    ]
    sa = next(d for d in DOCS if d["kind"] == "ServiceAccount")
    assert sa["automountServiceAccountToken"] is False
    pod = next(d for d in DOCS if d["kind"] == "CronJob")["spec"]["jobTemplate"]["spec"]["template"]["spec"]
    assert pod["serviceAccountName"] == "qbittorrent-watchdog"


def test_a_run_fits_its_deadline(tmp_path):
    """Three samples of two 30 s calls and a CPU read, two waits, the pod list, the thread
    sample, the restart and two pushes."""
    wd = load(tmp_path)
    job = next(d for d in DOCS if d["kind"] == "CronJob")["spec"]["jobTemplate"]["spec"]
    worst = (wd.SAMPLES * (2 * wd.TIMEOUT + wd.EXEC_TIMEOUT) + (wd.SAMPLES - 1) * wd.INTERVAL
             + 2 * wd.TIMEOUT + 2 * 10 + wd.THREAD_GAP + wd.EXEC_TIMEOUT)
    assert worst < job["activeDeadlineSeconds"]
