"""The rendered recyclarr CronJob runs the CLI, not the server.

Recyclarr 9 images run a long-lived server and reject bare CLI arguments; the
CronJob names the binary and clears the server URL so each run starts an
ephemeral server (docs/theater.md).
"""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

CRONJOB = Path(__file__).resolve().parent.parent / "deploy" / "apps" / "theater" / "cronjob-recyclarr-sync.yaml"
# The v9 entrypoint exits 1 on these as the first argument.
BARE_CLI = {"sync", "list", "delete", "config", "migrate", "state"}


def container() -> dict:
    out = subprocess.run(["yq", "-o=json", "-I=0", ".", str(CRONJOB)], check=True, capture_output=True, text=True)
    (c,) = json.loads(out.stdout)["spec"]["jobTemplate"]["spec"]["template"]["spec"]["containers"]
    return c


def test_runs_the_cli_binary():
    args = container()["args"]
    assert args[0] not in BARE_CLI and not args[0].startswith("-"), f"entrypoint rejects {args[0]!r}"
    assert args[:2] == ["recyclarr", "sync"]


def test_ephemeral_server():
    env = {e["name"]: e.get("value") for e in container().get("env", [])}
    assert env.get("RECYCLARR_SERVER_URL") == "", "the CLI would wait for a server that is not running"
