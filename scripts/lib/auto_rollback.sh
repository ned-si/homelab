# shellcheck shell=bash
# auto_rollback.sh -- shared by auto-rollback-decide.sh, -act.sh, -keep.sh
# and -lift.sh; sourced, not run.
#
# A revert of a Renovate update gates the version it took back (#2708,
# #2788): otherwise Renovate opens the same update again as soon as the
# revert merges, and it automerges on green CI. The gate is a packageRule in
# .github/renovate.json5, added in the revert commit itself, above the line
# AR_MARKER, with the review issue act opens:
#
#   // Reverted automatically: <sha>.
#   description: 'auto-rollback gate: <depName> <version>, review #<issue>'
#   matchDepNames: ['<depName>'], matchNewValue: '/^<version>$/'
#   automerge: false, addLabels: ['no-automerge'], prBodyNotes: [...]
#
# Renovate still opens that one update, without automerge; the next release
# is not gated. auto-rollback-lift.sh removes the rule once the issue is
# closed or a later Renovate update of the package merged. A Renovate
# update is a commit authored by renovate[bot]; its versions are the values
# under a `renovate:` annotation (datasource=<ds> depName=<name>) it changed,
# in the shapes the regex managers of renovate.json5 read: `<key>: <value>`
# (tag, version, targetRevision, ... or an UPPER_CASE variable) and
# `image: <repo>:<value>`, a digest after `@` dropped. A digest-only update and
# the other shapes (release URLs, go.mod, Dockerfiles) gate nothing.
#
# ar_push_tree builds a local tree on GitHub, which knows none of the trees
# git merge-tree or ar_gate_tree write. Callers define `die` and `bot` (gh
# with the bot token) and set REPO.
#
# AR_TREE and AR_GATED are results for the callers.
# shellcheck disable=SC2034

AR_CONFIG=.github/renovate.json5
AR_MARKER='// auto-rollback: review gates go above this line'
AR_GATE='auto-rollback gate: '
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

# ar_gates: "<issue> <sha> <depName> <version>" per gate in the config on
# stdin.
ar_gates() {
  AR_GATE=$AR_GATE awk '
    /^    \{$/ { sha = ""; next }
    /^      \/\/ Reverted automatically: [0-9a-f]+\.$/ { sha = $NF; sub(/\.$/, "", sha); next }
    index($0, "      description: \047" ENVIRON["AR_GATE"]) == 1 {
      s = substr($0, length("      description: \047" ENVIRON["AR_GATE"]) + 1)
      if (match(s, /^[^ ]+ [^ ,]+, review #[0-9]+\047,$/)) {
        split(s, f, /[ ,#\047]+/)
        print f[4], (sha == "" ? "-" : sha), f[1], f[2]
      }
    }'
}

# ar_drop_gates <prefix>...: the config on stdin without the gate blocks
# whose description starts with one of the prefixes (after
# "description: '").
ar_drop_gates() {
  local IFS=$'\n'
  AR_DROP="$*" awk '
    BEGIN { n = split(ENVIRON["AR_DROP"], drop, "\n") }
    !inb && /^    \{$/ { inb = 1; buf = $0 "\n"; skip = 0; next }
    inb {
      buf = buf $0 "\n"
      if ($0 ~ /^      description: \047/) {
        s = substr($0, length("      description: \047") + 1)
        for (i = 1; i <= n; i++) if (drop[i] != "" && index(s, drop[i]) == 1) skip = 1
      }
      if ($0 ~ /^    \},$/) { if (!skip) printf "%s", buf; inb = 0 }
      next
    }
    { print }
    END { if (inb) printf "%s", buf }'
}

# ar_gate_rules <sha> <issue> <updates>: the config on stdin with a gate per
# update ("<depName> <version>" lines) above AR_MARKER, in place of any
# gate of the same version. Fails without the marker.
ar_gate_rules() {
  local sha=$1 issue=$2 updates=$3 dep v rules="" drops=()
  while read -r dep v; do
    [ -n "$v" ] || continue
    drops+=("$AR_GATE$dep $v, ")
    rules+="    {
      // Reverted automatically: $sha.
      description: '$AR_GATE$dep $v, review #$issue',
      matchDepNames: ['$dep'],
      matchNewValue: '/^$(sed -E 's/[.+]/\\\\&/g' <<<"$v")\$/',
      automerge: false,
      addLabels: ['no-automerge'],
      prBodyNotes: ['Held for review after an automatic revert: #$issue (docs/runbooks/auto-rollback-review.md).'],
    },
"
  done <<<"$updates"
  # ENVIRON, not -v: awk would read the backslashes as escapes.
  ar_drop_gates "${drops[@]}" | AR_MARKER=$AR_MARKER AR_RULES=$rules awk '
    index($0, ENVIRON["AR_MARKER"]) && !done { printf "%s", ENVIRON["AR_RULES"]; done = 1 }
    { print }
    END { exit !done }'
}

# ar_set_config <tree> <file>: AR_TREE is <tree> with <file> as AR_CONFIG.
ar_set_config() {
  local tree=$1 file=$2 mode blob dir
  mode=$(git ls-tree "$tree" -- "$AR_CONFIG" | cut -d' ' -f1)
  blob=$(git hash-object -w "$file")
  dir=$(mktemp -d)
  GIT_INDEX_FILE="$dir/index" git read-tree "$tree"
  GIT_INDEX_FILE="$dir/index" git update-index --cacheinfo "${mode:-100644},$blob,$AR_CONFIG"
  AR_TREE=$(GIT_INDEX_FILE="$dir/index" git write-tree)
  rm -rf "$dir"
}

# ar_gate_tree <sha> <tree> <issue>: AR_TREE is <tree> with a review gate
# for each version the commit moved to, AR_GATED those "<depName> <version>"
# lines. Nothing to gate, or no marker: AR_TREE is <tree>, AR_GATED empty; a
# gate never stops the revert.
ar_gate_tree() {
  local sha=$1 tree=$2 issue=$3 updates dir
  AR_TREE=$tree AR_GATED=""
  updates=$(ar_updates "$sha")
  [ -n "$updates" ] || return 0
  [ -n "$(git ls-tree "$tree" -- "$AR_CONFIG")" ] || return 0
  dir=$(mktemp -d)
  git show "$tree:$AR_CONFIG" > "$dir/old"
  if ar_gate_rules "$sha" "$issue" "$updates" < "$dir/old" > "$dir/new"; then
    ar_set_config "$tree" "$dir/new"
    AR_GATED=$updates
  else
    echo "::warning::auto-rollback: no '$AR_MARKER' in $AR_CONFIG; ${sha:0:12} is not gated in Renovate" >&2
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
