"""scripts/plex-invite.py against a fake plex.tv (no network)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("plex_invite", ROOT / "scripts" / "plex-invite.py")
inv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(inv)

MACHINE = "0123abcd"
SHARED = f"https://plex.tv/api/servers/{MACHINE}/shared_servers"
SECTIONS = {"Movies": 101, "TV Shows": 102, "Music": 103, "Home Videos": 104}


class FakePlexTv:
    """The read endpoints of design.md "Plex invitations"; records every call."""

    def __init__(self, users=(), shared=(), pending=(), post_status=200, status=None):
        self.users, self.shared, self.pending = users, shared, pending
        self.post_status = post_status
        self.status = status or {}
        self.calls: list[tuple[str, str, dict | None]] = []

    def __call__(self, method, url, headers, data):
        assert headers["X-Plex-Token"] == "t0k"
        self.calls.append((method, url, json.loads(data) if data else None))
        path = url.split("?")[0].removeprefix("https://plex.tv")
        if path in self.status:
            return self.status[path], b""
        if method == "POST":
            assert url == SHARED and headers["Content-Type"] == "application/json"
            return self.post_status, b"<MediaContainer/>"
        assert method == "GET"
        if path == "/api/v2/resources":
            return 200, json.dumps([
                {"name": "other", "owned": True, "provides": "server", "clientIdentifier": "zz"},
                {"name": "homelab-theater", "owned": True, "provides": "server",
                 "clientIdentifier": MACHINE}]).encode()
        if path == f"/api/servers/{MACHINE}":
            secs = "".join(f'<Section id="{i}" key="{n}" title="{t}"/>'
                           for n, (t, i) in enumerate(SECTIONS.items(), 1))
            return 200, f"<MediaContainer><Server>{secs}</Server></MediaContainer>".encode()
        if path == "/api/users":
            return 200, ("<MediaContainer>" + "".join(self.users) + "</MediaContainer>").encode()
        if path == f"/api/servers/{MACHINE}/shared_servers":
            return 200, ("<MediaContainer>" + "".join(self.shared) + "</MediaContainer>").encode()
        if path == "/api/invites/requested":
            return 200, ("<MediaContainer>" + "".join(self.pending) + "</MediaContainer>").encode()
        raise AssertionError(f"unexpected {method} {url}")

    def posts(self):
        return [c for c in self.calls if c[0] != "GET"]


def run(text, fake, apply=False, token="t0k"):
    out, err = [], []
    code = inv.run(text, token, apply, transport=fake, out=out.append, err=err.append)
    return code, out, err


def test_dry_run_sends_nothing():
    fake = FakePlexTv()
    code, out, _ = run("new@example.org\n", fake)
    assert code == 0
    assert out == ["would invite new@example.org: Movies, TV Shows"]
    assert fake.posts() == []


def test_apply_posts_listed_libraries_with_sharing_off():
    fake = FakePlexTv()
    code, out, _ = run("# friends\nnew@example.org\nkin_1\tMovies, Home Videos  # relative\n", fake, apply=True)
    assert code == 0
    assert out == ["invited new@example.org: Movies, TV Shows", "invited kin_1: Movies, Home Videos"]
    posts = fake.posts()
    assert [p[1] for p in posts] == [SHARED, SHARED]
    first, second = posts[0][2], posts[1][2]
    assert first["server_id"] == MACHINE
    assert first["shared_server"] == {"library_section_ids": [101, 102], "invited_email": "new@example.org"}
    assert second["shared_server"]["library_section_ids"] == [101, 104]
    assert first["sharing_settings"] == {"allowSync": "0", "allowCameraUpload": "0", "allowChannels": "0",
                                         "filterMovies": "", "filterTelevision": "", "filterMusic": ""}


def test_home_videos_only_when_listed():
    fake = FakePlexTv()
    run("a@example.org\nb@example.org\tMusic\n", fake, apply=True)
    for _, _, body in fake.posts():
        assert SECTIONS["Home Videos"] not in body["shared_server"]["library_section_ids"]


@pytest.mark.parametrize("kind", ["friend", "home", "shared", "pending"])
def test_known_or_pending_is_skipped(kind):
    fake = FakePlexTv(
        users=['<User id="1" title="Friend" username="pal" email="Pal@Example.org"/>',
               '<User id="2" title="Kid" username="" email="" home="1"/>'],
        shared=['<SharedServer id="9" username="sharee" email="sharee@example.org"/>'],
        pending=['<Invite id="5" email="" friendlyName="waiting"/>'],
    )
    who = {"friend": "pal@example.org", "home": "Kid", "shared": "SHAREE@example.org", "pending": "waiting"}[kind]
    code, out, _ = run(f"{who}\n", fake, apply=True)
    assert code == 0
    reason = "invitation pending" if kind == "pending" else "already known"
    assert out == [f"skip {who}: {reason}, unchanged"]
    assert fake.posts() == []


@pytest.mark.parametrize("text, message", [
    ("not an email!\n", "line 1: not an email or a Plex username"),
    ("a@example.org\tMovies\textra\n", "line 1: more than two tab-separated fields"),
    ("a@example.org\nA@example.org\n", "line 2: invitee repeated"),
    ("a@example.org\tMovies,Films\n", "line 1: unknown library 'Films'"),
    ("a@example.org\tMovies,Movies\n", "line 1: library repeated"),
    ("".join(f"u{i}\n" for i in range(21)), "line 21: more than 20 invitees"),
])
def test_invalid_list_fails_before_any_request(text, message):
    fake = FakePlexTv()
    code, _, err = run(text, fake, apply=True)
    assert code == 2
    assert err == [f"invalid list: {message}"]
    assert fake.calls == []


def test_error_names_the_line_not_the_invitee():
    _, _, err = run("ok@example.org\nsecret person@example.org\n", FakePlexTv())
    assert "secret" not in err[0] and "line 2" in err[0]


@pytest.mark.parametrize("token", [None, "", "t0 k"])
def test_missing_token_exits_3(token):
    fake = FakePlexTv()
    assert run("a@example.org\n", fake, token=token)[0] == 3
    assert fake.calls == []


def test_refused_token_exits_3():
    fake = FakePlexTv(status={"/api/v2/resources": 401})
    code, _, err = run("a@example.org\n", fake, apply=True)
    assert code == 3 and "401" in err[0]
    assert fake.posts() == []


def test_library_missing_on_server_exits_2(monkeypatch):
    monkeypatch.delitem(SECTIONS, "Music")
    fake = FakePlexTv()
    code, _, err = run("a@example.org\tMusic\n", fake, apply=True)
    assert code == 2 and err == ["invalid list: server has no library 'Music'"]
    assert fake.posts() == []


def test_server_missing_exits_2(monkeypatch):
    monkeypatch.setattr(inv, "SERVER_NAME", "absent")
    code, _, _ = run("a@example.org\n", FakePlexTv(), apply=True)
    assert code == 2


def test_read_error_exits_1_before_any_post():
    fake = FakePlexTv(status={"/api/invites/requested": 500})
    code, _, err = run("a@example.org\n", fake, apply=True)
    assert code == 1 and err == ["GET https://plex.tv/api/invites/requested: HTTP 500"]
    assert fake.posts() == []


def test_failed_post_continues_and_exits_1():
    fake = FakePlexTv(post_status=400)
    code, out, _ = run("a@example.org\nb@example.org\n", fake, apply=True)
    assert code == 1
    assert out == ["failed a@example.org: HTTP 400", "failed b@example.org: HTTP 400"]


def test_helper_refuses_put_delete_and_other_posts():
    plex = inv.PlexTv("t0k", transport=FakePlexTv())
    for method, url in [("PUT", SHARED), ("DELETE", SHARED + "/9"),
                        ("POST", "https://plex.tv/api/v2/friends"), ("POST", SHARED + "/9")]:
        with pytest.raises(ValueError):
            plex.call(method, url, {})


def test_main_reads_the_file(tmp_path, monkeypatch, capsys):
    lst = tmp_path / "plex-invites.local.tsv"
    lst.write_text("a@example.org\n")
    monkeypatch.setenv("PLEX_TOKEN", "t0k")
    assert inv.main([str(lst)], transport=FakePlexTv()) == 0
    assert "would invite a@example.org" in capsys.readouterr().out
    assert inv.main([str(tmp_path / "absent")]) == 2
