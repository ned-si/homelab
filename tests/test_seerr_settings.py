"""apps/seerr/settings.yaml's script against a fake Seerr API (no network).

The fake keeps state as Seerr v3.5.2 does: the API key maps to user 1 (403
without it), PUT on a manager and POST on a notification agent replace the
whole object, POST on main and network merge.
"""
from __future__ import annotations

import copy
import json
import subprocess
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
SOURCE = subprocess.run(
    ["yq", 'select(.kind == "ConfigMap") | .data."settings.py"', str(REPO / "apps" / "seerr" / "settings.yaml")],
    check=True, capture_output=True, text=True).stdout
s = types.ModuleType("seerr_settings")
exec(compile(SOURCE, "settings.py", "exec"), s.__dict__)

ENV = {"API_KEY": "apikey-0001", "PLEX_TOKEN": "plextoken-0002", "RADARR_API_KEY": "filmkey-0003",
       "SONARR_API_KEY": "serieskey-0004"}
SECRETS = tuple(ENV.values())
AGENTS_ON = {"webpush": True, "email": False}


class FakeSeerr:
    def __init__(self, users=0, libraries=("Movies", "TV Shows", "Anime", "Music", "Home Videos"), profiles=("HD-Original",),
                 plex_status=200, ready_after=0):
        self.users = users
        self.plex_status = plex_status
        self.ready_after = ready_after
        self.main = {"apiKey": "apikey-0001", "localLogin": True, "mediaServerLogin": True, "newPlexLogin": True,
                     "mediaServerType": 4, "defaultPermissions": 32, "locale": "fr",
                     "defaultQuotas": {"movie": {}, "tv": {}}, "cacheImages": False}
        self.network = {"trustProxy": False, "csrfProtection": False, "forceIpv4First": False}
        self.public = {"initialized": False}
        self.plex = {"name": "", "machineId": "", "ip": "", "port": 32400, "useSsl": False, "libraries": []}
        self.plex_libraries = [{"id": str(i), "name": n, "enabled": False} for i, n in enumerate(libraries, 1)]
        self.profiles = [{"id": 10 + i, "name": n} for i, n in enumerate(("Any",) + tuple(profiles))]
        self.managers = {"radarr": [], "sonarr": []}
        self.roots = {"radarr": [{"id": 1, "path": "/data/media/movies"}],
                      "sonarr": [{"id": 2, "path": "/data/media/tv-shows"}]}
        self.agents = {a: {"enabled": AGENTS_ON.get(a, False), "options": {"x": a}} for a in s.AGENTS}
        self.writes: list[tuple[str, str]] = []
        self.calls = 0

    def __call__(self, method, url, headers, data):
        self.calls += 1
        path = url.removeprefix(s.BASE)
        body = json.loads(data) if data else None
        if method != "GET":
            self.writes.append((method, path))
        if path == "/status":
            return (200, b'{"version": "3.5.2"}') if self.calls > self.ready_after else (503, b"")
        if path == "/auth/plex":
            assert "X-Api-Key" not in headers and body == {"authToken": "plextoken-0002"}
            if self.plex_status != 200:
                return self.plex_status, b""
            self.users = 1
            self.main["mediaServerType"] = 1
            return 200, b"{}"
        if path == "/settings/public":
            return 200, json.dumps(self.public).encode()
        if headers.get("X-Api-Key") != "apikey-0001" or not self.users:
            return 403, b""
        out = self.route(method, path, body)
        return 200, json.dumps(out).encode()

    def route(self, method, path, body):
        if path == "/settings/main":
            if method == "POST":
                self.main.update(copy.deepcopy(body))
            return self.main
        if path == "/settings/network":
            if method == "POST":
                self.network.update(body)
            return self.network
        if path == "/settings/plex":
            if method == "POST":
                self.plex.update(body, machineId="abc", name="homelab-theater")
            return self.plex
        if path == "/settings/plex/library/sync":
            return self.plex_libraries
        if path.startswith("/settings/plex/library/"):
            lib = next(lib for lib in self.plex_libraries if lib["id"] == path.rsplit("/", 1)[1])
            lib["enabled"] = body["enabled"]
            return lib
        if path == "/settings/initialize":
            self.public["initialized"] = True
            return self.public
        if path.startswith("/settings/notifications/"):
            agent = path.rsplit("/", 1)[1]
            if method == "POST":
                self.agents[agent] = body
            return self.agents[agent]
        for app in ("radarr", "sonarr"):
            entries = self.managers[app]
            if path == f"/settings/{app}/test":
                assert body["apiKey"] == ENV[f"{app.upper()}_API_KEY"]
                return {"profiles": self.profiles, "rootFolders": self.roots[app]}
            if path == f"/settings/{app}":
                if method == "POST":
                    entries.append(dict(body, id=len(entries)))
                return entries
            if path.startswith(f"/settings/{app}/"):
                i = int(path.rsplit("/", 1)[1])
                entries[i] = dict(body, id=i)
                return entries[i]
        raise AssertionError(f"unexpected {method} {path}")


def run(fake, env=ENV):
    lines: list[str] = []
    clock = iter(range(0, 10000, 5))
    s.run(env, transport=fake, out=lines.append, clock=lambda: next(clock), sleep=lambda t: None)
    return lines


def sections(lines):
    return [line for line in lines if line.startswith("seerr: ")]


def test_bootstrap_then_settings():
    fake = FakeSeerr(users=0)
    lines = run(fake)
    assert sections(lines)[0] == "seerr: bootstrap updated"
    assert lines[-1] == "seerr: initialize updated"
    assert fake.main["defaultPermissions"] == 160
    assert fake.main["defaultQuotas"] == {"movie": {"quotaLimit": 3, "quotaDays": 7},
                                          "tv": {"quotaLimit": 3, "quotaDays": 7}}
    assert {k: fake.main[k] for k in ("localLogin", "mediaServerLogin", "newPlexLogin", "mediaServerType", "locale")} \
        == {"localLogin": False, "mediaServerLogin": True, "newPlexLogin": True, "mediaServerType": 1, "locale": "en"}
    assert fake.network["trustProxy"] is True and fake.network["csrfProtection"] is False
    assert fake.public["initialized"] is True


def test_existing_user_skips_the_sign_in():
    fake = FakeSeerr(users=1)
    lines = run(fake)
    assert sections(lines)[0] == "seerr: bootstrap ok"
    assert ("POST", "/auth/plex") not in fake.writes


def test_failed_bootstrap_exits():
    with pytest.raises(SystemExit, match="POST auth/plex: HTTP 401"):
        run(FakeSeerr(users=0, plex_status=401))


def test_second_run_is_all_ok():
    fake = FakeSeerr(users=0)
    run(fake)
    fake.writes.clear()
    lines = run(fake)
    assert all(line.endswith(" ok") for line in sections(lines)), lines
    # The manager tests and the library sync read; nothing else is written.
    assert [w for w in fake.writes if not w[1].endswith(("/test", "/library/sync"))] == []


@pytest.mark.parametrize("libraries", [("Movies", "TV Shows", "Anime", "Music", "Home Videos"), ("Movies", "TV Shows", "Anime", "Music")])
def test_only_movies_tv_and_anime_enabled(libraries):
    fake = FakeSeerr(users=1, libraries=libraries)
    run(fake)
    assert {lib["name"] for lib in fake.plex_libraries if lib["enabled"]} == {"Movies", "TV Shows", "Anime"}


def test_missing_library_fails():
    with pytest.raises(SystemExit, match="plex: no library TV Shows"):
        run(FakeSeerr(users=1, libraries=("Movies", "Anime", "Music")))


def test_missing_profile_fails():
    with pytest.raises(SystemExit, match="radarr: no profile HD-Original"):
        run(FakeSeerr(users=1, profiles=("HD-Kids-FR",)))


def test_full_manager_entries():
    fake = FakeSeerr(users=1)
    fake.managers["radarr"].append({"id": 0, "name": "Old", "isDefault": False})
    lines = run(fake)
    assert "radarr: extra entry Old, left" in lines
    (radarr,) = [e for e in fake.managers["radarr"] if e["name"] == "Films"]
    assert radarr["activeProfileName"] == "HD-Original" and radarr["activeProfileId"] == 11
    assert radarr["externalUrl"] == "" and radarr["is4k"] is False and radarr["isDefault"] is True
    assert radarr["minimumAvailability"] == "released" and radarr["activeDirectory"] == "/data/media/movies"
    # Seerr's Radarr and Sonarr scans skip a server without it.
    assert radarr["syncEnabled"] is True
    (sonarr,) = fake.managers["sonarr"]
    assert sonarr["name"] == "Séries" and sonarr["enableSeasonFolders"] is True
    assert sonarr["activeAnimeProfileName"] == "HD-Original" and sonarr["externalUrl"] == ""
    # A UI edit is replaced by the whole wanted object.
    sonarr["externalUrl"] = "https://example.org"
    sonarr["ui"] = True
    assert "seerr: sonarr updated" in run(fake)
    assert fake.managers["sonarr"][0]["externalUrl"] == "" and "ui" not in fake.managers["sonarr"][0]


@pytest.mark.parametrize("order", [1, -1])
def test_root_folder_by_path(order):
    fake = FakeSeerr(users=1)
    fake.roots["sonarr"] = [{"id": 2, "path": "/data/media/tv-shows"}, {"id": 3, "path": "/data/media/anime"}][::order]
    run(fake)
    (sonarr,) = fake.managers["sonarr"]
    assert sonarr["activeDirectory"] == sonarr["activeAnimeDirectory"] == "/data/media/tv-shows"


def test_missing_root_folder_fails():
    fake = FakeSeerr(users=1)
    fake.roots["sonarr"] = [{"id": 3, "path": "/data/media/anime"}]
    with pytest.raises(SystemExit, match="sonarr: no root folder /data/media/tv-shows"):
        run(fake)


def test_every_agent_off():
    fake = FakeSeerr(users=1)
    assert "seerr: notifications updated" in run(fake)
    assert not any(a["enabled"] for a in fake.agents.values())
    assert fake.agents["webpush"]["options"] == {"x": "webpush"}


def test_media_server_type_restored():
    fake = FakeSeerr(users=1)
    fake.main.update(mediaServerType=4, localLogin=True)
    run(fake)
    assert fake.main["mediaServerType"] == 1 and fake.main["localLogin"] is False


def test_waits_for_seerr():
    fake = FakeSeerr(users=1, ready_after=3)
    assert run(fake)[-1].startswith("seerr: initialize")


def test_not_ready_fails():
    fake = FakeSeerr(users=1, ready_after=10**6)
    with pytest.raises(SystemExit, match="seerr: not ready after 300 s"):
        run(fake)


def test_missing_env_fails_before_any_call():
    fake = FakeSeerr()
    with pytest.raises(SystemExit, match="seerr: missing SONARR_API_KEY"):
        run(fake, env=dict(ENV, SONARR_API_KEY=""))
    assert fake.calls == 0


def test_no_secret_in_output():
    fake = FakeSeerr(users=0)
    lines = run(fake)
    run(fake)
    assert not [line for line in lines if any(v in line for v in SECRETS)]
    with pytest.raises(SystemExit) as e:
        run(FakeSeerr(users=0, plex_status=500))
    assert not any(v in str(e.value) for v in SECRETS)
