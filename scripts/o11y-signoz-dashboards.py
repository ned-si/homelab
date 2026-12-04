#!/usr/bin/env python3
"""Create or replace the SigNoz dashboards of platform/o11y-compare/signoz/.

    KUBECONFIG=kubeconfig-homelab scripts/o11y-signoz-dashboards.py --dry-run
    KUBECONFIG=kubeconfig-homelab scripts/o11y-signoz-dashboards.py

Each file is a v2 dashboard (schemaVersion v6) rendered by
scripts/o11y-dashboards-render.py. The script opens its own
`kubectl -n signoz port-forward svc/signoz`, logs in as the SigNoz admin
(password from platform/secrets/signoz-sso.sops.yaml, key admin-password,
decrypted with sops; never printed, never in argv) and, per file, finds the
dashboard with the same title: none, it is created (POST /api/v2/dashboards);
one, it is replaced in place (PUT /api/v2/dashboards/<id>, same id and name).
--dry-run reads the same and prints what it would do. Exit 1 on a failed
step (password, port-forward, login, list, create, replace), named on stderr.

Stdlib only. Spec: .kiro/specs/observability-stack-choice (design "Dashboards").
"""
from __future__ import annotations

import argparse
import contextlib
import json
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Iterator

REPO = Path(__file__).resolve().parent.parent
DASHBOARDS = Path("platform/o11y-compare/signoz")
SECRET = Path("platform/secrets/signoz-sso.sops.yaml")
SOPS_LIB = Path("scripts/lib/sops-age.sh")
# The first account registered in the SigNoz UI (platform/secrets/signoz-sso.sops.yaml.example).
ADMIN_EMAIL = "admin@lilalala.com"
TIMEOUT_S = 15
PAGE = 200

# The password goes from sops to yq to this process's stdout pipe only.
PASSWORD_SCRIPT = (
    'set -o pipefail; . "$1" && sops_age_env >&2 && sops -d "$2" '
    '| yq -e \'select(.metadata.name == "signoz-sso") | .stringData["admin-password"]\''
)


class StepError(Exception):
    def __init__(self, step: str, detail: str):
        super().__init__(f"{step}: {detail}")
        self.step = step
        self.detail = detail


def call(base: str, method: str, path: str, step: str, token: str | None = None,
         body: dict | None = None) -> dict:
    """One JSON request; any HTTP or transport error becomes a StepError named step."""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(base + path, data=data, method=method)
    req.add_header("Accept", "application/json")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as e:
        raise StepError(step, f"{method} {path.split('?')[0]} answered {e.code}: {_error_text(e)}") from None
    except (urllib.error.URLError, OSError) as e:
        raise StepError(step, f"{method} {path.split('?')[0]} failed: {e}") from None
    try:
        return json.loads(raw) if raw else {}
    except ValueError:
        raise StepError(step, f"{method} {path.split('?')[0]} answered no JSON") from None


def _error_text(e: urllib.error.HTTPError) -> str:
    try:
        doc = json.loads(e.read() or b"{}")
    except ValueError:
        return "no JSON body"
    err = doc.get("error")
    if isinstance(err, dict):
        return str(err.get("message") or err)
    return str(err or doc)[:300]


def login(base: str, email: str, password: str) -> str:
    query = urllib.parse.urlencode({"email": email, "ref": base})
    ctx = call(base, "GET", f"/api/v2/sessions/context?{query}", "login")
    try:
        org = ctx["data"]["orgs"][0]["id"]
    except (KeyError, IndexError, TypeError):
        raise StepError("login", f"no organisation for {email}") from None
    doc = call(base, "POST", "/api/v2/sessions/email_password", "login",
               body={"email": email, "password": password, "orgId": org})
    token = (doc.get("data") or {}).get("accessToken")
    if not token:
        raise StepError("login", "no access token in the answer")
    return token


def list_dashboards(base: str, token: str) -> list[dict]:
    out: list[dict] = []
    while True:
        doc = call(base, "GET", f"/api/v2/dashboards?limit={PAGE}&offset={len(out)}", "list", token)
        data = doc.get("data") or {}
        page = data.get("dashboards") or []
        out += page
        if not page or len(out) >= int(data.get("total") or 0):
            return out


def _title(d: dict) -> str:
    return ((d.get("spec") or {}).get("display") or {}).get("name", "")


def sync(base: str, token_getter: Callable[[], str], dashboards: list[dict], dry_run: bool,
         out: Callable[[str], None] = print) -> None:
    token = token_getter()
    existing = list_dashboards(base, token)
    for d in dashboards:
        title = _title(d)
        matches = [e for e in existing if _title(e) == title]
        if len(matches) > 1:
            raise StepError("list", f"{len(matches)} dashboards titled {title!r}; keep one")
        if not matches:
            if dry_run:
                out(f"would create {title!r}")
                continue
            created = call(base, "POST", "/api/v2/dashboards", "create", token, d)
            out(f"created {title!r} ({(created.get('data') or {}).get('id', '?')})")
            continue
        (m,) = matches
        if m.get("locked") or m.get("legacy"):
            raise StepError("replace", f"{title!r} ({m.get('id')}) is locked or in the v1 schema; unlock or delete it")
        if dry_run:
            out(f"would replace {title!r} ({m['id']})")
            continue
        body = {"schemaVersion": d["schemaVersion"], "name": m["name"], "tags": d["tags"], "spec": d["spec"]}
        call(base, "PUT", f"/api/v2/dashboards/{m['id']}", "replace", token, body)
        out(f"replaced {title!r} ({m['id']})")


def admin_password(root: Path = REPO) -> str:
    try:
        r = subprocess.run(["bash", "-c", PASSWORD_SCRIPT, "bash", str(root / SOPS_LIB), str(root / SECRET)],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as e:
        raise StepError("password", f"could not run sops: {e}") from None
    password = r.stdout.strip()
    if r.returncode != 0 or not password:
        last = (r.stderr.strip().splitlines() or ["no message"])[-1]
        raise StepError("password", f"cannot read {SECRET} key admin-password ({last})")
    return password


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@contextlib.contextmanager
def port_forward(wait_s: float = 20) -> Iterator[str]:
    port = free_port()
    try:
        proc = subprocess.Popen(["kubectl", "-n", "signoz", "port-forward", "svc/signoz", f"{port}:8080"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        raise StepError("port-forward", f"could not start kubectl: {e}") from None
    try:
        deadline = time.monotonic() + wait_s
        while True:
            if proc.poll() is not None:
                raise StepError("port-forward", f"kubectl exited with {proc.returncode}")
            with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), timeout=1):
                break
            if time.monotonic() > deadline:
                raise StepError("port-forward", f"127.0.0.1:{port} not open after {wait_s:.0f} s")
            time.sleep(0.2)
        yield f"http://127.0.0.1:{port}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()


def load(root: Path = REPO) -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted((root / DASHBOARDS).glob("*.json"))]


def main(argv: list[str] | None = None, root: Path = REPO) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dry-run", action="store_true", help="read SigNoz and print what would change")
    args = parser.parse_args(argv)
    dashboards = load(root)
    try:
        password = admin_password(root)
        with port_forward() as base:
            sync(base, lambda: login(base, ADMIN_EMAIL, password), dashboards, args.dry_run)
    except StepError as e:
        print(f"error: {e.step}: {e.detail}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
