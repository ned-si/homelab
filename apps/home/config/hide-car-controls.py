"""Hide the car's controls from the auto-generated Overview (#2720).

The `config` init container runs it on the entity registry before Home
Assistant starts. Every button, cover, lock and switch of the car is marked
hidden, except KEEP: the rule names domains, not controls, so the car's
control names stay out of the public repo and a control that a firmware
update adds starts hidden. Hiding is not a permission
(docs/home-automation.md#dashboards).

Exit 0 with nothing written when there is nothing to hide; non-zero on a
registry it cannot read, which the init container logs without stopping
Home Assistant.
"""
from __future__ import annotations

import json
import os
import sys

PREFIX = "voiture_"
DOMAINS = {"button", "cover", "lock", "switch"}
# Safe to show to every account; the evcc bridge drives the first two.
KEEP = {
    "button.voiture_wake_up",
    "switch.voiture_charger",
    "switch.voiture_heated_steering",
    "button.voiture_force_data_update",
}


def to_hide(entity_id: str) -> bool:
    domain, _, object_id = entity_id.partition(".")
    return domain in DOMAINS and object_id.startswith(PREFIX) and entity_id not in KEEP


def hide(registry: dict) -> list[str]:
    """Mark the car's controls hidden; an entity hidden for another reason is left as it is."""
    changed = []
    for entity in registry["data"]["entities"]:
        if to_hide(entity["entity_id"]) and entity.get("hidden_by") is None:
            entity["hidden_by"] = "user"
            changed.append(entity["entity_id"])
    return changed


def main(path: str) -> int:
    if not os.path.exists(path):
        print("ok: no entity registry yet, nothing to hide")
        return 0
    with open(path, encoding="utf-8") as f:
        registry = json.load(f)
    changed = hide(registry)
    if changed:
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(registry, f, indent=2, ensure_ascii=False)
        os.chmod(tmp, os.stat(path).st_mode)
        os.replace(tmp, path)
    print(f"ok: {len(changed)} car controls newly hidden")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
