"""scripts/anime_batch_gate.py rules on fixture API answers, and the
scripts/anime-batch-gate.sh wrapper with a fake kubectl. No network."""
from __future__ import annotations

import copy
import datetime as dt
import importlib.util
import os
import subprocess
import textwrap

import pytest

from conftest import FIXTURES, REPO

spec = importlib.util.spec_from_file_location("anime_batch_gate", REPO / "scripts" / "anime_batch_gate.py")
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)

DIR = FIXTURES / "anime-batch-gate"
WRAPPER = REPO / "scripts" / "anime-batch-gate.sh"
NOW = dt.datetime(2026, 12, 8, 12, 0, tzinfo=dt.timezone.utc)
ARGS = {"episodes": 12, "seasons": 1, "titles": 2, "estimate": 10.0}


BASE = gate.load(DIR)


@pytest.fixture
def data():
    return copy.deepcopy(BASE)


def run(data, **args):
    return gate.verdict(data, {**ARGS, **args}, NOW)


def sonarr(data, name):
    return next(i for i in data["sonarr-indexer"] if i["name"] == name)


def set_field(indexer, name, value):
    next(f for f in indexer["fields"] if f["name"] == name)["value"] = value


def test_all_clear(data):
    assert run(data) == []


def test_df_parsed():
    assert BASE["df"] == {"size": 27026590720 * 1024, "used": 13178650624 * 1024}


@pytest.mark.parametrize(("used", "expected"), [(837 * 10**9 - 1, []), (837 * 10**9, ["disk"])])
def test_disk_at_85_percent(data, used, expected):
    # 3 GB still downloading in the fixture + the 10 GB estimate.
    data["df"] = {"size": 1000 * 10**9, "used": used}
    assert run(data) == expected


def test_disk_counts_only_incomplete_torrents(data):
    data["df"] = {"size": 1000 * 10**9, "used": 837 * 10**9 - 1}
    data["torrents"][0]["amount_left"] = 10**12  # complete: progress 1
    assert run(data) == []


@pytest.mark.parametrize(("records", "expected"), [(25, []), (26, ["anime-queue"])])
def test_anime_queue(data, records, expected):
    data["sonarr-queue"]["records"] = (
        [{"id": n, "series": {"seriesType": "anime"}} for n in range(records)]
        + [{"id": 100 + n, "series": {"seriesType": "standard"}} for n in range(30)])
    assert run(data) == expected


@pytest.mark.parametrize(("queued", "expected"), [(20, []), (21, ["queued"])])
def test_queued_downloads(data, queued, expected):
    data["torrents"] = [{"hash": str(n), "state": "queuedDL", "progress": 0, "amount_left": 0}
                        for n in range(queued)]
    assert run(data) == expected


def back_off(source, *names):
    hours = " for more than 6 hours" if source == "IndexerLongTermStatusCheck" else ""
    return {"source": source, "type": "warning",
            "message": f"Indexers unavailable due to failures{hours}: {', '.join(names)}"}


@pytest.mark.parametrize("source", ["IndexerStatusCheck", "IndexerLongTermStatusCheck"])
def test_automatic_indexer_backed_off_in_sonarr(data, source):
    data["sonarr-health"].append(back_off(source, "C411 (Prowlarr)", "LimeTorrents (Prowlarr)"))
    assert run(data) == ["indexers"]


def test_sonarr_back_off_message_unparsed_waits(data):
    data["sonarr-health"].append({"source": "IndexerStatusCheck", "message": "Indexer kaputt"})
    assert run(data) == ["indexers"]


def test_automatic_indexer_backed_off_in_prowlarr_matched_by_base_url(data):
    # LimeTorrents' Sonarr copy points at Prowlarr 7 whatever its own id.
    sonarr(data, "LimeTorrents (Prowlarr)")["id"] = 70
    data["prowlarr-indexerstatus"].append({"indexerId": 7, "disabledTill": "2026-12-08T12:00:01.1234567Z"})
    assert run(data) == ["indexers"]


def test_manual_indexer_backed_off_is_ignored(data):
    data["prowlarr-indexerstatus"].append({"indexerId": 16, "disabledTill": "2030-01-01T00:00:00Z"})
    data["sonarr-health"].append(back_off("IndexerLongTermStatusCheck", "C411 (Prowlarr)"))
    assert run(data) == []


def test_past_back_off_is_ignored(data):
    data["prowlarr-indexerstatus"] = [{"indexerId": 22, "disabledTill": "2026-12-08T11:59:59Z"}]
    assert run(data) == []


def test_nyaa_disabled(data):
    next(i for i in data["prowlarr-indexer"] if i["name"] == "Nyaa.si")["enable"] = False
    assert run(data) == ["nyaa"]


def test_nyaa_missing(data):
    data["prowlarr-indexer"] = [i for i in data["prowlarr-indexer"] if i["name"] != "Nyaa.si"]
    assert "nyaa" in run(data)


@pytest.mark.parametrize(("used", "expected"), [(2950, []), (2951, ["nyaa-limit"])])
def test_nyaa_query_limit(data, used, expected):
    # 12 episodes, 1 season, 2 titles: 1 x 2 + 12 x 2 x 2 = 50 queries.
    stats = data["prowlarr-indexerstats"]["indexers"][0]
    stats["numberOfQueries"], stats["numberOfRssQueries"] = used - 50, 50
    assert run(data) == expected


def test_nyaa_query_limit_counts_seasons_and_titles(data):
    # 62 + 36 used; 50 x 20 + 50 x 2 x 20 = 3000 more.
    assert run(data, episodes=50, seasons=50, titles=20) == ["nyaa-limit"]


def test_world_torrent_without_multi_languages(data):
    set_field(sonarr(data, "World-torrent (Prowlarr)"), "multiLanguages", [])
    assert run(data) == ["multi-languages"]


def test_c411_copy_missing(data):
    data["sonarr-indexer"] = [i for i in data["sonarr-indexer"] if i["name"] != "C411 (Prowlarr)"]
    assert run(data) == ["multi-languages"]


def test_nyaa_with_multi_languages(data):
    set_field(sonarr(data, "Nyaa.si (Prowlarr)"), "multiLanguages", [-2, 2])
    assert run(data) == ["multi-languages"]


def test_indexers_matched_by_prowlarr_id_not_name(data):
    for i in data["sonarr-indexer"]:
        i["name"] = f"renamed {i['id']}"
    data["sonarr-health"] = []
    assert run(data) == []
    set_field(sonarr(data, "renamed 25"), "multiLanguages", [2])
    assert run(data) == ["multi-languages"]


def test_several_rules_in_order(data):
    data["df"] = {"size": 1, "used": 1}
    next(i for i in data["prowlarr-indexer"] if i["name"] == "Nyaa.si")["enable"] = False
    assert run(data) == ["disk", "nyaa"]


@pytest.mark.parametrize("argv", [
    [], ["12", "1", "2"], ["12", "1", "2", "10", "1"],
    ["0", "1", "2", "10"], ["251", "1", "2", "10"], ["1.5", "1", "2", "10"], ["x", "1", "2", "10"],
    ["12", "0", "2", "10"], ["12", "51", "2", "10"],
    ["12", "1", "0", "10"], ["12", "1", "21", "10"],
    ["12", "1", "2", "0.5"], ["12", "1", "2", "301"], ["12", "1", "2", "nan"],
])
def test_argument_out_of_range(argv, capsys):
    assert gate.main(["check", *argv]) == 2
    assert "usage" in capsys.readouterr().err


def test_arguments_in_range():
    assert gate.parse_args(["250", "50", "20", "300"]) == {"episodes": 250, "seasons": 50, "titles": 20,
                                                          "estimate": 300.0}
    assert gate.parse_args(["1", "1", "1", "1"])["estimate"] == 1.0


def test_unreadable_answer(tmp_path, capsys):
    for f in DIR.iterdir():
        (tmp_path / f.name).write_bytes(f.read_bytes())
    (tmp_path / "sonarr-queue.json").write_text("<html>502</html>")
    assert gate.main(["verdict", str(tmp_path), "12", "1", "2", "10"]) == 2
    (tmp_path / "sonarr-queue.json").write_text("[]")
    assert gate.main(["verdict", str(tmp_path), "12", "1", "2", "10"]) == 2
    (tmp_path / "sonarr-queue.json").unlink()
    assert gate.main(["verdict", str(tmp_path), "12", "1", "2", "10"]) == 2
    assert "cannot read" in capsys.readouterr().err


def test_bad_time_is_exit_2(data):
    data["prowlarr-indexerstatus"] = [{"indexerId": 7, "disabledTill": "soon"}]
    with pytest.raises(gate.GateError):
        run(data)


def test_since_is_24_hours_ago(capsys):
    assert gate.main(["since"]) == 0
    since = dt.datetime.strptime(capsys.readouterr().out.strip(), "%Y-%m-%dT%H:%M:%SZ")
    age = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - since
    assert dt.timedelta(hours=24) <= age < dt.timedelta(hours=24, minutes=1)


FAKE_KUBECTL = textwrap.dedent("""\
    #!/bin/bash
    # Fake kubectl: answers the gate's reads from the fixture directory.
    echo "$*" >> "$FAKE_KUBECTL_LOG"
    case "$*" in *"${FAKE_KUBECTL_FAIL:-no-such-call}"*) echo "error: connection refused" >&2; exit 1 ;; esac
    d=$FAKE_KUBECTL_DIR
    case "$*" in
      *"df -kP /data"*) cat "$d/df.txt" ;;
      *api/v2/torrents/info*) cat "$d/torrents.json" ;;
      *sonarr/api/v3/queue*) cat "$d/sonarr-queue.json" ;;
      *sonarr/api/v3/health*) cat "$d/sonarr-health.json" ;;
      *sonarr/api/v3/indexer*) cat "$d/sonarr-indexer.json" ;;
      *prowlarr/api/v1/indexerstatus*) cat "$d/prowlarr-indexerstatus.json" ;;
      *prowlarr/api/v1/indexerstats?startDate=*) cat "$d/prowlarr-indexerstats.json" ;;
      *prowlarr/api/v1/indexer*) cat "$d/prowlarr-indexer.json" ;;
      *) echo "unexpected call" >&2; exit 1 ;;
    esac
    """)


@pytest.fixture
def wrapper(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    kubectl = bindir / "kubectl"
    kubectl.write_text(FAKE_KUBECTL)
    kubectl.chmod(0o755)
    log = tmp_path / "kubectl.log"
    log.write_text("")
    env = {**os.environ, "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
           "FAKE_KUBECTL_DIR": str(DIR), "FAKE_KUBECTL_LOG": str(log)}

    def call(*argv, fail=None):
        e = {**env, "FAKE_KUBECTL_FAIL": fail} if fail else env
        return subprocess.run(["bash", str(WRAPPER), *argv], capture_output=True, text=True, env=e), log
    return call


def test_wrapper_go(wrapper):
    result, log = wrapper("12", "1", "2", "10")
    assert (result.returncode, result.stdout) == (0, "go\n"), result.stderr
    calls = log.read_text()
    assert calls.count("\n") == 8
    assert "-X" not in calls and "POST" not in calls and "PUT" not in calls


def test_wrapper_wait(wrapper):
    result, _ = wrapper("250", "50", "20", "10")
    assert (result.returncode, result.stdout) == (1, "wait: nyaa-limit\n")


@pytest.mark.parametrize("call", ["df -kP", "torrents/info", "sonarr/api/v3/queue", "prowlarr/api/v1/indexerstats"])
def test_wrapper_api_fails(wrapper, call):
    result, _ = wrapper("12", "1", "2", "10", fail=call)
    assert result.returncode == 2
    assert result.stdout == ""
    assert "cannot read" in result.stderr


def test_wrapper_argument_out_of_range(wrapper):
    result, log = wrapper("12", "1", "2", "301")
    assert result.returncode == 2
    assert log.read_text() == ""
