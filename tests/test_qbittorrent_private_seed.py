"""apps/theater/qbittorrent-private.yaml: the private-seed script against a fake qBittorrent WebUI.

The script and preferences.json are taken from the ConfigMap with yq and pointed at a local server.
The login and restart tests each reproduce a bug that reached main and name its pull request.
"""
import http.server
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.parse

import pytest

from conftest import FIXTURES, REPO

MANIFEST = REPO / "apps/theater/qbittorrent-private.yaml"
ROOT_LINE = 'ROOT = "http://qbittorrent.theater.svc.cluster.local:8080"'
PREFS_LINE = 'PREFS_FILE = "/scripts/preferences.json"'
PRIVATE_HASH = "a" * 40


def configmap_key(key):
    return subprocess.run(["yq", f'.data["{key}"] | select(. != null)', str(MANIFEST)],
                          capture_output=True, text=True, check=True).stdout


MANAGED = json.loads(configmap_key("preferences.json"))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def fake_webui(port, login, prefs=None, ignored=()):
    """A qBittorrent WebUI whose auth/login answers `login` = (status, body).

    It keeps a preference store (the managed values unless `prefs` is given), applies
    setPreferences except for the `ignored` keys, lists one private torrent and records
    every POST as (path, form) in `srv.calls`.
    """
    store = dict(MANAGED if prefs is None else prefs)
    calls = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def reply(self, status, body=b"", ctype="text/plain"):
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            if self.path == "/api/v2/auth/login" and status in (200, 204):
                self.send_header("Set-Cookie", "SID=fake; path=/")
            self.end_headers()
            if body and status != 204:
                self.wfile.write(body)

        def do_GET(self):
            if self.path == "/":
                self.reply(200, b"<html></html>", "text/html")
            elif self.path == "/api/v2/app/preferences":
                self.reply(200, json.dumps(store).encode(), "application/json")
            elif self.path == "/api/v2/torrents/info":
                torrents = [{"hash": PRIVATE_HASH, "private": True, "category": "", "force_start": False}]
                self.reply(200, json.dumps(torrents).encode(), "application/json")
            else:
                self.reply(404)

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length") or 0)).decode()
            form = {k: v[0] for k, v in urllib.parse.parse_qs(raw).items()}
            if self.path != "/api/v2/auth/login":
                calls.append((self.path, form))
            if self.path == "/api/v2/auth/login":
                self.reply(login[0], login[1].encode())
            elif self.path == "/api/v2/app/setPreferences":
                store.update({k: v for k, v in json.loads(form["json"]).items() if k not in ignored})
                self.reply(200)
            elif self.path in ("/api/v2/torrents/createCategory", "/api/v2/torrents/setForceStart"):
                self.reply(200)
            else:
                self.reply(404)

        def log_message(self, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    srv.calls, srv.store = calls, store
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.fixture
def script(tmp_path):
    def make(port):
        src = configmap_key("private-seed.py")
        assert ROOT_LINE in src and PREFS_LINE in src and "time.sleep(10)" in src
        prefs = tmp_path / "preferences.json"
        prefs.write_text(configmap_key("preferences.json"))
        src = (src.replace(ROOT_LINE, f'ROOT = "http://127.0.0.1:{port}"')
               .replace(PREFS_LINE, f'PREFS_FILE = "{prefs}"')
               .replace("time.sleep(10)", "time.sleep(0.2)"))
        path = tmp_path / "private-seed.py"
        path.write_text(src)
        return path
    return make


def run(path):
    env = dict(os.environ, QBITTORRENT_USER="seed", QBITTORRENT_PASS="x")
    return subprocess.run([sys.executable, str(path)], capture_output=True, text=True, env=env, timeout=60)


def run_against(script, **webui):
    port = free_port()
    srv = fake_webui(port, (204, ""), **webui)
    try:
        return run(script(port)), srv
    finally:
        srv.shutdown()


def set_prefs_calls(srv):
    return [json.loads(form["json"]) for path, form in srv.calls if path == "/api/v2/app/setPreferences"]


def force_started(srv):
    return [form["hashes"] for path, form in srv.calls if path == "/api/v2/torrents/setForceStart"]


@pytest.mark.parametrize("login, ok", [
    ((204, ""), True),        # qBittorrent 5.2 (#443)
    ((200, "Ok."), True),     # before 5.2
    ((200, "Fails."), False),
    ((403, ""), False),
])
def test_login_reply_443(script, login, ok):
    # #443: qBittorrent 5.2 answers 204 with the session cookie; the job read it as a failed login.
    port = free_port()
    srv = fake_webui(port, login)
    try:
        r = run(script(port))
    finally:
        srv.shutdown()
    assert (r.returncode == 0) is ok, r.stdout + r.stderr
    if ok:
        assert "category private ok" in r.stdout


def test_waits_for_a_restarting_webui_1155(script):
    # #1155: during a qBittorrent restart the Service had no endpoint; the login got
    # "connection refused", the Job failed and the CronJob went Degraded.
    port = free_port()
    proc = subprocess.Popen([sys.executable, str(script(port))], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, env=dict(os.environ, QBITTORRENT_USER="seed", QBITTORRENT_PASS="x"))
    time.sleep(1)
    srv = fake_webui(port, (204, ""))
    try:
        out, err = proc.communicate(timeout=60)
    finally:
        srv.shutdown()
    assert proc.returncode == 0, out + err
    assert "waiting for qBittorrent" in out


def test_no_drift_sets_nothing(script):
    r, srv = run_against(script)
    assert r.returncode == 0, r.stdout + r.stderr
    assert set_prefs_calls(srv) == []
    assert f"preferences ok ({len(MANAGED)} managed, 0 changed)" in r.stdout
    assert force_started(srv) == [PRIVATE_HASH]


def test_drift_on_two_keys_is_set_in_one_call(script):
    live = dict(MANAGED, max_connec=201, dl_limit=0)
    r, srv = run_against(script, prefs=live)
    assert r.returncode == 0, r.stdout + r.stderr
    assert set_prefs_calls(srv) == [{"max_connec": 200, "dl_limit": 20971520}]
    assert "set max_connec 201 -> 200" in r.stdout
    assert "set dl_limit 0 -> 20971520" in r.stdout
    assert f"preferences ok ({len(MANAGED)} managed, 2 changed)" in r.stdout
    assert srv.store == MANAGED


def test_same_value_other_type_is_drift(script):
    # 1 == True in Python, not in the API's JSON.
    r, srv = run_against(script, prefs=dict(MANAGED, queueing_enabled=1))
    assert r.returncode == 0, r.stdout + r.stderr
    assert set_prefs_calls(srv) == [{"queueing_enabled": True}]


def test_ignored_key_fails_the_run_after_force_start(script):
    # qBittorrent ignores unknown or renamed keys silently: the read-back catches it.
    r, srv = run_against(script, prefs=dict(MANAGED, max_connec=201), ignored={"max_connec"})
    assert r.returncode == 1, r.stdout + r.stderr
    assert "preferences not applied: max_connec" in r.stderr
    assert "preferences ok" not in r.stdout
    assert force_started(srv) == [PRIVATE_HASH]
    assert "category private ok" in r.stdout


def test_managed_keys_exist_in_qbittorrent_5_3_1():
    # Names and JSON types of app/preferences, recorded from the live 5.3.1 API.
    known = json.loads((FIXTURES / "qbittorrent-5.3.1-preferences.json").read_text())
    for key, value in MANAGED.items():
        assert key in known, key
        assert known[key] == type(value).__name__, key
