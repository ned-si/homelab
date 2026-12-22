# shellcheck shell=bash
# auto_rollback.sh -- shared by auto-rollback-decide.sh, -act.sh and
# -keep.sh; sourced, not run.
#
# A revert of a Renovate update also blocks the version it took back
# (#2708): otherwise Renovate opens the same update again as soon as the
# revert merges, and it automerges on green CI. The block is a packageRule in
# .github/renovate.json5, added in the revert commit itself, above the line
# AR_MARKER:
#
#   matchDepNames: ['<depName>'], matchNewValue: '/^<version>$/', enabled: false
#
# It drops that one update; the next release is not blocked. A Renovate
# update is a commit authored by renovate[bot]; its versions are the values
# under a `renovate:` annotation (datasource=<ds> depName=<name>) it changed,
# in the shapes the regex managers of renovate.json5 read: `<key>: <value>`
# (tag, version, targetRevision, ... or an UPPER_CASE variable) and
# `image: <repo>:<value>`, a digest after `@` dropped. A digest-only update and
# the other shapes (release URLs, go.mod, Dockerfiles) block nothing.
#
# ar_push_tree builds a local tree on GitHub, which knows none of the trees
# git merge-tree or ar_block_tree write. Callers define `die` and `bot` (gh
# with the bot token) and set REPO.
#
# AR_TREE and AR_BLOCKED are results for the callers.
# shellcheck disable=SC2034

AR_CONFIG=.github/renovate.json5
AR_MARKER='// auto-rollback: blocks go above this line'
AR_RENOVATE='29139614+renovate[bot]@users.noreply.github.com'

# ar_updates <sha>: "<depName> <version>" per version a Renovate commit
# moved to, sorted; nothing for any other commit.
ar_updates() {
  [ "$(git log -1 --format=%ae "$1")" = "$AR_RENOVATE" ] || return 0
  git show --format= --unified=1 --no-renames --no-color "$1" | awk '
    function dep(l,  s) {
      if (!match(l, /#[ \t]*renovate:[ \t]*datasource=[a-z-]+[ \t]+depName=[^ \t]+/)) return ""
      s = substr(l, RSTART, RLENGTH)
      sub(/.*depName=/, "", s)
      return s
    }
    function val(l,  s) {
      s = substr(l, 2)
      sub(/^[ \t]*(-[ \t]+)?/, "", s)
      if (s ~ /^(image|imageName|reference|value):/) {
        sub(/^[A-Za-z]+:[ \t]*["\047]?/, "", s)
        if (!sub(/^[^ \t:"\047]+:/, "", s)) return ""
      } else if (s ~ /^(targetRevision|version|tag|chart|talosVersion|kubernetesVersion|[A-Z][A-Z0-9_]*)[ \t]*[:=]/) {
        sub(/^[A-Za-z0-9_]+[ \t]*[:=]+[ \t]*["\047]?/, "", s)
      } else return ""
      if (!match(s, /^[^"\047 \t@]+/)) return ""
      return substr(s, 1, RLENGTH)
    }
    /^diff --git / || /^@@/ { od = ""; nd = ""; next }
    /^--- (a\/|\/dev\/null)/ || /^\+\+\+ (b\/|\/dev\/null)/ { next }
    /^ / { od = nd = dep($0); next }
    /^-/ { if (od != "" && (v = val($0)) != "") old[od " " v] = 1; od = dep($0); next }
    /^\+/ { if (nd != "" && (v = val($0)) != "") new[nd " " v] = 1; nd = dep($0); next }
    END { for (k in new) if (!(k in old)) print k }' |
    grep -E '^[A-Za-z0-9._/@-]+ [A-Za-z0-9._+-]+$' | sort -u || true
}

# ar_block_rules <sha> <updates>: the config on stdin with a rule per update
# ("<depName> <version>" lines) above AR_MARKER. Fails without the marker.
ar_block_rules() {
  local sha=$1 updates=$2 dep v rules=""
  while read -r dep v; do
    [ -n "$v" ] || continue
    rules+="    {
      // Reverted automatically in ${sha:0:12}.
      description: 'auto-rollback: skip $dep $v',
      matchDepNames: ['$dep'],
      matchNewValue: '/^$(sed -E 's/[.+]/\\\\&/g' <<<"$v")\$/',
      enabled: false,
    },
"
  done <<<"$updates"
  # ENVIRON, not -v: awk would read the backslashes as escapes.
  AR_MARKER=$AR_MARKER AR_RULES=$rules awk '
    index($0, ENVIRON["AR_MARKER"]) && !done { printf "%s", ENVIRON["AR_RULES"]; done = 1 }
    { print }
    END { exit !done }'
}

# ar_block_tree <sha> <tree>: AR_TREE is <tree> with a Renovate block for
# each version the commit moved to that is not blocked yet, AR_BLOCKED those
# "<depName> <version>" lines. Nothing to block, or no marker: AR_TREE is
# <tree>, AR_BLOCKED empty; a block never stops the revert.
ar_block_tree() {
  local sha=$1 tree=$2 updates="" dep v mode blob dir
  AR_TREE=$tree AR_BLOCKED=""
  mode=$(git ls-tree "$tree" -- "$AR_CONFIG" | cut -d' ' -f1)
  [ -n "$mode" ] || return 0
  dir=$(mktemp -d)
  git show "$tree:$AR_CONFIG" > "$dir/old"
  while read -r dep v; do
    [ -n "$v" ] || continue
    grep -qF -- "description: 'auto-rollback: skip $dep $v'" "$dir/old" || updates+="$dep $v"$'\n'
  done <<<"$(ar_updates "$sha")"
  if [ -z "$updates" ]; then
    rm -rf "$dir"
    return 0
  fi
  if ar_block_rules "$sha" "$updates" < "$dir/old" > "$dir/new"; then
    blob=$(git hash-object -w "$dir/new")
    GIT_INDEX_FILE="$dir/index" git read-tree "$tree"
    GIT_INDEX_FILE="$dir/index" git update-index --cacheinfo "$mode,$blob,$AR_CONFIG"
    AR_TREE=$(GIT_INDEX_FILE="$dir/index" git write-tree)
    AR_BLOCKED=${updates%$'\n'}
  else
    echo "::warning::auto-rollback: no '$AR_MARKER' in $AR_CONFIG; ${sha:0:12} is not blocked in Renovate" >&2
  fi
  rm -rf "$dir"
}

# ar_push_tree <base_tree> <tree>: the changed blobs and <tree> on GitHub,
# through the Git Data API with the bot token; dies unless GitHub's hashes
# are the local ones.
ar_push_tree() {
  local base=$1 tree=$2 dir meta path omode nmode nsha status type got e entries='[]'
  [ "$base" = "$tree" ] && return 0
  dir=$(mktemp -d)
  git diff-tree -r -z --no-renames "$base" "$tree" > "$dir/diff"
  while IFS= read -r -d '' meta && IFS= read -r -d '' path; do
    # ":<old mode> <new mode> <old sha> <new sha> <status>"
    # shellcheck disable=SC2086
    set -- $meta
    omode=${1#:} nmode=$2 nsha=$4 status=$5
    if [ "$status" = D ]; then
      type=blob
      [ "$omode" = 160000 ] && type=commit
      e=$(jq -n --arg p "$path" --arg m "$omode" --arg t "$type" '{path: $p, mode: $m, type: $t, sha: null}')
    elif [ "$nmode" = 160000 ]; then
      e=$(jq -n --arg p "$path" --arg s "$nsha" '{path: $p, mode: "160000", type: "commit", sha: $s}')
    else
      git cat-file blob "$nsha" | base64 | tr -d '\n' > "$dir/blob"
      got=$(jq -n --rawfile c "$dir/blob" '{content: $c, encoding: "base64"}' |
        bot api "repos/$REPO/git/blobs" --input - --jq '.sha')
      [ "$got" = "$nsha" ] || { rm -rf "$dir"; die "GitHub stored $path as $got, expected $nsha"; }
      e=$(jq -n --arg p "$path" --arg m "$nmode" --arg s "$nsha" '{path: $p, mode: $m, type: "blob", sha: $s}')
    fi
    entries=$(jq -c --argjson e "$e" '. + [$e]' <<<"$entries")
  done < "$dir/diff"
  rm -rf "$dir"
  got=$(jq -n --arg b "$base" --argjson t "$entries" '{base_tree: $b, tree: $t}' |
    bot api "repos/$REPO/git/trees" --input - --jq '.sha')
  [ "$got" = "$tree" ] || die "GitHub built tree $got, expected $tree"
}
