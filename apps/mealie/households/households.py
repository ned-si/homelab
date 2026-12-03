"""Give every user of Mealie's landing household a household of their own.

Mealie keeps meal plans, shopping lists and cookbooks per household, and a
new SSO account always lands in DEFAULT_HOUSEHOLD. Left there, every
relative and friend would share their plans and lists with all the others,
so each one is moved into a new household, named after the account's id
(names are visible to every user in the recipe filters). Users of any other
household are left alone.

Standard library only. Errors print method, path and status, never a body
or a header: both can hold the token.
"""

import json
import os
import sys
import urllib.error
import urllib.request

BASE = os.environ.get("MEALIE_URL", "http://mealie:9000").rstrip("/")
LANDING = os.environ.get("LANDING_HOUSEHOLD", "Guests")
DRY_RUN = os.environ.get("DRY_RUN") == "1"


def token():
    path = os.environ.get("MEALIE_TOKEN_FILE")
    if path:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return os.environ["MEALIE_TOKEN"].strip()


TOKEN = token()


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        BASE + path,
        data=data,
        method=method,
        headers={"Authorization": "Bearer " + TOKEN, "Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        sys.exit("%s %s: HTTP %d" % (method, path.split("?")[0], e.code))
    except urllib.error.URLError as e:
        sys.exit("%s %s: %s" % (method, path.split("?")[0], e.reason))


def household_name(user_id):
    return "Guest " + user_id.split("-")[0]


def main():
    households = call("GET", "/api/admin/households?perPage=-1")["items"]
    users = call("GET", "/api/admin/users?perPage=-1")["items"]
    landing = {h["id"] for h in households if h["name"] == LANDING}
    if not landing:
        sys.exit("household %r not found: every first login fails without it" % LANDING)
    names = {(h["groupId"], h["name"]) for h in households}

    moved = 0
    for u in users:
        if u["householdId"] not in landing:
            continue
        name = household_name(u["id"])
        if DRY_RUN:
            print("would move user %s to household %r" % (u["id"], name))
            continue
        if (u["groupId"], name) not in names:
            call("POST", "/api/admin/households", {"name": name, "groupId": u["groupId"]})
            names.add((u["groupId"], name))
            print("created household %r" % name)
        full = call("GET", "/api/admin/users/" + u["id"])
        full["household"] = name
        after = call("PUT", "/api/admin/users/" + u["id"], full)
        if after.get("household") != name:
            sys.exit("user %s: still in household %r" % (u["id"], after.get("household")))
        print("moved user %s to household %r" % (u["id"], name))
        moved += 1

    print("households: %d user(s) moved out of %r%s" % (moved, LANDING, " (dry run)" if DRY_RUN else ""))


if __name__ == "__main__":
    main()
