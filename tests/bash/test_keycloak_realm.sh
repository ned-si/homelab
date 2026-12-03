#!/bin/bash
# platform/keycloak/realm/apply.sh static checks (CHECK_ONLY=1): the repo's
# files pass, and wildcard or non-https redirect URIs, origins with a path,
# malformed access.conf lines, malformed OTP settings and clients both removed
# and configured fail before any kcadm call.
set -euo pipefail
# shellcheck source=tests/bash/lib.sh
. "$(dirname "$0")/lib.sh"

REALM_DIR="$REPO_ROOT/platform/keycloak/realm"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
printf '#!/bin/sh\necho "$*" >> "%s/kcadm.log"\nexit 1\n' "$tmp" > "$tmp/kcadm"
chmod +x "$tmp/kcadm"
# A file named like a glob match must not hide a `*` value.
touch "$tmp/https:"

# run <platform.conf> <clients.conf> [access.conf] [groups.conf] -> "rc=<n>" plus the output
run() {
  local o r=0
  o=$(cd "$tmp" && CHECK_ONLY=1 KCADM="$tmp/kcadm" CONF="$REALM_DIR/sessions.conf" PLATFORM_CONF="$1" CLIENTS_CONF="$2" \
    ACCESS_CONF="${3:-$REALM_DIR/access.conf}" GROUPS_CONF="${4:-$REALM_DIR/groups.conf}" bash "$REALM_DIR/apply.sh" 2>&1) || r=$?
  printf 'rc=%s %s' "$r" "$o"
}
clients() { printf '%s\n' "$@" > "$tmp/clients.conf"; echo "$tmp/clients.conf"; }

o=$(run "$REALM_DIR/platform.conf" "$REALM_DIR/clients.conf")
expect_contains "repo files pass" "rc=0 ok   static checks" "$o"

# Requirement 6: brute-force detection without a permanent lockout, and the
# direct-grant allow-list holds client IDs only.
expect_contains "sessions.conf: brute force on" "bruteForceProtected=true" "$(cat "$REALM_DIR/sessions.conf")"
expect_contains "sessions.conf: no permanent lockout" "permanentLockout=false" "$(cat "$REALM_DIR/sessions.conf")"
sed 's/^permanentLockout=false$/permanentLockout=true/' "$REALM_DIR/sessions.conf" > "$tmp/sessions-lockout.conf"
o=$(cd "$tmp" && CHECK_ONLY=1 KCADM="$tmp/kcadm" CONF="$tmp/sessions-lockout.conf" PLATFORM_CONF="$REALM_DIR/platform.conf" \
  CLIENTS_CONF="$REALM_DIR/clients.conf" ACCESS_CONF="$REALM_DIR/access.conf" GROUPS_CONF="$REALM_DIR/groups.conf" \
  bash "$REALM_DIR/apply.sh" 2>&1) || true
expect_contains "a permanent lockout fails" "FAIL sessions.conf: permanentLockout=false is required" "$o"
sed 's/^direct_grant_clients=.*/direct_grant_clients=ok bad;client/' "$REALM_DIR/platform.conf" > "$tmp/platform-dg.conf"
o=$(run "$tmp/platform-dg.conf" "$REALM_DIR/clients.conf")
expect_contains "a malformed direct_grant_clients entry fails" "FAIL platform.conf: direct_grant_clients entry is not a client ID: bad;client" "$o"
expect_eq "no kcadm call in CHECK_ONLY" "" "$(cat "$tmp/kcadm.log" 2>/dev/null || true)"
expect_contains "paperless has no wildcard" "paperless.redirectUris=https://archive.lilalala.com/accounts/oidc/keycloak/login/callback/" \
  "$(grep '^paperless.redirectUris=' "$REALM_DIR/clients.conf")"

good=https://app.example.org/cb
for v in '*' 'https://app.example.org/*' 'http://app.example.org/cb' 'https://app.example.org' '+'; do
  o=$(run "$REALM_DIR/platform.conf" "$(clients "app.redirectUris=$good $v")")
  expect_contains "redirect URI '$v' fails" "rc=1" "$o"
  expect_contains "redirect URI '$v' is named" "value not allowed: $v" "$o"
done
for v in 'https://app.example.org/' '*' '+' 'http://app.example.org'; do
  o=$(run "$REALM_DIR/platform.conf" "$(clients "app.webOrigins=$v")")
  expect_contains "web origin '$v' fails" "rc=1" "$o"
done
o=$(run "$REALM_DIR/platform.conf" "$(clients "app.redirectUris=$good app.example:///cb" "app.webOrigins=https://app.example.org")")
expect_contains "https callback, app scheme and bare origin pass" "rc=0" "$o"
o=$(run "$REALM_DIR/platform.conf" "$(clients "app.rootUrl=https://app.example.org")")
expect_contains "unmanaged field fails" "rc=1" "$o"

# Overlap: removed_clients against platform_clients and clients.conf.
sed 's/^removed_clients=.*/removed_clients=myclient argocd/' "$REALM_DIR/platform.conf" > "$tmp/p1.conf"
o=$(run "$tmp/p1.conf" "$(clients "x.webOrigins=https://x.example.org")")
expect_contains "removed platform client fails" "client argocd is in removed_clients" "$o"
sed 's/^removed_clients=.*/removed_clients=myclient app/' "$REALM_DIR/platform.conf" > "$tmp/p2.conf"
o=$(run "$tmp/p2.conf" "$(clients "app.redirectUris=$good")")
expect_contains "removed managed client fails" "client app is in removed_clients" "$o"

# proxy_clients: <clientId>:<group>, and not also removed.
sed 's/^proxy_clients=.*/proxy_clients=theater-sso/' "$REALM_DIR/platform.conf" > "$tmp/p3.conf"
o=$(run "$tmp/p3.conf" "$REALM_DIR/clients.conf")
expect_contains "proxy client without group fails" "proxy_clients entry is not <clientId>:<group>: theater-sso" "$o"
sed 's/^removed_clients=.*/removed_clients=myclient theater-sso/' "$REALM_DIR/platform.conf" > "$tmp/p4.conf"
o=$(run "$tmp/p4.conf" "$REALM_DIR/clients.conf")
expect_contains "removed proxy client fails" "client theater-sso is in removed_clients" "$o"

# OTP: mfa_role and automation_client one name each, mfa_groups not empty,
# otp_policy entries otpPolicy<Field>=<value>; the repo enforces OTP for admins.
expect_contains "mfa_groups has admins" "admins" "$(sed -n 's/^mfa_groups=//p' "$REALM_DIR/platform.conf")"
expect_contains "otp policy is TOTP, 6 digits, 30 s, SHA1" \
  "otpPolicyType=totp otpPolicyDigits=6 otpPolicyPeriod=30 otpPolicyAlgorithm=HmacSHA1" \
  "$(sed -n 's/^otp_policy=//p' "$REALM_DIR/platform.conf")"
for e in 's/^mfa_role=.*/mfa_role=mfa required/' 's/^automation_client=.*/automation_client=/' \
  's/^mfa_groups=.*/mfa_groups=/' 's/^mfa_groups=.*/mfa_groups=adm*ns/' \
  's/^otp_policy=.*/otp_policy=otpPolicyDigits=6 digits=8/'; do
  sed "$e" "$REALM_DIR/platform.conf" > "$tmp/p5.conf"
  o=$(run "$tmp/p5.conf" "$REALM_DIR/clients.conf")
  expect_contains "platform.conf '$e' fails" "rc=1 FAIL platform.conf" "$o"
done

# The pentest test user: one name each, its group never admins or an OTP group.
expect_eq "pentest_group is household" "household" "$(sed -n 's/^pentest_group=//p' "$REALM_DIR/platform.conf")"
for e in 's/^pentest_user=.*/pentest_user=/' 's/^pentest_client=.*/pentest_client=a b/' \
  's/^pentest_group=.*/pentest_group=admins/' 's/^pentest_group=.*/pentest_group=TheaterAdmins/'; do
  sed "$e" "$REALM_DIR/platform.conf" > "$tmp/p7.conf"
  o=$(run "$tmp/p7.conf" "$REALM_DIR/clients.conf")
  expect_contains "platform.conf '$e' fails" "rc=1 FAIL platform.conf: pentest_" "$o"
done

# master_fields: sessions.conf fields, brute-force detection among them;
# events_expiration: seconds; locales: two-letter codes, the default among them.
for e in 's/^master_fields=.*/master_fields=bruteForceProtected/' \
  's/^master_fields=.*/master_fields=bruteForceProtected permanentLockout noSuchField/' \
  's/^events_expiration=.*/events_expiration=7d/' \
  's/^locales=.*/locales=fr,de/' 's/^default_locale=.*/default_locale=xx/'; do
  sed "$e" "$REALM_DIR/platform.conf" > "$tmp/p6.conf"
  o=$(run "$tmp/p6.conf" "$REALM_DIR/clients.conf")
  expect_contains "platform.conf '$e' fails" "rc=1 FAIL platform.conf" "$o"
done

# smtp: known fields, authenticated and encrypted.
for e in 's/ starttls=true/ starttls=false/' 's/ auth=true//' 's/host=[^ ]* //' \
  's/ from=[^ ]*/ from=/' 's/^smtp=/smtp=password=x /'; do
  sed "/^smtp=/$e" "$REALM_DIR/platform.conf" > "$tmp/p8.conf"
  o=$(run "$tmp/p8.conf" "$REALM_DIR/clients.conf")
  expect_contains "platform.conf smtp '$e' fails" "rc=1 FAIL platform.conf: smtp" "$o"
done
for e in 's/^smtp_from_display_name=.*/smtp_from_display_name=/' 's/^smtp_from_display_name=.*/smtp_from_display_name=a"b/'; do
  sed "$e" "$REALM_DIR/platform.conf" > "$tmp/p9.conf"
  o=$(run "$tmp/p9.conf" "$REALM_DIR/clients.conf")
  expect_contains "platform.conf '$e' fails" "rc=1 FAIL platform.conf: smtp_from_display_name" "$o"
done

# access.conf: <clientId>=<groups>, each client once, not also removed.
access() { printf '%s\n' "$@" > "$tmp/access.conf"; echo "$tmp/access.conf"; }
for l in 'immich=' 'immich' 'immich=family,media' 'imm ich=family' 'immich=fam*'; do
  o=$(run "$REALM_DIR/platform.conf" "$REALM_DIR/clients.conf" "$(access "$l")")
  expect_contains "access line '$l' fails" "not <clientId>=<groups>" "$o"
done
o=$(run "$REALM_DIR/platform.conf" "$REALM_DIR/clients.conf" "$(access 'immich=family' 'immich=media')")
expect_contains "client listed twice fails" "client listed twice: immich" "$o"
o=$(run "$REALM_DIR/platform.conf" "$REALM_DIR/clients.conf" "$(access 'myclient=admins')")
expect_contains "removed access client fails" "client myclient is in removed_clients" "$o"
groups() { printf '%s\n' "$@" > "$tmp/groups.conf"; echo "$tmp/groups.conf"; }
o=$(run "$REALM_DIR/platform.conf" "$REALM_DIR/clients.conf" "$(access '# c' 'app=family  media' '' 'x=admins')" "$(groups 'media/x')")
expect_contains "comments, blanks and several groups pass" "rc=0" "$o"

# groups.conf: subgroups of audience groups, parents first, unique leaf names
# that are never a top-level group; a missing or empty file fails.
for g in "$tmp/no-such-file" "$(groups '# only a comment' '')"; do
  o=$(run "$REALM_DIR/platform.conf" "$REALM_DIR/clients.conf" "" "$g")
  expect_contains "groups.conf '$g' fails" "rc=1 FAIL groups.conf: missing or empty" "$o"
done
while IFS='|' read -r l want; do
  # shellcheck disable=SC2086 # one groups.conf line per word
  o=$(run "$REALM_DIR/platform.conf" "$REALM_DIR/clients.conf" "" "$(groups $l)")
  expect_contains "groups.conf '$l' fails" "rc=1" "$o"
  expect_contains "groups.conf '$l' is named" "$want" "$o"
done <<'EOF'
friends|not <group>/<subgroup>: friends
friends/a*b|not <group>/<subgroup>: friends/a*b
/friends/x|not <group>/<subgroup>: /friends/x
cousins/x|cousins is not a group of access.conf
admins/x|admins is in mfa_groups
relatives/switzerland/cousins relatives/switzerland|parent relatives/switzerland is not on an earlier line
friends/misc relatives/misc|leaf name misc is used twice
friends/household|leaf name household is a top-level group
relatives/TheaterAdmins|leaf name TheaterAdmins is a top-level group
EOF
sed 's/^immich=.*/immich=admins household relatives friends amicale/' "$REALM_DIR/access.conf" > "$tmp/access-leaf.conf"
o=$(run "$REALM_DIR/platform.conf" "$REALM_DIR/clients.conf" "$tmp/access-leaf.conf")
expect_contains "a leaf name in access.conf fails" "rc=1 FAIL groups.conf: friends/amicale: leaf name amicale is a top-level group" "$o"
expect_contains "the realm ConfigMap lists groups.conf" "- realm/groups.conf" \
  "$(cat "$REPO_ROOT/platform/keycloak/kustomization.yaml")"
# Every app client with a redirect URI is gated.
while IFS= read -r c; do
  expect_contains "client $c is in access.conf" "$c=" "$(grep "^$c=" "$REALM_DIR/access.conf" || true)"
done < <(sed -n 's/^\([A-Za-z0-9_-]*\)\.redirectUris=.*/\1/p' "$REALM_DIR/clients.conf")
expect_eq "still no kcadm call" "" "$(cat "$tmp/kcadm.log" 2>/dev/null || true)"

# #1061: ArgoCDAdmins, TheaterAdmins and HomeAssistantAdmins granted admin
# roles without OTP; every admin group in access.conf or proxy_clients needs it.
mfa=" $(sed -n 's/^mfa_groups=//p' "$REALM_DIR/platform.conf") "
for g in $( { sed -n 's/^[^#=]*=//p' "$REALM_DIR/access.conf"; sed -n 's/^proxy_clients=//p' "$REALM_DIR/platform.conf" | tr ' ' '\n' | sed 's/.*://'; } |
  tr ' ' '\n' | grep -E '^(admins|.*Admins)$' | sort -u); do
  expect_contains "admin group $g needs OTP (mfa_groups)" " $g " "$mfa"
done

# #1231: the Keycloak image has no awk, so the Job failed on an awk call.
# apply.sh calls none of the tools its header says the image lacks.
expect_eq "apply.sh calls no awk, jq or curl" "" \
  "$(grep -nE '(^|[|;&(`[:space:]])(awk|jq|curl)([[:space:]]|$)' "$REALM_DIR/apply.sh" | grep -vE '^[0-9]+:[[:space:]]*#' || true)"
# #1365: the console's cookie check loads the master realm's frontend URL; on
# the public host it timed out. It is the admin hostname of the deployment.
expect_eq "master_frontend_url is KC_HOSTNAME_ADMIN" \
  "$(grep -A1 'name: KC_HOSTNAME_ADMIN' "$REPO_ROOT/platform/keycloak/deployment.yaml" | sed -n 's/^ *value: *//p')" \
  "$(sed -n 's/^master_frontend_url=//p' "$REALM_DIR/platform.conf")"

finish
