#!/bin/bash
# Apply sessions.conf, platform.conf, clients.conf, access.conf and
# groups.conf to the `homelab` realm (and to the `master` realm: the OTP
# rules, brute-force detection, events and no password grants of
# platform.conf), then read them back and fail unless every managed value is
# the expected one. CHECK_ONLY=1 runs the static checks of the files and exits.
#
# Runs in the Keycloak image (kcadm.sh, bash, grep, sed; no awk, jq or curl).
# `kcadm.sh update -s` fetches an object, changes only the given fields and
# writes it back, so nothing outside the files is touched.
set -euo pipefail
# Values such as a `*` redirect URI must never expand to file names.
set -f

KCADM=${KCADM:-/opt/keycloak/bin/kcadm.sh}
CFG=/tmp/kcadm.config
SERVER=${KEYCLOAK_URL:-http://keycloak.keycloak.svc.cluster.local:8080}
REALM=${REALM:-homelab}
HOMELAB=$REALM
CONF=${CONF:-/realm/sessions.conf}
PLATFORM_CONF=${PLATFORM_CONF:-/realm/platform.conf}
CLIENTS_CONF=${CLIENTS_CONF:-/realm/clients.conf}
ACCESS_CONF=${ACCESS_CONF:-/realm/access.conf}
GROUPS_CONF=${GROUPS_CONF:-/realm/groups.conf}
FLOW=browser-loa
MASTER_FLOW=browser-otp
ROLE=access
ACR=platform

kc() { "$KCADM" "$@" --config "$CFG"; }
client_id() { # clientId -> internal id in $REALM; empty when the client does not exist
  kc get clients -r "$REALM" -q clientId="$1" --format csv --noquotes --fields id,clientId |
    grep -E ",$1\$" | cut -d, -f1 || true
}
name_id() { # resource name -> id of the entry with that name
  kc get "$1" -r "$REALM" --format csv --noquotes --fields id,name | grep -E ",$2\$" | cut -d, -f1 || true
}
sorted() { tr ' ' '\n' | grep -v '^$' | sort | tr '\n' ' ' | sed 's/ $//' || true; }
env_name() { printf '%s_CLIENT_SECRET' "$(printf '%s' "$1" | tr 'a-z-' 'A-Z_')"; }
usable() { [ -n "$1" ] && [ "${1#PENDING}" = "$1" ]; }

rc=0
check() { # name want got
  if [ "$2" = "$3" ]; then
    echo "ok   $1=$3"
  else
    echo "FAIL $1: want $2, got ${3:-<missing>}" >&2
    rc=1
  fi
}

conf() { sed -n "s/^$1=//p" "$PLATFORM_CONF" | tail -n 1; }

# --- static checks, before any write -------------------------------------------
# clients.conf lines: <clientId>.<field>=<values>
client_lines() { sed -e 's/#.*//' -e 's/[[:space:]]*$//' "$CLIENTS_CONF" | grep -v '^[[:space:]]*$' || true; }
managed_clients=$(client_lines | sed 's/\..*//' | sort -u)
bad=0
while IFS= read -r line; do
  [ -z "$line" ] && continue
  if ! [[ "$line" =~ ^[A-Za-z0-9_-]+\.(redirectUris|webOrigins)=[^[:space:]] ]]; then
    echo "FAIL clients.conf: not <clientId>.<redirectUris|webOrigins>=<values>: $line" >&2
    bad=1
    continue
  fi
  field=${line#*.}
  field=${field%%=*}
  for v in ${line#*=}; do
    case "$field:$v" in
      *'*'* | *'+'* | *'"'* | *,*) ok=0 ;;
      redirectUris:https://?*/*) ok=1 ;;
      redirectUris:http:* | redirectUris:https:*) ok=0 ;;
      redirectUris:[a-z]*.[a-z]*:///*) ok=1 ;;
      webOrigins:https://*/*) ok=0 ;;
      webOrigins:https://?*) ok=1 ;;
      *) ok=0 ;;
    esac
    if [ "$ok" = 0 ]; then
      echo "FAIL clients.conf: $field value not allowed: $v" >&2
      bad=1
    fi
  done
done < <(client_lines)
for pc in $(conf proxy_clients); do
  if ! [[ "$pc" =~ ^[A-Za-z0-9_-]+:[A-Za-z0-9_-]+$ ]]; then
    echo "FAIL platform.conf: proxy_clients entry is not <clientId>:<group>: $pc" >&2
    bad=1
  fi
done
# access.conf lines: <clientId>=<groups>
access_lines() { sed -e 's/#.*//' -e 's/[[:space:]]*$//' "$ACCESS_CONF" | grep -v '^[[:space:]]*$' || true; }
while IFS= read -r line; do
  [ -z "$line" ] && continue
  if ! [[ "$line" =~ ^[A-Za-z0-9_-]+=[A-Za-z0-9_-]+([[:space:]]+[A-Za-z0-9_-]+)*$ ]]; then
    echo "FAIL access.conf: not <clientId>=<groups>: $line" >&2
    bad=1
  fi
done < <(access_lines)
access_clients=$(access_lines | sed 's/=.*//')
if [ -n "$(printf '%s\n' "$access_clients" | sort | uniq -d)" ]; then
  echo "FAIL access.conf: client listed twice: $(printf '%s\n' "$access_clients" | sort | uniq -d | tr '\n' ' ')" >&2
  bad=1
fi
# A client that must not exist cannot also be configured.
for c in $(conf removed_clients); do
  for m in $(conf platform_clients) $managed_clients $access_clients $(conf proxy_clients | tr ' ' '\n' | sed 's/:.*//'); do
    if [ "$c" = "$m" ]; then
      echo "FAIL client $c is in removed_clients and configured elsewhere" >&2
      bad=1
    fi
  done
done
# OTP: one realm role, its groups, the automation client, the policy fields.
MFA=$(conf mfa_role)
AUTO=$(conf automation_client)
for v in "mfa_role:$MFA" "automation_client:$AUTO"; do
  if ! [[ "${v#*:}" =~ ^[A-Za-z0-9_-]+$ ]]; then
    echo "FAIL platform.conf: ${v%%:*} is not one name: ${v#*:}" >&2
    bad=1
  fi
done
if [ -z "$(conf mfa_groups)" ]; then
  echo "FAIL platform.conf: mfa_groups is empty" >&2
  bad=1
fi
for g in $(conf mfa_groups); do
  if ! [[ "$g" =~ ^[A-Za-z0-9_-]+$ ]]; then
    echo "FAIL platform.conf: mfa_groups entry is not a group name: $g" >&2
    bad=1
  fi
done
if ! [[ "$(conf master_frontend_url)" =~ ^https://[A-Za-z0-9.-]+$ ]]; then
  echo "FAIL platform.conf: master_frontend_url is not an https origin: $(conf master_frontend_url)" >&2
  bad=1
fi
# The pentest test user: one name each, its group never an OTP group.
for v in "pentest_user:$(conf pentest_user)" "pentest_group:$(conf pentest_group)" \
  "pentest_client:$(conf pentest_client)" "onboarding_client:$(conf onboarding_client)"; do
  if ! [[ "${v#*:}" =~ ^[A-Za-z0-9_-]+$ ]]; then
    echo "FAIL platform.conf: ${v%%:*} is not one name: ${v#*:}" >&2
    bad=1
  fi
done
for g in admins $(conf mfa_groups); do
  if [ "$g" = "$(conf pentest_group)" ]; then
    echo "FAIL platform.conf: pentest_group must not be $g" >&2
    bad=1
  fi
done
for c in $(conf direct_grant_clients); do
  if ! [[ "$c" =~ ^[A-Za-z0-9_-]+$ ]]; then
    echo "FAIL platform.conf: direct_grant_clients entry is not a client ID: $c" >&2
    bad=1
  fi
done
# Brute-force detection stays on and never locks an account for good.
for want in bruteForceProtected=true permanentLockout=false; do
  if ! grep -qxF "$want" "$CONF"; then
    echo "FAIL sessions.conf: $want is required" >&2
    bad=1
  fi
done
for p in $(conf otp_policy); do
  if ! [[ "$p" =~ ^otpPolicy[A-Za-z]+=[A-Za-z0-9]+$ ]]; then
    echo "FAIL platform.conf: otp_policy entry is not otpPolicy<Field>=<value>: $p" >&2
    bad=1
  fi
done
# master_fields: names of sessions.conf fields, brute-force detection among them.
session_lines() { sed -e 's/#.*//' -e 's/[[:space:]]//g' "$CONF" | grep -v '^$' || true; }
for f in $(conf master_fields); do
  if ! [[ "$f" =~ ^[A-Za-z]+$ ]] || ! session_lines | grep "^$f=" >/dev/null; then
    echo "FAIL platform.conf: master_fields entry is not a sessions.conf field: $f" >&2
    bad=1
  fi
done
for f in bruteForceProtected permanentLockout; do
  case " $(conf master_fields) " in
    *" $f "*) ;;
    *)
      echo "FAIL platform.conf: master_fields must list $f" >&2
      bad=1
      ;;
  esac
done
# password_policy: <id>(<arg>) terms joined by " and ", length() among them.
if ! [[ "$(conf password_policy)" =~ ^[A-Za-z]+\([A-Za-z0-9]+\)(\ and\ [A-Za-z]+\([A-Za-z0-9]+\))*$ ]] ||
  ! [[ "$(conf password_policy)" =~ (^|\ )length\([0-9]+\) ]]; then
  echo "FAIL platform.conf: password_policy is not <id>(<arg>) and ..., with length(): $(conf password_policy)" >&2
  bad=1
fi
if ! [[ "$(conf locales)" =~ ^[a-z]{2}(\ [a-z]{2})*$ ]] || ! [[ " $(conf locales) " == *" $(conf default_locale) "* ]] ||
  ! [[ "$(conf default_locale)" =~ ^[a-z]{2}$ ]]; then
  echo "FAIL platform.conf: locales is not two-letter codes with default_locale among them: $(conf locales) / $(conf default_locale)" >&2
  bad=1
fi
if ! [[ "$(conf events_expiration)" =~ ^[1-9][0-9]*$ ]]; then
  echo "FAIL platform.conf: events_expiration is not a number of seconds: $(conf events_expiration)" >&2
  bad=1
fi
# smtp: known smtpServer fields, authenticated and encrypted.
for kv in $(conf smtp); do
  if ! [[ "$kv" =~ ^(host|port|from|fromDisplayName|starttls|ssl|auth|replyTo|envelopeFrom)=[^[:space:]]+$ ]]; then
    echo "FAIL platform.conf: smtp entry is not a known <field>=<value>: $kv" >&2
    bad=1
  fi
done
for want in host= port= from= auth=true; do
  case " $(conf smtp)" in
    *" $want"*) ;;
    *)
      echo "FAIL platform.conf: smtp must set $want" >&2
      bad=1
      ;;
  esac
done
if ! [[ "$(conf smtp_from_display_name)" =~ ^[^\"\\]+$ ]]; then
  echo "FAIL platform.conf: smtp_from_display_name is empty or has a quote or backslash" >&2
  bad=1
fi
case " $(conf smtp) " in
  *" starttls=true "* | *" ssl=true "*) ;;
  *)
    echo "FAIL platform.conf: smtp must set starttls=true or ssl=true" >&2
    bad=1
    ;;
esac
# groups.conf lines: <group>/<subgroup>[/<subgroup>...], parents first. The
# line helpers end in `|| true`, so a file left out of the ConfigMap would
# read as "no subgroups" without this check.
group_lines() { sed -e 's/#.*//' -e 's/[[:space:]]//g' "$GROUPS_CONF" | grep -v '^$' || true; }
if ! [ -f "$GROUPS_CONF" ] || [ -z "$(group_lines)" ]; then
  echo "FAIL groups.conf: missing or empty" >&2
  exit 1
fi
# The names apply.sh resolves among the top-level groups.
top_names=" $(access_lines | sed 's/^[^=]*=//' | tr '\n' ' ') $(conf mfa_groups) $(conf proxy_clients | tr ' ' '\n' | sed 's/^[^:]*://' | tr '\n' ' ') $(conf pentest_group) "
seen_paths=" "
seen_leaves=" "
while IFS= read -r p; do
  if ! [[ "$p" =~ ^[A-Za-z0-9_-]+(/[A-Za-z0-9_-]+)+$ ]]; then
    echo "FAIL groups.conf: not <group>/<subgroup>: $p" >&2
    bad=1
    continue
  fi
  top=${p%%/*}
  parent=${p%/*}
  leaf=${p##*/}
  if [[ " $(conf mfa_groups) " == *" $top "* ]]; then
    echo "FAIL groups.conf: $p: $top is in mfa_groups" >&2
    bad=1
  elif [[ " $(access_lines | sed 's/^[^=]*=//' | tr '\n' ' ') " != *" $top "* ]]; then
    echo "FAIL groups.conf: $p: $top is not a group of access.conf" >&2
    bad=1
  fi
  if [ "$parent" != "$top" ] && [[ "$seen_paths" != *" $parent "* ]]; then
    echo "FAIL groups.conf: $p: parent $parent is not on an earlier line" >&2
    bad=1
  fi
  if [[ "$seen_leaves" == *" $leaf "* ]]; then
    echo "FAIL groups.conf: $p: leaf name $leaf is used twice" >&2
    bad=1
  fi
  if [[ "$top_names" == *" $leaf "* ]]; then
    echo "FAIL groups.conf: $p: leaf name $leaf is a top-level group (access.conf or platform.conf)" >&2
    bad=1
  fi
  seen_paths="$seen_paths$p "
  seen_leaves="$seen_leaves$leaf "
done < <(group_lines)
[ "$bad" = 0 ] || exit 1
if [ -n "${CHECK_ONLY:-}" ]; then
  echo "ok   static checks"
  exit 0
fi

# Log in as the automation client (client credentials); the admin password
# is the fallback for a new database, before the client exists. Once the
# admin has OTP, the password alone no longer logs in.
AUTO_VAR=$(env_name "$AUTO")
AUTO_SECRET=${!AUTO_VAR:-}
login() { # config file -> 0 when logged in; sets login_as
  if usable "$AUTO_SECRET" && "$KCADM" config credentials --config "$1" --server "$SERVER" \
    --realm master --client "$AUTO" --secret "$AUTO_SECRET" >/dev/null 2>&1; then
    login_as="client $AUTO"
    return 0
  fi
  if [ "$1" = "$CFG" ] && "$KCADM" config credentials --config "$1" --server "$SERVER" \
    --realm master --user "$KC_ADMIN_USER" --password "$KC_ADMIN_PASSWORD" >/dev/null 2>&1; then
    login_as="user $KC_ADMIN_USER"
    return 0
  fi
  return 1
}
# Keycloak may still be starting after a sync: retry the login for 5 minutes.
for i in $(seq 1 30); do
  if login "$CFG"; then
    break
  fi
  if [ "$i" = 30 ]; then
    echo "admin login to $SERVER failed (client $AUTO and user $KC_ADMIN_USER)" >&2
    exit 1
  fi
  sleep 10
done
echo "ok   login as $login_as"

# --- groups.conf: no leaf name is a live top-level group, before any write -----
# The groups claim carries bare names (full.path=false): a leaf named like a
# top-level group would pass that group's gates.
live_top=" $(kc get groups -r "$REALM" -q first=0 -q max=1000 --format csv --noquotes --fields name | tr '\n' ' ') "
clash=0
while IFS= read -r p; do
  if [[ "$live_top" == *" ${p##*/} "* ]]; then
    echo "FAIL group /$p: ${p##*/} is a top-level group" >&2
    clash=1
  fi
done < <(group_lines)
[ "$clash" = 0 ] || exit 1

# --- sessions.conf: realm fields ---------------------------------------------
realm_val() { # realm JSON, top-level field -> value
  printf '%s\n' "$1" | grep -E "^  \"$2\" : " | sed -E 's/^[^:]+: //; s/,$//; s/^"//; s/"$//' || true
}
set_fields() { # <field>=<value> lines [check label] -> written to $REALM, read back
  local args=() fields=() f live
  while IFS= read -r f; do
    [ -z "$f" ] && continue
    args+=(-s "$f")
    fields+=("$f")
  done <<< "$1"
  [ "${#fields[@]}" -gt 0 ] || return 0
  kc update "realms/$REALM" "${args[@]}"
  live=$(kc get "realms/$REALM")
  for f in "${fields[@]}"; do
    check "${2:+$2 }${f%%=*}" "${f#*=}" "$(realm_val "$live" "${f%%=*}")"
  done
}
set_fields "$(session_lines)"

# --- platform.conf: password policy of $REALM --------------------------------
# Keycloak may write `notUsername` for `notUsername(undefined)`: compare
# without spaces and without `(undefined)`.
policy_norm() { printf '%s' "$1" | sed -e 's/(undefined)//g' -e 's/[[:space:]]//g'; }
kc update "realms/$REALM" -s "passwordPolicy=$(conf password_policy)"
check "$REALM passwordPolicy" "$(policy_norm "$(conf password_policy)")" \
  "$(policy_norm "$(realm_val "$(kc get "realms/$REALM")" passwordPolicy)")"

# --- no e-mail verification in $REALM -------------------------------------------
# The admin sets every address and users are told never to click mail links:
# neither a login nor an execute-actions e-mail may ask to verify one
# (docs/runbooks/add-a-person.md).
kc update "realms/$REALM" -s verifyEmail=false
check "$REALM verifyEmail" false "$(realm_val "$(kc get "realms/$REALM")" verifyEmail)"
kc update authentication/required-actions/VERIFY_EMAIL -r "$REALM" -s enabled=false -s defaultAction=false
live=$(kc get authentication/required-actions/VERIFY_EMAIL -r "$REALM" --fields enabled,defaultAction)
for f in enabled defaultAction; do
  check "$REALM required action VERIFY_EMAIL $f" false \
    "$(printf '%s\n' "$live" | sed -n "s/^ *\"$f\" : \([a-z]*\).*\$/\1/p")"
done

# --- platform.conf: languages of $REALM ----------------------------------------
# Keycloak keeps supportedLocales as a set: compare sorted.
locales_json=""
for l in $(conf locales); do locales_json="$locales_json\"$l\","; done
kc update "realms/$REALM" -s internationalizationEnabled=true \
  -s "supportedLocales=[${locales_json%,}]" -s "defaultLocale=$(conf default_locale)"
live=$(kc get "realms/$REALM")
check "$REALM internationalizationEnabled" true "$(realm_val "$live" internationalizationEnabled)"
check "$REALM defaultLocale" "$(conf default_locale)" "$(realm_val "$live" defaultLocale)"
check "$REALM supportedLocales" "$(conf locales | sorted)" \
  "$(realm_val "$live" supportedLocales | tr -d '[]",' | sorted)"

# --- platform.conf: outgoing mail of $REALM ------------------------------------
# The password is never printed; Keycloak returns it masked, so the readback
# checks only that one is set. `--fields smtpServer` alone returns an empty object.
smtp_live() { kc get "realms/$REALM" --fields 'smtpServer(*)'; }
smtp_val() { # smtpServer JSON, key -> value
  printf '%s\n' "$1" | sed -n "s/^ *\"$2\" : \"\\(.*\\)\",\\{0,1\\}\$/\\1/p"
}
if [ -n "${SMTP_USER:-}" ] && usable "${SMTP_PASSWORD:-}"; then
  smtp_from=$(conf smtp | tr ' ' '\n' | sed -n 's/^from=//p')
  if [ "$SMTP_USER" != "$smtp_from" ]; then
    check "$REALM smtpServer.user (SMTP_USER)" "$smtp_from" differs
  else
    smtp_name=$(conf smtp_from_display_name)
    args=(-s "smtpServer.user=$SMTP_USER" -s "smtpServer.password=$SMTP_PASSWORD"
      -s "smtpServer.fromDisplayName=$smtp_name")
    for kv in $(conf smtp); do args+=(-s "smtpServer.$kv"); done
    kc update "realms/$REALM" "${args[@]}"
    live=$(smtp_live)
    for kv in $(conf smtp) "user=$SMTP_USER"; do
      check "$REALM smtpServer.${kv%%=*}" "${kv#*=}" "$(smtp_val "$live" "${kv%%=*}")"
    done
    check "$REALM smtpServer.fromDisplayName" "$smtp_name" "$(smtp_val "$live" fromDisplayName)"
    got=""
    if [ -n "$(smtp_val "$live" password)" ]; then got="set"; fi
    check "$REALM smtpServer.password" set "$got"
  fi
  unset args live
else
  echo "WARN smtp: SMTP_USER or SMTP_PASSWORD is unset or PENDING; smtpServer left as is" >&2
fi

# --- platform.conf: login and admin events, in both realms ----------------------
events_settings() {
  local exp live kv
  exp=$(conf events_expiration)
  kc update events/config -r "$REALM" -s eventsEnabled=true -s "eventsExpiration=$exp" \
    -s adminEventsEnabled=true -s adminEventsDetailsEnabled=false
  live=$(kc get events/config -r "$REALM")
  for kv in eventsEnabled=true "eventsExpiration=$exp" adminEventsEnabled=true adminEventsDetailsEnabled=false; do
    check "$REALM ${kv%%=*}" "${kv#*=}" "$(realm_val "$live" "${kv%%=*}")"
  done
  # The admin events expiration is a realm attribute.
  kc update "realms/$REALM" -s "attributes.adminEventsExpiration=$exp"
  live=$(kc get "realms/$REALM")
  check "$REALM adminEventsExpiration" "$exp" \
    "$(printf '%s\n' "$live" | sed -n 's/^ *"adminEventsExpiration" : "\{0,1\}\([0-9]*\)"\{0,1\},\{0,1\}$/\1/p')"
}

# --- platform.conf: no password grant except an allow-list ----------------------
no_direct_grants() { # allowed client IDs [check label] -> every other client of $REALM
  local allowed=" $1 " id cid grants
  while IFS=, read -r id cid grants; do
    [ -n "$id" ] || continue
    [[ "$allowed" == *" $cid "* ]] && continue
    if [ "$grants" = true ]; then
      echo "${2:+$2 }client $cid: directAccessGrantsEnabled=false"
      kc update "clients/$id" -r "$REALM" -s directAccessGrantsEnabled=false
    fi
  done < <(kc get clients -r "$REALM" --format csv --noquotes --fields id,clientId,directAccessGrantsEnabled)
  while IFS=, read -r cid grants; do
    [ -n "$cid" ] || continue
    [[ "$allowed" == *" $cid "* ]] && continue
    check "${2:+$2 }client $cid.directAccessGrantsEnabled" false "$grants"
  done < <(kc get clients -r "$REALM" --format csv --noquotes --fields clientId,directAccessGrantsEnabled)
}

# --- platform.conf: browser flow with a level-of-authentication max age --------
max_age=$(conf loa_max_age)
clients=$(conf platform_clients)
[[ "$max_age" =~ ^[0-9]+$ ]] || { echo "FAIL loa_max_age is not a number" >&2; exit 1; }

# requirement,displayName,level of every execution in a flow, in order.
execs() { # flow [fields]
  kc get "authentication/flows/$1/executions" -r "$REALM" --format csv --noquotes \
    --fields "${2:-requirement,displayName,level}"
}
row_named() { # rows displayName field -> the first row whose <field> is displayName
  local row
  while IFS= read -r row; do
    if [ "$(printf '%s' "$row" | cut -d, -f"$3")" = "$2" ]; then
      printf '%s\n' "$row"
      return
    fi
  done <<< "$1"
}
rows_after() { # rows id -> the rows after the one whose first field is id
  local r found=0
  while IFS= read -r r; do
    if [ "$found" = 1 ]; then printf '%s\n' "$r"; fi
    if [ "${r%%,*}" = "$2" ]; then found=1; fi
  done <<< "$1"
}
rows_under() { # flow_rows subflow -> the rows nested under the subflow <displayName>
  local r l lvl=""
  while IFS= read -r r; do
    l=$(printf '%s' "$r" | cut -d, -f4)
    if [ -n "$lvl" ]; then
      [ "$l" -gt "$lvl" ] || break
      printf '%s\n' "$r"
    elif [ "$(printf '%s' "$r" | cut -d, -f3)" = "$2" ]; then
      lvl=$l
    fi
  done <<< "$1"
}
set_reqs() { # flow; stdin: <displayName>|<requirement> lines, in flow order
  # One listing, then one update per execution. Send the execution's priority
  # back unchanged: Keycloak 25+ applies the priority of this request, and a
  # missing one would reorder the flow. A name can occur twice (OTP Form):
  # each line takes the next execution of that name.
  local pairs rows kv row id prio body
  pairs=$(cat)
  rows=$(execs "$1" id,displayName,priority)
  while IFS= read -r kv; do
    row=$(row_named "$rows" "${kv%|*}" 2)
    id=${row%%,*}
    rows=$(rows_after "$rows" "$id")
    prio=${row##*,}
    body="{\"id\":\"$id\",\"requirement\":\"${kv##*|}\""
    if [[ "$prio" =~ ^[0-9]+$ ]]; then body="$body,\"priority\":$prio"; fi
    kc update "authentication/flows/$1/executions" -r "$REALM" -b "$body}" < /dev/null
  done <<< "$pairs"
}
# id,requirement,displayName,level,authenticationConfig of every execution;
# shape() keeps requirement,displayName,level for the readback.
flow_rows() { execs "$1" id,requirement,displayName,level,authenticationConfig; }
shape() { printf '%s\n' "$1" | cut -d, -f2-4; }
flow_id() { # alias -> id; empty when the flow does not exist
  kc get authentication/flows -r "$REALM" --format csv --noquotes --fields id,alias |
    grep -E ",$1\$" | cut -d, -f1 || true
}
new_flow() { # alias description
  echo "creating flow $1"
  kc create authentication/flows -r "$REALM" -s alias="$1" -s providerId=basic-flow \
    -s topLevel=true -s builtIn=false -s "description=$2" >/dev/null 2>&1
}
sub() { # parent alias
  kc create "authentication/flows/$1/executions/flow" -r "$REALM" -s alias="$2" \
    -s type=basic-flow -s provider=registration-page-form >/dev/null 2>&1
}
step() { # flow provider
  kc create "authentication/flows/$1/executions/execution" -r "$REALM" -s provider="$2" >/dev/null 2>&1
}
# The browser-loa login under <parent>, subflows named <prefix>-*;
# login_reqs prints their requirements for set_reqs. After the password,
# exactly one of two OTP subflows runs its OTP Form: <prefix>-otp for users
# without the role mfa_role who configured OTP (optional OTP, as before), and
# <prefix>-mfa for every holder of the role, who is asked to set OTP up
# (required action CONFIGURE_TOTP) when they have none.
login_steps() { # parent prefix
  step "$1" auth-cookie
  step "$1" identity-provider-redirector
  sub "$1" "$2-forms"
  sub "$2-forms" "$2-level-1"
  step "$2-level-1" conditional-level-of-authentication
  step "$2-level-1" auth-username-password-form
  sub "$2-level-1" "$2-otp"
  step "$2-otp" conditional-user-configured
  step "$2-otp" conditional-user-role
  step "$2-otp" auth-otp-form
  sub "$2-level-1" "$2-mfa"
  step "$2-mfa" conditional-user-role
  step "$2-mfa" auth-otp-form
}
login_reqs() { # prefix
  printf '%s\n' "Cookie|ALTERNATIVE" "Identity Provider Redirector|ALTERNATIVE" \
    "$1-forms|ALTERNATIVE" "$1-level-1|CONDITIONAL" \
    "Condition - Level of Authentication|REQUIRED" "Username Password Form|REQUIRED" \
    "$1-otp|CONDITIONAL" "Condition - user configured|REQUIRED" \
    "Condition - user role|REQUIRED" "OTP Form|REQUIRED" \
    "$1-mfa|CONDITIONAL" "Condition - user role|REQUIRED" "OTP Form|REQUIRED"
}
# Expected rows of login_steps at <level> (0 when directly in the top flow).
login_rows() { # prefix level
  local l=$2
  printf '%s\n' "ALTERNATIVE,Cookie,$l" "ALTERNATIVE,Identity Provider Redirector,$l" \
    "ALTERNATIVE,$1-forms,$l" "CONDITIONAL,$1-level-1,$((l + 1))" \
    "REQUIRED,Condition - Level of Authentication,$((l + 2))" \
    "REQUIRED,Username Password Form,$((l + 2))" "CONDITIONAL,$1-otp,$((l + 2))" \
    "REQUIRED,Condition - user configured,$((l + 3))" \
    "REQUIRED,Condition - user role,$((l + 3))" "REQUIRED,OTP Form,$((l + 3))" \
    "CONDITIONAL,$1-mfa,$((l + 2))" "REQUIRED,Condition - user role,$((l + 3))" \
    "REQUIRED,OTP Form,$((l + 3))"
}
cfg_val() { # config JSON, key -> value
  printf '%s\n' "$1" | sed -n "s/^ *\"$2\" : \"\\(.*\\)\",\\{0,1\\}\$/\\1/p"
}
# Create the config of execution <displayName>, or update it when a value
# differs, then check every value. <rows> is flow_rows of the flow; <scope>
# is the subflow that holds the execution, or empty for the first match in
# the whole flow.
ensure_cfg() { # flow rows scope displayName alias key=value...
  local f=$1 rows=$2 s=$3 n=$4 a=$5 row eid cfg live="" kv args=() drift=0
  if [ -n "$s" ]; then rows=$(rows_under "$rows" "$s"); fi
  row=$(row_named "$rows" "$n" 3)
  shift 5
  eid=${row%%,*}
  cfg=${row##*,}
  if [ -n "$cfg" ]; then live=$(kc get "authentication/config/$cfg" -r "$REALM"); fi
  for kv in "$@"; do
    args+=(-s "config.\"${kv%%=*}\"=${kv#*=}")
    [ "$(cfg_val "$live" "${kv%%=*}")" = "${kv#*=}" ] || drift=1
  done
  if [ -z "$cfg" ]; then
    kc create "authentication/executions/$eid/config" -r "$REALM" -s alias="$a" "${args[@]}" >/dev/null 2>&1
    rows=$(flow_rows "$f")
    if [ -n "$s" ]; then rows=$(rows_under "$rows" "$s"); fi
    row=$(row_named "$rows" "$n" 3)
    cfg=${row##*,}
  elif [ "$drift" = 1 ]; then
    kc update "authentication/config/$cfg" -r "$REALM" "${args[@]}"
  fi
  if [ "$drift" = 1 ]; then live=$(kc get "authentication/config/$cfg" -r "$REALM"); fi
  for kv in "$@"; do
    check "flow $f ${s:+$s }$n ${kv%%=*}" "${kv#*=}" "$(cfg_val "$live" "${kv%%=*}")"
  done
}
# The three condition configs of login_steps.
login_cfgs() { # flow rows prefix
  ensure_cfg "$1" "$2" "" "Condition - Level of Authentication" "$3-max-age" \
    loa-condition-level=1 "loa-max-age=$max_age"
  ensure_cfg "$1" "$2" "$3-otp" "Condition - user role" "$3-otp-role" "condUserRole=$MFA" negate=true
  ensure_cfg "$1" "$2" "$3-mfa" "Condition - user role" "$3-mfa-role" "condUserRole=$MFA" negate=false
}
rebuild_flow() { # alias id -> unbinds the realm browser flow, deletes the flow
  # Keycloak deletes only unbound flows: the built-in `browser` flow serves
  # logins until the flow is bound again a few calls later.
  echo "rebuilding flow $1"
  kc update "realms/$REALM" -s browserFlow=browser
  kc delete "authentication/flows/$2" -r "$REALM"
}
# OTP policy and the CONFIGURE_TOTP required action of $REALM.
otp_settings() {
  local args=() p live got
  for p in $(conf otp_policy); do args+=(-s "$p"); done
  kc update "realms/$REALM" "${args[@]}"
  live=$(kc get "realms/$REALM")
  for p in $(conf otp_policy); do
    got=$(printf '%s\n' "$live" | grep -E "^  \"${p%%=*}\" : " | sed -E 's/^[^:]+: //; s/,$//; s/^"//; s/"$//' || true)
    check "$REALM ${p%%=*}" "${p#*=}" "$got"
  done
  kc update authentication/required-actions/CONFIGURE_TOTP -r "$REALM" -s enabled=true
  got=$(kc get authentication/required-actions/CONFIGURE_TOTP -r "$REALM" --fields enabled |
    sed -n 's/^ *"enabled" : \([a-z]*\).*$/\1/p')
  check "$REALM required action CONFIGURE_TOTP enabled" true "$got"
}
check_flow() { # flow rows expected-shape
  if [ "$(shape "$2")" = "$3" ]; then
    echo "ok   flow $1: $(printf '%s\n' "$2" | wc -l | tr -d ' ') executions"
  else
    printf 'FAIL flow %s:\n%s\n' "$1" "$(shape "$2")" >&2
    rc=1
  fi
}

# --- platform.conf: the Keycloak admin (master realm) --------------------------
# Brute-force detection (master_fields of sessions.conf) and events. Then the
# automation client: the Job logs in with it, so OTP on the admin user cannot
# lock the Job out. Only when that login works does the master browser flow
# require OTP, and does every master client lose the password grant, which
# the Job's admin-password fallback uses.
REALM=master
master_lines=""
for f in $(conf master_fields); do
  master_lines="$master_lines$(session_lines | grep "^$f=" | tail -n 1 || true)
"
done
set_fields "$master_lines" master
events_settings
MFU=$(conf master_frontend_url)
kc update "realms/$REALM" -s "attributes.frontendUrl=$MFU"
check "master frontendUrl" "$MFU" \
  "$(kc get "realms/$REALM" | sed -n 's/^ *"frontendUrl" : "\(.*\)",\{0,1\}$/\1/p')"
if [ -z "$(client_id "$AUTO")" ]; then
  echo "creating master client $AUTO"
  kc create clients -r "$REALM" -s clientId="$AUTO" -s protocol=openid-connect \
    -s publicClient=false -s standardFlowEnabled=false -s directAccessGrantsEnabled=false \
    -s implicitFlowEnabled=false -s serviceAccountsEnabled=true \
    -s 'description=keycloak-realm-settings Job (platform.conf automation_client)' >/dev/null
fi
auto_ok=0
id=$(client_id "$AUTO")
if [ -z "$id" ]; then
  check "master client $AUTO" present ""
else
  # The secret is never printed: only whether the live one matches.
  field=secret
  if usable "$AUTO_SECRET"; then
    kc update "clients/$id" -r "$REALM" -s "$field=$AUTO_SECRET"
  else
    echo "WARN master client $AUTO: $AUTO_VAR is unset or PENDING; client $field left as is" >&2
  fi
  sa="service-account-$AUTO"
  if ! kc get-roles -r "$REALM" --uusername "$sa" --format csv --noquotes --fields name | grep -qx admin; then
    kc add-roles -r "$REALM" --uusername "$sa" --rolename admin
  fi
  if kc get-roles -r "$REALM" --uusername "$sa" --format csv --noquotes --fields name | grep -qx admin; then
    got=present
  else
    got=absent
  fi
  check "master client $AUTO realm role admin" present "$got"
  # Keycloak 26.8.2 refuses Admin API tokens without the kc-admin-api scope
  # (CVE-2026-19688, #1163). The scope exists once the database has been
  # migrated to 26.8.2; it must be on the client before that version runs,
  # since the client cannot add it to itself afterwards.
  sid=$(name_id client-scopes kc-admin-api)
  if [ -n "$sid" ]; then
    if ! kc get "clients/$id/default-client-scopes" -r "$REALM" --format csv --noquotes --fields name | grep -qx kc-admin-api; then
      kc update "clients/$id/default-client-scopes/$sid" -r "$REALM"
    fi
    if kc get "clients/$id/default-client-scopes" -r "$REALM" --format csv --noquotes --fields name | grep -qx kc-admin-api; then
      got=present
    else
      got=absent
    fi
    check "master client $AUTO default scope kc-admin-api" present "$got"
  fi
  # A fresh login with the client alone, and one read with that token.
  if login /tmp/kcadm-auto.config &&
    "$KCADM" get realms/master --config /tmp/kcadm-auto.config --fields realm >/dev/null 2>&1; then
    auto_ok=1
    got=ok
  else
    got=failed
  fi
  rm -f /tmp/kcadm-auto.config
  check "master client $AUTO login" ok "$got"
fi

master_rows() {
  printf '%s\n' "ALTERNATIVE,Cookie,0" "ALTERNATIVE,$MASTER_FLOW-forms,0" \
    "REQUIRED,Username Password Form,1" "REQUIRED,OTP Form,1"
}
if [ "$auto_ok" = 1 ]; then
  otp_settings
  mid=$(flow_id "$MASTER_FLOW")
  if [ -n "$mid" ] && [ "$(shape "$(flow_rows "$MASTER_FLOW")")" != "$(master_rows)" ]; then
    rebuild_flow "$MASTER_FLOW" "$mid"
    mid=""
  fi
  if [ -z "$mid" ]; then
    new_flow "$MASTER_FLOW" 'Keycloak admin login: password and OTP for every user (platform.conf)'
    step "$MASTER_FLOW" auth-cookie
    sub "$MASTER_FLOW" "$MASTER_FLOW-forms"
    step "$MASTER_FLOW-forms" auth-username-password-form
    step "$MASTER_FLOW-forms" auth-otp-form
    printf '%s\n' "Cookie|ALTERNATIVE" "$MASTER_FLOW-forms|ALTERNATIVE" \
      "Username Password Form|REQUIRED" "OTP Form|REQUIRED" | set_reqs "$MASTER_FLOW"
  fi
  check_flow "$MASTER_FLOW" "$(flow_rows "$MASTER_FLOW")" "$(master_rows)"
  kc update "realms/$REALM" -s browserFlow="$MASTER_FLOW"
  got=$(kc get "realms/$REALM" --fields browserFlow | sed -n 's/^ *"browserFlow" : "\(.*\)",\{0,1\}$/\1/p')
  check "master browserFlow" "$MASTER_FLOW" "$got"
  # A run that logged in with the admin password (a new database) goes on as
  # the client before the password grant goes away.
  if [ "$login_as" != "client $AUTO" ] && login "$CFG"; then
    echo "ok   login as $login_as"
  fi
  no_direct_grants "" master
else
  echo "FAIL master browser flow and password grants left as is: the Job cannot log in as $AUTO, and OTP on the admin would lock it out" >&2
  rc=1
fi
REALM=$HOMELAB

events_settings

# --- platform.conf: OTP for the members of mfa_groups ----------------------------
otp_settings
if ! kc get roles -r "$REALM" --format csv --noquotes --fields name | grep -qx "$MFA"; then
  echo "creating realm role $MFA"
  kc create roles -r "$REALM" -s name="$MFA" -s 'description=Must use OTP to log in (platform.conf mfa_groups)' >/dev/null
fi
mfa_live() { kc get "roles/$MFA/groups" -r "$REALM" --format csv --noquotes --fields name | sorted; }
want_groups=$(conf mfa_groups | sorted)
live_groups=$(mfa_live)
for g in $want_groups; do
  if [ -z "$(name_id groups "$g")" ]; then
    echo "creating group $g"
    kc create groups -r "$REALM" -s name="$g" >/dev/null
  fi
  case " $live_groups " in
    *" $g "*) ;;
    *) kc add-roles -r "$REALM" --gid "$(name_id groups "$g")" --rolename "$MFA" ;;
  esac
done
for g in $live_groups; do
  case " $want_groups " in
    *" $g "*) ;;
    *)
      echo "removing realm role $MFA from group $g"
      kc remove-roles -r "$REALM" --gid "$(name_id groups "$g")" --rolename "$MFA"
      ;;
  esac
done
check "realm role $MFA groups" "$want_groups" "$(mfa_live)"

# --- platform.conf: the realm browser flow --------------------------------------
# A flow of another shape (an older version of login_steps, or a Job stopped
# half-way) is rebuilt.
fid=$(flow_id "$FLOW")
if [ -n "$fid" ] && [ "$(shape "$(flow_rows "$FLOW")")" != "$(login_rows "$FLOW" 0)" ]; then
  rebuild_flow "$FLOW" "$fid"
  fid=""
fi
if [ -z "$fid" ]; then
  new_flow "$FLOW" 'Browser login; platform clients re-authenticate after platform.conf loa_max_age; OTP for mfa_role'
  login_steps "$FLOW" "$FLOW"
  login_reqs "$FLOW" | set_reqs "$FLOW"
fi
loa_rows=$(flow_rows "$FLOW")
login_cfgs "$FLOW" "$loa_rows" "$FLOW"

kc update "realms/$REALM" -s browserFlow="$FLOW" -s "attributes.\"acr.loa.map\"=\"{\\\"$ACR\\\":1}\""

# --- platform.conf: no password grant except direct_grant_clients --------------
no_direct_grants "$(conf direct_grant_clients)"

# --- platform.conf: clients that must not exist --------------------------------
for c in $(conf removed_clients); do
  id=$(client_id "$c")
  if [ -n "$id" ]; then
    echo "deleting client $c"
    kc delete "clients/$id" -r "$REALM"
  fi
  if [ -z "$(client_id "$c")" ]; then got=absent; else got=present; fi
  check "client $c" absent "$got"
done

# --- platform.conf: confidential clients for oauth2-proxy ----------------------
for pc in $(conf proxy_clients); do
  c=${pc%%:*}
  g=${pc#*:}
  if [ -z "$(name_id groups "$g")" ]; then
    echo "creating group $g"
    kc create groups -r "$REALM" -s name="$g" >/dev/null
  fi
  if [ -n "$(name_id groups "$g")" ]; then got=present; else got=absent; fi
  check "group $g" present "$got"

  if [ -z "$(client_id "$c")" ]; then
    echo "creating client $c"
    kc create clients -r "$REALM" -s clientId="$c" -s protocol=openid-connect \
      -s publicClient=false -s standardFlowEnabled=true -s directAccessGrantsEnabled=false \
      -s implicitFlowEnabled=false -s serviceAccountsEnabled=false \
      -s 'attributes."pkce.code.challenge.method"=S256' >/dev/null
  fi
  id=$(client_id "$c")
  if [ -z "$id" ]; then
    check "client $c" present ""
    continue
  fi

  # The secret is never printed: only whether the live one matches.
  var="$(printf '%s' "$c" | tr 'a-z-' 'A-Z_')_CLIENT_SECRET"
  want=${!var:-}
  field=secret
  if [ -z "$want" ] || [ "${want#PENDING}" != "$want" ]; then
    echo "WARN client $c: $var is unset or PENDING; client $field left as is" >&2
  else
    kc update "clients/$id" -r "$REALM" -s "$field=$want"
    live=$(kc get "clients/$id/client-$field" -r "$REALM" | sed -n 's/^ *"value" : "\(.*\)",\{0,1\}$/\1/p')
    if [ "$live" = "$want" ]; then got=matches; else got=differs; fi
    check "client $c $field ($var)" matches "$got"
  fi
  unset want live

  sid=$(name_id client-scopes groups)
  if ! kc get "clients/$id/default-client-scopes" -r "$REALM" --format csv --noquotes --fields name | grep -qx groups; then
    kc update "clients/$id/default-client-scopes/$sid" -r "$REALM"
  fi
  if kc get "clients/$id/default-client-scopes" -r "$REALM" --format csv --noquotes --fields name | grep -qx groups; then
    got=present
  else
    got=absent
  fi
  check "client $c default scope groups" present "$got"

  if ! kc get "clients/$id/protocol-mappers/models" -r "$REALM" --format csv --noquotes --fields name | grep -qx audience; then
    kc create "clients/$id/protocol-mappers/models" -r "$REALM" -s name=audience \
      -s protocol=openid-connect -s protocolMapper=oidc-audience-mapper \
      -s "config.\"included.client.audience\"=$c" -s 'config."access.token.claim"=true' \
      -s 'config."id.token.claim"=false' >/dev/null
  fi
  if kc get "clients/$id/protocol-mappers/models" -r "$REALM" --format csv --noquotes --fields name | grep -qx audience; then
    got=present
  else
    got=absent
  fi
  check "client $c audience mapper" present "$got"
done

# --- platform.conf: default ACR of the platform clients -----------------------
# After proxy_clients, so a platform client that is also a new proxy client
# exists by now.
for c in $clients; do
  id=$(client_id "$c")
  if [ -z "$id" ]; then
    check "client $c" present ""
    continue
  fi
  kc update "clients/$id" -r "$REALM" -s "attributes.\"default.acr.values\"=$ACR"
  # `--fields attributes` returns an empty map: read the whole client.
  got=$(kc get "clients/$id" -r "$REALM" | sed -n 's/^ *"default\.acr\.values" : "\(.*\)",\{0,1\}$/\1/p')
  check "client $c default.acr.values" "$ACR" "$got"
done

# --- clients.conf: redirect URIs and web origins -------------------------------
json_list() { # space-separated values -> ["a","b"]
  local out="" v
  for v in $1; do out="$out${out:+,}\"$v\""; done
  printf '[%s]' "$out"
}
live_list() { # client JSON, field -> sorted, space-separated values
  printf '%s\n' "$1" | grep -E "^ *\"$2\" : \[" | head -n 1 |
    sed -E 's/^[^[]*\[//; s/\].*$//' | tr ',' '\n' | sed -E 's/^ *"//; s/" *$//' |
    grep -v '^$' | sort | tr '\n' ' ' | sed 's/ $//' || true
}
for c in $managed_clients; do
  id=$(client_id "$c")
  if [ -z "$id" ]; then
    check "client $c" present ""
    continue
  fi
  args=()
  fields=()
  while IFS= read -r line; do
    case "$line" in "$c".*) ;; *) continue ;; esac
    f=${line#*.}
    f=${f%%=*}
    args+=(-s "$f=$(json_list "${line#*=}")")
    fields+=("$f=${line#*=}")
  done < <(client_lines)
  kc update "clients/$id" -r "$REALM" "${args[@]}"
  live=$(kc get "clients/$id" -r "$REALM" --fields redirectUris,webOrigins)
  for f in "${fields[@]}"; do
    want=$(printf '%s\n' "${f#*=}" | tr ' ' '\n' | sort | tr '\n' ' ' | sed 's/ $//')
    check "client $c ${f%%=*}" "$want" "$(live_list "$live" "${f%%=*}")"
  done
done

# Other clients: warn about absolute wildcard redirect URIs. Keycloak's own
# consoles use relative ones (/realms/<realm>/account/*), which stay.
current=""
while IFS= read -r line; do
  case "$line" in
    *'"clientId" : '*) current=$(printf '%s' "$line" | sed -E 's/^[^:]+: "//; s/",?$//') ;;
    *'"redirectUris" : '*)
      for v in $(printf '%s' "$line" | sed -E 's/^[^[]*\[//; s/\].*$//' | tr ',' ' ' | tr -d '"'); do
        case "$v" in
          /*) ;;
          *'*'*) echo "WARN client $current has a wildcard redirect URI: $v" >&2 ;;
        esac
      done
      ;;
  esac
done < <(kc get clients -r "$REALM" --fields clientId,redirectUris)

# --- access.conf: who may log in to each client ---------------------------------
# Groups get the client role `access`; the client's own flows deny a user
# without it, after the login step (cookie included).
access_groups() { access_lines | sed -n "s/^$1=//p"; }
role_groups() { # client internal id -> sorted names of the groups mapped to its role
  kc get "clients/$1/roles/$ROLE/groups" -r "$REALM" --format csv --noquotes --fields name | sorted
}
override() { # client JSON, binding -> flow id
  printf '%s\n' "$1" | sed -n "s/^ *\"$2\" : \"\\(.*\\)\",\\{0,1\\}\$/\\1/p"
}
for c in $access_clients; do
  id=$(client_id "$c")
  if [ -z "$id" ]; then
    check "client $c" present ""
    continue
  fi
  want_groups=$(access_groups "$c" | sorted)

  if ! kc get "clients/$id/roles" -r "$REALM" --format csv --noquotes --fields name | grep -qx "$ROLE"; then
    echo "creating role $c.$ROLE"
    kc create "clients/$id/roles" -r "$REALM" -s name="$ROLE" -s 'description=May log in (access.conf)' >/dev/null
  fi
  for g in $want_groups; do
    if [ -z "$(name_id groups "$g")" ]; then
      echo "creating group $g"
      kc create groups -r "$REALM" -s name="$g" >/dev/null
    fi
  done
  live_groups=$(role_groups "$id")
  for g in $want_groups; do
    case " $live_groups " in
      *" $g "*) ;;
      *) kc add-roles -r "$REALM" --gid "$(name_id groups "$g")" --cclientid "$c" --rolename "$ROLE" ;;
    esac
  done
  for g in $live_groups; do
    case " $want_groups " in
      *" $g "*) ;;
      *)
        echo "removing $c.$ROLE from group $g"
        kc remove-roles -r "$REALM" --gid "$(name_id groups "$g")" --cclientid "$c" --rolename "$ROLE"
        ;;
    esac
  done
  check "client $c $ROLE groups" "$want_groups" "$(role_groups "$id")"
  if kc get "roles/default-roles-$REALM/composites/clients/$id" -r "$REALM" --format csv --noquotes --fields name | grep -qx "$ROLE"; then
    got=present
  else
    got=absent
  fi
  check "client $c $ROLE in default roles" absent "$got"
  n=$(kc get "clients/$id/roles/$ROLE/users" -r "$REALM" --format csv --noquotes --fields id | grep -c . || true)
  [ "$n" = 0 ] || echo "WARN client $c: $n user(s) hold $c.$ROLE directly instead of through a group" >&2

  bf="access-$c"
  df="access-$c-direct"
  want_b=$(
    echo "REQUIRED,$bf-login,0"
    login_rows "$bf" 1
    printf '%s\n' "CONDITIONAL,$bf-gate,0" "REQUIRED,Condition - user role,1" "REQUIRED,Deny access,1"
  )
  want_d=$(printf '%s\n' "REQUIRED,Username Validation,0" "REQUIRED,Password,0" \
    "CONDITIONAL,$df-otp,0" "REQUIRED,Condition - user configured,1" "REQUIRED,OTP,1" \
    "CONDITIONAL,$df-gate,0" "REQUIRED,Condition - user role,1" "REQUIRED,Deny access,1")
  bid=$(flow_id "$bf")
  did=$(flow_id "$df")
  rows_b=""
  rows_d=""
  if [ -n "$bid" ]; then rows_b=$(flow_rows "$bf"); fi
  if [ -n "$did" ]; then rows_d=$(flow_rows "$df"); fi
  # A flow that differs (an older login_steps, or a Job stopped half-way
  # through building it) is rebuilt. Keycloak deletes only unbound flows, so
  # that binding of the client falls back to the realm flow until the end of
  # this iteration. An empty value removes a binding; an empty map does not.
  if [ -n "$bid" ] && [ "$(shape "$rows_b")" != "$want_b" ]; then
    echo "rebuilding flow $bf"
    kc update "clients/$id" -r "$REALM" -s 'authenticationFlowBindingOverrides.browser='
    kc delete "authentication/flows/$bid" -r "$REALM"
    bid=""
  fi
  if [ -n "$did" ] && [ "$(shape "$rows_d")" != "$want_d" ]; then
    echo "rebuilding flow $df"
    kc update "clients/$id" -r "$REALM" -s 'authenticationFlowBindingOverrides.direct_grant='
    kc delete "authentication/flows/$did" -r "$REALM"
    did=""
  fi
  if [ -z "$bid" ]; then
    new_flow "$bf" "Browser login to $c, then deny without $c.$ROLE (access.conf)"
    sub "$bf" "$bf-login"
    sub "$bf" "$bf-gate"
    login_steps "$bf-login" "$bf"
    step "$bf-gate" conditional-user-role
    step "$bf-gate" deny-access-authenticator
    {
      echo "$bf-login|REQUIRED"
      login_reqs "$bf"
      printf '%s\n' "$bf-gate|CONDITIONAL" "Condition - user role|REQUIRED" "Deny access|REQUIRED"
    } | set_reqs "$bf"
    bid=$(flow_id "$bf")
    rows_b=$(flow_rows "$bf")
  fi
  if [ -z "$did" ]; then
    new_flow "$df" "Password grant to $c, then deny without $c.$ROLE (access.conf)"
    step "$df" direct-grant-validate-username
    step "$df" direct-grant-validate-password
    sub "$df" "$df-otp"
    step "$df-otp" conditional-user-configured
    step "$df-otp" direct-grant-validate-otp
    sub "$df" "$df-gate"
    step "$df-gate" conditional-user-role
    step "$df-gate" deny-access-authenticator
    printf '%s\n' "Username Validation|REQUIRED" "Password|REQUIRED" "$df-otp|CONDITIONAL" \
      "Condition - user configured|REQUIRED" "OTP|REQUIRED" "$df-gate|CONDITIONAL" \
      "Condition - user role|REQUIRED" "Deny access|REQUIRED" | set_reqs "$df"
    did=$(flow_id "$df")
    rows_d=$(flow_rows "$df")
  fi
  check_flow "$bf" "$rows_b" "$want_b"
  check_flow "$df" "$rows_d" "$want_d"
  login_cfgs "$bf" "$rows_b" "$bf"
  ensure_cfg "$bf" "$rows_b" "$bf-gate" "Condition - user role" "$bf-role" "condUserRole=$c.$ROLE" negate=true
  ensure_cfg "$df" "$rows_d" "$df-gate" "Condition - user role" "$df-role" "condUserRole=$c.$ROLE" negate=true

  live=$(kc get "clients/$id" -r "$REALM")
  if [ "$(override "$live" browser)" != "$bid" ] || [ "$(override "$live" direct_grant)" != "$did" ]; then
    kc update "clients/$id" -r "$REALM" -s "authenticationFlowBindingOverrides.browser=$bid" \
      -s "authenticationFlowBindingOverrides.direct_grant=$did"
    live=$(kc get "clients/$id" -r "$REALM")
  fi
  got=""
  if [ "$(override "$live" browser)" = "$bid" ]; then got=$bf; fi
  check "client $c browser flow" "$bf" "$got"
  got=""
  if [ "$(override "$live" direct_grant)" = "$did" ]; then got=$df; fi
  check "client $c direct_grant flow" "$df" "$got"
done

# --- groups.conf: subgroups ------------------------------------------------------
# Created when missing, never deleted. A subgroup holds no role: its members
# get their apps from the top-level group, which they stay in.
group_id() { # path -> id; empty when absent
  kc get "group-by-path/$1" -r "$REALM" --fields id 2>/dev/null |
    sed -n 's/^ *"id" : "\(.*\)",\{0,1\}$/\1/p' | head -n 1 || true
}
member_ids() { # group id -> " id id ... " of its direct members
  printf ' %s ' "$(kc get "groups/$1/members" -r "$REALM" -q first=0 -q max=1000 -q briefRepresentation=true \
    --format csv --noquotes --fields id | tr '\n' ' ')"
}
while IFS= read -r p; do
  if [ -z "$(group_id "$p")" ]; then
    pid=$(group_id "${p%/*}")
    if [ -n "$pid" ]; then
      echo "creating group /$p"
      kc create "groups/$pid/children" -r "$REALM" -s name="${p##*/}" >/dev/null
    fi
  fi
  gid=$(group_id "$p")
  if [ -n "$gid" ]; then got=present; else got=absent; fi
  check "group /$p" present "$got"
  [ -n "$gid" ] || continue
  live=$(kc get "groups/$gid/role-mappings" -r "$REALM")
  case "$live" in *'Mappings"'*) got=present ;; *) got=none ;; esac
  check "group /$p role mappings" none "$got"
  top_members=$(member_ids "$(group_id "${p%%/*}")")
  n=0
  for u in $(member_ids "$gid"); do
    [[ "$top_members" == *" $u "* ]] || n=$((n + 1))
  done
  [ "$n" = 0 ] || echo "WARN group /$p: $n member(s) not in /${p%%/*}" >&2
done < <(group_lines)
listed=" $(group_lines | tr '\n' ' ') "
for parent in $( (group_lines | sed 's|/.*||'; group_lines) | sort -u); do
  pid=$(group_id "$parent")
  [ -n "$pid" ] || continue
  while IFS= read -r n; do
    [ -n "$n" ] || continue
    [[ "$listed" == *" $parent/$n "* ]] || echo "WARN group /$parent/$n is not in groups.conf" >&2
  done < <(kc get "groups/$pid/children" -r "$REALM" -q first=0 -q max=1000 --format csv --noquotes --fields name)
done

# --- groups.conf: the shape of the groups claim ---------------------------------
# Every gate matches bare top-level names, so the claim keeps full.path=false.
# The scope and its one mapper must exist; the Job creates neither.
want_mapper="full.path=false claim.name=groups multivalued=true id.token.claim=true access.token.claim=true userinfo.token.claim=true"
sid=$(name_id client-scopes groups)
if [ -z "$sid" ]; then
  echo "FAIL client scope groups: absent" >&2
  rc=1
else
  mappers=$(kc get "client-scopes/$sid/protocol-mappers/models" -r "$REALM" --format csv --noquotes \
    --fields id,protocolMapper | grep -E ',oidc-group-membership-mapper$' | cut -d, -f1 || true)
  n=$(printf '%s\n' "$mappers" | grep -c . || true)
  if [ "$n" != 1 ]; then
    echo "FAIL client scope groups: $n group mappers" >&2
    rc=1
  else
    mapper_shape() {
      local live kv out=""
      live=$(kc get "client-scopes/$sid/protocol-mappers/models/$mappers" -r "$REALM")
      for kv in $want_mapper; do out="$out${out:+ }${kv%%=*}=$(cfg_val "$live" "${kv%%=*}")"; done
      printf '%s' "$out"
    }
    if [ "$(mapper_shape)" != "$want_mapper" ]; then
      args=()
      for kv in $want_mapper; do args+=(-s "config.\"${kv%%=*}\"=${kv#*=}"); done
      kc update "client-scopes/$sid/protocol-mappers/models/$mappers" -r "$REALM" "${args[@]}"
      unset args
    fi
    got=$(mapper_shape)
    if [ "$got" = "$want_mapper" ]; then
      echo "ok   client scope groups mapper $got"
    else
      echo "FAIL client scope groups mapper: want $want_mapper, got $got" >&2
      rc=1
    fi
  fi
fi
# Who receives the claim: read only, compared with groups_scope_clients.
scope_names() { # client internal id, default|optional -> " name name ... "
  printf ' %s ' "$(kc get "clients/$1/$2-client-scopes" -r "$REALM" --format csv --noquotes --fields name | tr '\n' ' ')"
}
for c in $access_clients; do
  id=$(client_id "$c")
  [ -n "$id" ] || continue
  d=0
  o=0
  if [[ "$(scope_names "$id" default)" == *" groups "* ]]; then d=1; fi
  if [[ "$(scope_names "$id" optional)" == *" groups "* ]]; then o=1; fi
  case "$d$o" in
    10) got=default ;;
    01) got=optional ;;
    11) got=default+optional ;;
    *) got=absent ;;
  esac
  want=absent
  if [[ " $(conf groups_scope_clients) " == *" $c "* ]]; then want=default; fi
  check "client $c scope groups" "$want" "$got"
done

# --- platform.conf: the pentest test user and its setup client -----------------
# The user exists between runs, disabled and in pentest_group only. The client's
# service account holds query-users and one fine-grained admin permission:
# view and manage on that user, nothing else.
PT_USER=$(conf pentest_user)
PT_GROUP=$(conf pentest_group)
PT_CLIENT=$(conf pentest_client)
PT_POLICY="$PT_CLIENT-service-account"
PT_PERMISSION="$PT_CLIENT-$PT_USER"
# Looked up by email: the homelab realm uses the email as username
# (registrationEmailAsUsername), so the username is not pentest_user (#1184).
PT_EMAIL="$PT_USER@example.org"
user_id() { # email -> id; empty when absent
  kc get users -r "$REALM" -q email="$1" -q exact=true --format csv --noquotes --fields id,email |
    while IFS=, read -r i e; do [ "$e" = "$1" ] && echo "$i"; done || true
}
json_val() { # JSON, field -> first string value of that field
  printf '%s\n' "$1" | sed -n "s/^ *\"$2\" : \"\\(.*\\)\",\\{0,1\\}\$/\\1/p" | head -n 1
}
if [ -z "$(user_id "$PT_EMAIL")" ]; then
  echo "creating user $PT_USER"
  kc create users -r "$REALM" -s username="$PT_USER" -s enabled=false -s firstName=Pentest \
    -s lastName=Test -s email="$PT_EMAIL" -s emailVerified=true >/dev/null
fi
uid=$(user_id "$PT_EMAIL")
if [ -z "$uid" ]; then
  check "user $PT_USER" present ""
else
  kc update "users/$uid" -r "$REALM" -s enabled=false
  check "user $PT_USER enabled" false "$(kc get "users/$uid" -r "$REALM" --fields enabled |
    sed -n 's/^ *"enabled" : \([a-z]*\).*$/\1/p')"
  gid=$(name_id groups "$PT_GROUP")
  if [ -z "$gid" ]; then
    echo "creating group $PT_GROUP"
    kc create groups -r "$REALM" -s name="$PT_GROUP" >/dev/null
    gid=$(name_id groups "$PT_GROUP")
  fi
  user_groups() { kc get "users/$uid/groups" -r "$REALM" --format csv --noquotes --fields id,name; }
  while IFS=, read -r g n; do
    [ -n "$g" ] || continue
    if [ "$g" != "$gid" ]; then
      echo "removing user $PT_USER from group $n"
      kc delete "users/$uid/groups/$g" -r "$REALM"
    fi
  done < <(user_groups)
  if ! user_groups | grep -qx "$gid,$PT_GROUP"; then
    kc update "users/$uid/groups/$gid" -r "$REALM" -n
  fi
  check "user $PT_USER groups" "$PT_GROUP" "$(user_groups | cut -d, -f2 | sorted)"
fi

if [ -z "$(client_id "$PT_CLIENT")" ]; then
  echo "creating client $PT_CLIENT"
  kc create clients -r "$REALM" -s clientId="$PT_CLIENT" -s protocol=openid-connect \
    -s publicClient=false -s standardFlowEnabled=false -s directAccessGrantsEnabled=false \
    -s implicitFlowEnabled=false -s serviceAccountsEnabled=true \
    -s "description=Pentest setup and teardown of user $PT_USER (platform.conf pentest_client)" >/dev/null
fi
cid=$(client_id "$PT_CLIENT")
if [ -z "$cid" ]; then
  check "client $PT_CLIENT" present ""
else
  # The secret is never printed: only whether the live one matches.
  var=$(env_name "$PT_CLIENT")
  want=${!var:-}
  field=secret
  if usable "$want"; then
    kc update "clients/$cid" -r "$REALM" -s "$field=$want"
    live=$(kc get "clients/$cid/client-$field" -r "$REALM" | sed -n 's/^ *"value" : "\(.*\)",\{0,1\}$/\1/p')
    if [ "$live" = "$want" ]; then got=matches; else got=differs; fi
    check "client $PT_CLIENT $field ($var)" matches "$got"
  else
    echo "WARN client $PT_CLIENT: $var is unset or PENDING; client $field left as is" >&2
  fi
  unset want live

  sa="service-account-$PT_CLIENT"
  sa_roles() { kc get-roles -r "$REALM" --uusername "$sa" --cclientid realm-management "$@" \
    --format csv --noquotes --fields name | sorted; }
  for r in $(sa_roles); do
    if [ "$r" != query-users ]; then
      echo "removing realm-management role $r from $sa"
      kc remove-roles -r "$REALM" --uusername "$sa" --cclientid realm-management --rolename "$r"
    fi
  done
  case " $(sa_roles) " in
    *" query-users "*) ;;
    *) kc add-roles -r "$REALM" --uusername "$sa" --cclientid realm-management --rolename query-users ;;
  esac
  check "client $PT_CLIENT realm-management roles" query-users "$(sa_roles --effective)"

  kc update "realms/$REALM" -s adminPermissionsEnabled=true
  check adminPermissionsEnabled true "$(realm_val "$(kc get "realms/$REALM")" adminPermissionsEnabled)"
  ap=$(client_id admin-permissions)
  said=$(json_val "$(kc get "clients/$cid/service-account-user" -r "$REALM" --fields id)" id)
  if [ -z "$ap" ] || [ -z "$said" ] || [ -z "$uid" ]; then
    check "admin permission $PT_PERMISSION" present ""
  else
    rs="clients/$ap/authz/resource-server"
    named() { # list path, name -> id of the entry with exactly that name
      kc get "$rs/$1" -r "$REALM" -q name="$2" --format csv --noquotes --fields id,name |
        grep -E ",$2\$" | cut -d, -f1 || true
    }
    pol_body="{\"name\":\"$PT_POLICY\",\"logic\":\"POSITIVE\",\"users\":[\"$said\"],\"description\":\"The service account of client $PT_CLIENT (platform.conf)\"}"
    pid=$(named policy "$PT_POLICY")
    if [ -z "$pid" ]; then
      kc create "$rs/policy/user" -r "$REALM" -b "$pol_body" >/dev/null
      pid=$(named policy "$PT_POLICY")
    else
      kc update "$rs/policy/user/$pid" -r "$REALM" -n -b "{\"id\":\"$pid\",${pol_body#\{}"
    fi
    got=$(kc get "$rs/policy/user/$pid" -r "$REALM" | tr -d ' \n' | sed -n 's/.*"users":\[\([^]]*\)\].*/\1/p' | tr -d '"')
    check "policy $PT_POLICY users" "$said" "$got"

    perm_body="{\"name\":\"$PT_PERMISSION\",\"resourceType\":\"Users\",\"scopes\":[\"view\",\"manage\"],\"resources\":[\"$uid\"],\"policies\":[\"$PT_POLICY\"],\"decisionStrategy\":\"UNANIMOUS\",\"description\":\"view and manage user $PT_USER only (platform.conf)\"}"
    mid=$(named permission "$PT_PERMISSION")
    if [ -z "$mid" ]; then
      kc create "$rs/permission/scope" -r "$REALM" -b "$perm_body" >/dev/null
      mid=$(named permission "$PT_PERMISSION")
    else
      kc update "$rs/permission/scope/$mid" -r "$REALM" -n -b "{\"id\":\"$mid\",${perm_body#\{}"
    fi
    if [ -z "$mid" ]; then
      check "admin permission $PT_PERMISSION" present ""
    else
      names() { kc get "$rs/policy/$mid/$1" -r "$REALM" --format csv --noquotes --fields name | sorted; }
      check "admin permission $PT_PERMISSION scopes" "manage view" "$(names scopes)"
      check "admin permission $PT_PERMISSION resources" "$uid" "$(names resources)"
      check "admin permission $PT_PERMISSION policies" "$PT_POLICY" "$(names associatedPolicies)"
      check "policy $PT_POLICY permissions" "$PT_PERMISSION" \
        "$(kc get "$rs/policy/$pid/dependentPolicies" -r "$REALM" --format csv --noquotes --fields name | sorted)"
    fi
  fi
fi

# --- platform.conf: the onboarding client --------------------------------------
# Users and group membership of this realm only (docs/runbooks/add-a-person.md).
OB_CLIENT=$(conf onboarding_client)
OB_ROLES="manage-users query-groups view-users"
if [ -z "$(client_id "$OB_CLIENT")" ]; then
  echo "creating client $OB_CLIENT"
  kc create clients -r "$REALM" -s clientId="$OB_CLIENT" -s protocol=openid-connect \
    -s publicClient=false -s standardFlowEnabled=false -s directAccessGrantsEnabled=false \
    -s implicitFlowEnabled=false -s serviceAccountsEnabled=true \
    -s 'description=Admin API steps of docs/runbooks/add-a-person.md (platform.conf onboarding_client)' >/dev/null
fi
cid=$(client_id "$OB_CLIENT")
if [ -z "$cid" ]; then
  check "client $OB_CLIENT" present ""
else
  # The secret is never printed: only whether the live one matches.
  var=$(env_name "$OB_CLIENT")
  want=${!var:-}
  field=secret
  if usable "$want"; then
    kc update "clients/$cid" -r "$REALM" -s "$field=$want"
    live=$(kc get "clients/$cid/client-$field" -r "$REALM" | sed -n 's/^ *"value" : "\(.*\)",\{0,1\}$/\1/p')
    if [ "$live" = "$want" ]; then got=matches; else got=differs; fi
    check "client $OB_CLIENT $field ($var)" matches "$got"
  else
    echo "WARN client $OB_CLIENT: $var is unset or PENDING; client $field left as is" >&2
  fi
  unset want live

  sa="service-account-$OB_CLIENT"
  # Direct roles: view-users is a composite that adds query-users.
  ob_roles() { kc get-roles -r "$REALM" --uusername "$sa" --cclientid realm-management \
    --format csv --noquotes --fields name | sorted; }
  for r in $(ob_roles); do
    case " $OB_ROLES " in
      *" $r "*) ;;
      *)
        echo "removing realm-management role $r from $sa"
        kc remove-roles -r "$REALM" --uusername "$sa" --cclientid realm-management --rolename "$r"
        ;;
    esac
  done
  for r in $OB_ROLES; do
    case " $(ob_roles) " in
      *" $r "*) ;;
      *) kc add-roles -r "$REALM" --uusername "$sa" --cclientid realm-management --rolename "$r" ;;
    esac
  done
  check "client $OB_CLIENT realm-management roles" "$OB_ROLES" "$(ob_roles)"
fi

# Read back the realm flow and its binding.
check_flow "$FLOW" "$loa_rows" "$(login_rows "$FLOW" 0)"
realm=$(kc get "realms/$REALM")
check browserFlow "$FLOW" "$(printf '%s\n' "$realm" | sed -n 's/^ *"browserFlow" : "\(.*\)",\{0,1\}$/\1/p')"
check acr.loa.map "{\\\"$ACR\\\":1}" "$(printf '%s\n' "$realm" | sed -n 's/^ *"acr\.loa\.map" : "\(.*\)",\{0,1\}$/\1/p')"
exit "$rc"
