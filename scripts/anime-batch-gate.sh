#!/bin/bash
# anime-batch-gate.sh: may the next anime season search start? Reads the share's
# disk use, qBittorrent, Sonarr and Prowlarr, then scripts/anime_batch_gate.py
# applies the rules (docs/theater.md, "Anime batches"). Read-only: GET requests
# only; the API keys are read inside the pods and never printed.
#
# Usage: scripts/anime-batch-gate.sh <episodes> <seasons> <titles> <estimate-GB>
#   titles: 1 + the number of alternateTitles of the series in Sonarr.
# Exit:  0 go, 1 wait (the rules that hold it are printed), 2 an argument out
#        of range or an API that cannot be read.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
gate() { python3 "$here/anime_batch_gate.py" "$@"; }
gate check "$@"

NS=${NS:-theater}
kc() { kubectl --request-timeout=60s -n "$NS" "$@"; }
arr() { # app port api-version path -> JSON on stdout
  kc exec "deploy/$1" -c "$1" -- sh -c \
    "k=\$(sed -n 's:.*<ApiKey>\(.*\)</ApiKey>.*:\1:p' /config/config.xml); curl -fsS -m 50 -H \"X-Api-Key: \$k\" \"http://localhost:$2/arr/$1/api/$3/$4\""
}
fail() { echo "cannot read $1" >&2; exit 2; }

tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
kc exec deploy/sonarr -c sonarr -- df -kP /data >"$tmp/df.txt" || fail "the share's disk use"
kc exec deploy/qbittorrent -- curl -fsS -m 50 http://localhost:8080/api/v2/torrents/info \
  >"$tmp/torrents.json" || fail "qBittorrent torrents"
arr sonarr 8989 v3 "queue?includeSeries=true&pageSize=5000" >"$tmp/sonarr-queue.json" || fail "the Sonarr queue"
arr sonarr 8989 v3 indexer >"$tmp/sonarr-indexer.json" || fail "Sonarr indexers"
arr sonarr 8989 v3 health >"$tmp/sonarr-health.json" || fail "Sonarr health"
arr prowlarr 9696 v1 indexer >"$tmp/prowlarr-indexer.json" || fail "Prowlarr indexers"
arr prowlarr 9696 v1 indexerstatus >"$tmp/prowlarr-indexerstatus.json" || fail "Prowlarr indexer status"
arr prowlarr 9696 v1 "indexerstats?startDate=$(gate since)" >"$tmp/prowlarr-indexerstats.json" \
  || fail "Prowlarr indexer statistics"
gate verdict "$tmp" "$@"
