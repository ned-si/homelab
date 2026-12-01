#!/usr/bin/env python3
"""Invite people to the Plex server from the operator's list (plex.tv API).

    PLEX_TOKEN=<owner token> scripts/plex-invite.py plex-invites.local.tsv
    PLEX_TOKEN=<owner token> scripts/plex-invite.py --apply plex-invites.local.tsv

The list is a local, git-ignored file (`*.local.*`): one invitee per line,
tab-separated, `#` starts a comment:

    <plex.tv email or username>[<TAB><library>,<library>...]

Libraries are exact titles of the server (Movies, TV Shows, Music, Home
Videos); without any, the invitee gets Movies and TV Shows. At most 20
invitees per run; a repeated invitee is an error.

Without --apply the script only reads plex.tv and prints `would invite`
lines. With --apply it sends one invitation per new invitee, with downloads
(sync), camera upload and channels off. An invitee already known to plex.tv
for this server (friend, shared user, Plex Home user) or with an invitation
pending is skipped: existing shares are never changed or removed. The HTTP
helper sends only GET, and POST only to the server's shared_servers URL.

The output names invitees: keep it on the Mac, never in git, issues or PRs.
Exit 0 when done, 1 when an invitation or a read failed, 2 on an invalid
list (nothing sent), 3 when PLEX_TOKEN is missing or refused (nothing sent).
Stdlib only. Spec: .kiro/specs/friends-media-requests (design.md "Plex
invitations").
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Callable, Optional

PLEX_TV = "https://plex.tv"
SERVER_NAME = "homelab-theater"
LIBRARIES = ("Movies", "TV Shows", "Music", "Home Videos")
DEFAULT_LIBRARIES = ("Movies", "TV Shows")
MAX_INVITEES = 20
EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
USERNAME = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
CLIENT_ID = "homelab-plex-invite"
POST_URL = re.compile(r"^https://plex\.tv/api/servers/[0-9A-Za-z]+/shared_servers$")

Transport = Callable[[str, str, dict, Optional[bytes]], "tuple[int, bytes]"]


class ListError(Exception):
    pass


class TokenError(Exception):
    pass


class ApiError(Exception):
    def __init__(self, method: str, url: str, status: int):
        super().__init__(f"{method} {url.split('?')[0]}: HTTP {status}")
        self.status = status


def parse_list(text: str) -> list[tuple[str, list[str]]]:
    """Invitees and their libraries; errors name the line number, never the invitee."""
    invitees: list[tuple[str, list[str]]] = []
    seen: set[str] = set()
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        fields = [f.strip() for f in line.split("\t")]
        if len(fields) > 2:
            raise ListError(f"line {n}: more than two tab-separated fields")
        who = fields[0]
        if not (EMAIL.match(who) or USERNAME.match(who)):
            raise ListError(f"line {n}: not an email or a Plex username")
        if who.lower() in seen:
            raise ListError(f"line {n}: invitee repeated")
        seen.add(who.lower())
        libs = list(DEFAULT_LIBRARIES)
        if len(fields) == 2 and fields[1]:
            libs = [t.strip() for t in fields[1].split(",")]
            for title in libs:
                if title not in LIBRARIES:
                    raise ListError(f"line {n}: unknown library {title!r}")
            if len(set(libs)) != len(libs):
                raise ListError(f"line {n}: library repeated")
        invitees.append((who, libs))
        if len(invitees) > MAX_INVITEES:
            raise ListError(f"line {n}: more than {MAX_INVITEES} invitees")
    return invitees


def urllib_transport(method: str, url: str, headers: dict, data: bytes | None) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


class PlexTv:
    def __init__(self, token: str, transport: Transport = urllib_transport):
        self.token = token
        self.transport = transport

    def call(self, method: str, url: str, body: dict | None = None,
             accept: str = "application/xml") -> bytes:
        if method == "GET":
            data = None
        elif method == "POST" and POST_URL.match(url):
            data = json.dumps(body).encode()
        else:
            raise ValueError(f"refused: {method} {url}")
        headers = {"X-Plex-Token": self.token, "X-Plex-Client-Identifier": CLIENT_ID,
                   "X-Plex-Product": CLIENT_ID, "Accept": accept}
        if data is not None:
            headers["Content-Type"] = "application/json"
        status, payload = self.transport(method, url, headers, data)
        if status == 401:
            raise TokenError("plex.tv refused PLEX_TOKEN (HTTP 401)")
        if status >= 300:
            raise ApiError(method, url, status)
        return payload

    def xml(self, path: str) -> ET.Element:
        return ET.fromstring(self.call("GET", PLEX_TV + path))

    def machine(self) -> str:
        resources = json.loads(self.call("GET", PLEX_TV + "/api/v2/resources?includeHttps=1",
                                         accept="application/json"))
        for r in resources:
            if r.get("name") == SERVER_NAME and r.get("owned") and "server" in r.get("provides", ""):
                return r["clientIdentifier"]
        raise ListError(f"no owned server named {SERVER_NAME}")

    def sections(self, machine: str) -> dict[str, int]:
        root = self.xml(f"/api/servers/{machine}")
        return {s.get("title"): int(s.get("id")) for s in root.iter("Section")}

    def known(self, machine: str) -> tuple[set[str], set[str]]:
        """Names of friends, Home and shared users; names with a pending invitation."""
        known: set[str] = set()
        for elem in list(self.xml("/api/users").iter("User")) + \
                list(self.xml(f"/api/servers/{machine}/shared_servers").iter("SharedServer")):
            known.update(_names(elem, "email", "username", "title"))
        pending: set[str] = set()
        for elem in self.xml("/api/invites/requested").iter("Invite"):
            pending.update(_names(elem, "email", "friendlyName", "username"))
        return known, pending

    def invite(self, machine: str, who: str, ids: list[int]) -> None:
        self.call("POST", f"{PLEX_TV}/api/servers/{machine}/shared_servers", {
            "server_id": machine,
            "shared_server": {"library_section_ids": ids, "invited_email": who},
            "sharing_settings": {"allowSync": "0", "allowCameraUpload": "0", "allowChannels": "0",
                                 "filterMovies": "", "filterTelevision": "", "filterMusic": ""},
        })


def _names(elem: ET.Element, *attrs: str) -> set[str]:
    return {elem.get(a).lower() for a in attrs if elem.get(a)}


def run(text: str, token: str | None, apply: bool, transport: Transport = urllib_transport,
        out: Callable[[str], None] = print, err: Callable[[str], None] = None) -> int:
    err = err or (lambda m: print(m, file=sys.stderr))
    try:
        invitees = parse_list(text)
    except ListError as exc:
        err(f"invalid list: {exc}")
        return 2
    if not token or re.search(r"\s", token):
        err("PLEX_TOKEN is missing or malformed")
        return 3
    plex = PlexTv(token, transport)
    try:
        machine = plex.machine()
        sections = plex.sections(machine)
        for _, libs in invitees:
            for title in libs:
                if title not in sections:
                    raise ListError(f"server has no library {title!r}")
        known, pending = plex.known(machine)
    except ListError as exc:
        err(f"invalid list: {exc}")
        return 2
    except TokenError as exc:
        err(str(exc))
        return 3
    except ApiError as exc:
        err(str(exc))
        return 1

    failed = 0
    for who, libs in invitees:
        titles = ", ".join(libs)
        if who.lower() in known:
            out(f"skip {who}: already known, unchanged")
        elif who.lower() in pending:
            out(f"skip {who}: invitation pending, unchanged")
        elif not apply:
            out(f"would invite {who}: {titles}")
        else:
            try:
                plex.invite(machine, who, [sections[t] for t in libs])
            except TokenError as exc:
                err(str(exc))
                return 3
            except ApiError as exc:
                out(f"failed {who}: HTTP {exc.status}")
                failed += 1
                continue
            out(f"invited {who}: {titles}")
    return 1 if failed else 0


def main(argv: list[str] | None = None, transport: Transport = urllib_transport) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("list", type=Path, help="the invitation list (tab-separated, git-ignored)")
    ap.add_argument("--apply", action="store_true", help="send the invitations (default: dry run)")
    args = ap.parse_args(argv)
    try:
        text = args.list.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        print(f"invalid list: cannot read: {exc.__class__.__name__}", file=sys.stderr)
        return 2
    return run(text, os.environ.get("PLEX_TOKEN"), args.apply, transport)


if __name__ == "__main__":
    sys.exit(main())
