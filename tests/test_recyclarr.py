"""The rendered recyclarr CronJob runs the CLI, not the server.

Recyclarr 9 images run a long-lived server and reject bare CLI arguments; the
CronJob names the binary and clears the server URL so each run starts an
ephemeral server (docs/theater.md).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

THEATER = Path(__file__).resolve().parent.parent / "deploy" / "apps" / "theater"
CRONJOB = THEATER / "cronjob-recyclarr-sync.yaml"
# The v9 entrypoint exits 1 on these as the first argument.
BARE_CLI = {"sync", "list", "delete", "config", "migrate", "state"}


def doc(path: Path) -> dict:
    out = subprocess.run(["yq", "-o=json", "-I=0", ".", str(path)], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def container() -> dict:
    (c,) = doc(CRONJOB)["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]
    return c


def test_runs_the_cli_binary():
    args = container()["args"]
    assert args[0] not in BARE_CLI and not args[0].startswith("-"), f"entrypoint rejects {args[0]!r}"
    assert args[:2] == ["recyclarr", "sync"]


def test_ephemeral_server():
    env = {e["name"]: e.get("value") for e in container().get("env", [])}
    assert env.get("RECYCLARR_SERVER_URL") == "", "the CLI would wait for a server that is not running"


def test_base_urls_carry_the_url_base():
    # Recyclarr 9 does not follow the redirect an app with a URLBASE sends.
    config = doc(THEATER / "configmap-recyclarr-config.yaml")["data"]["recyclarr.yml"]
    for app in ("sonarr", "radarr"):
        containers = doc(THEATER / f"deployment-{app}.yaml")["spec"]["template"]["spec"]["containers"]
        (c,) = [c for c in containers if c["name"] == app]
        base = {e["name"]: e.get("value") for e in c["env"]}[f"{app.upper()}__SERVER__URLBASE"]
        urls = re.findall(rf"base_url: (http://{app}\.\S+)", config)
        assert urls and all(u.endswith(base) for u in urls), f"{app}: {urls} must end with {base}"
