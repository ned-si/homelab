"""The Grafana reader of Home Assistant's statistics stays read-only.

The role `ha_statistics_reader` (apps/home/database.yaml) logs in with no
other attribute, and the PostSync Job (apps/home/statistics-reader.yaml)
grants it SELECT and USAGE only: Grafana is public behind Keycloak, so the
role must never reach the `states` table or write anything
(docs/home-automation.md#energy).
"""
from __future__ import annotations

import json
import re
import subprocess

from conftest import REPO

DATABASE = REPO / "apps" / "home" / "database.yaml"
JOB = REPO / "apps" / "home" / "statistics-reader.yaml"
READER_SECRET = REPO / "apps" / "secrets" / "ha-statistics-reader.sops.yaml"
ROLE = "ha_statistics_reader"
TABLES = {"public.statistics", "public.statistics_short_term", "public.statistics_meta", "homelab.tariffs"}


def yq(expr: str, path) -> object:
    out = subprocess.run(["yq", "-o=json", expr, str(path)], check=True, capture_output=True, text=True)
    return json.loads(out.stdout)


def role() -> dict:
    (found,) = [r for r in yq(".spec.managed.roles", DATABASE) if r["name"] == ROLE]
    return found


def job() -> dict:
    return yq(".", JOB)


def script() -> str:
    (container,) = job()["spec"]["template"]["spec"]["containers"]
    return "\n".join(container["args"])


def test_role_logs_in_with_nothing_else():
    r = role()
    assert r["login"] is True and r["ensure"] == "present"
    for attr in ("superuser", "createdb", "createrole", "replication", "bypassrls"):
        assert r[attr] is False, attr
    assert not r.get("inRoles"), "no role membership"
    assert 0 < r["connectionLimit"] <= 10


def test_role_password_is_the_sealed_secret():
    # Names are not encrypted, so the sealed file is readable without the key.
    assert role()["passwordSecret"]["name"] == yq(".metadata.name", READER_SECRET)
    assert yq(".metadata.namespace", READER_SECRET) == "home"


def test_job_grants_only_reads():
    grants = re.findall(r"GRANT\s+(.+?)\s+ON\s+(.+?)\s+TO\s+(\w+)", script(), re.S)
    assert grants
    tables = set()
    for privilege, target, grantee in grants:
        assert grantee == ROLE
        assert privilege in ("SELECT", "USAGE"), privilege
        if privilege == "SELECT":
            tables |= {t.strip() for t in target.removeprefix("TABLE ").split(",")}
        else:
            assert target == "SCHEMA homelab"
    assert tables == TABLES
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|ALL|CREATE)\b[^;]*\bTO\s+" + ROLE, script())
    assert "pg_read_all_data" not in script()


def test_job_mounts_its_secrets_read_only():
    spec = job()["spec"]["template"]["spec"]
    secrets = {v["name"]: v["secret"]["secretName"] for v in spec["volumes"] if "secret" in v}
    assert secrets == {"creds": "home-assistant-postgresql-app", "tariffs": "energy-tariffs"}
    (container,) = spec["containers"]
    mounts = {m["name"]: m for m in container["volumeMounts"]}
    assert all(mounts[name].get("readOnly") is True for name in secrets)


def test_bad_tariffs_keep_the_old_periods():
    """A load failure is logged and the sync goes on (design: a bad reseal must not roll back HA)."""
    s = script()
    assert re.search(r"BEGIN;\s*TRUNCATE homelab\.tariffs;\s*\\copy homelab\.tariffs FROM '/tariffs/tariffs\.csv'"
                     r" WITH \(FORMAT csv\)\s*COMMIT;", s)
    assert "FAIL: tariffs.csv not loaded, previous periods kept" in s
    annotations = job()["metadata"]["annotations"]
    assert annotations["argocd.argoproj.io/hook"] == "PostSync"
    assert int(annotations["argocd.argoproj.io/sync-wave"]) < 10, "before postsync-smoke"
