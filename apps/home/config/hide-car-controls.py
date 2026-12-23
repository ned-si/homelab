"""Hide the car's controls from the auto-generated Overview (#2720) and from Assist.

The `config` init container runs it on the entity registry before Home
Assistant starts. Every button, cover, lock and switch of the car is marked
hidden, except KEEP: the rule names domains, not controls, so the rule needs
no control name and a control that a firmware update adds starts hidden.
The watch's scripts and timers are hidden the same way: they are for the
watch, not the dashboards. Every entity of these rules is also removed from
Assist, since voice would reach a hidden control. Hiding is not a permission
(docs/home-automation.md#dashboards).

Exit 0 with nothing written when there is nothing to change; non-zero on a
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
WATCH_PREFIX = "watch_"
WATCH_DOMAINS = {"script", "timer"}


def to_hide(entity_id: str) -> bool:
    domain, _, object_id = entity_id.partition(".")
    if domain in WATCH_DOMAINS:
        return object_id.startswith(WATCH_PREFIX)
    return domain in DOMAINS and object_id.startswith(PREFIX) and entity_id not in KEEP


def hide(registry: dict) -> tuple[list[str], list[str]]:
    """Mark the entities hidden and off Assist; an entity hidden for another reason keeps its reason."""
    hidden, unexposed = [], []
    for entity in registry["data"]["entities"]:
        if not to_hide(entity["entity_id"]):
            continue
        if entity.get("hidden_by") is None:
            entity["hidden_by"] = "user"
            hidden.append(entity["entity_id"])
        options = entity.get("options") or {}
        conversation = options.get("conversation") or {}
        if conversation.get("should_expose") is not False:
            entity["options"] = {**options, "conversation": {**conversation, "should_expose": False}}
            unexposed.append(entity["entity_id"])
    return hidden, unexposed


def main(path: str) -> int:
    if not os.path.exists(path):
        print("ok: no entity registry yet, nothing to hide")
        return 0
    with open(path, encoding="utf-8") as f:
        registry = json.load(f)
    hidden, unexposed = hide(registry)
    if hidden or unexposed:
        tmp = f"{path}.tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(registry, f, indent=2, ensure_ascii=False)
        os.chmod(tmp, os.stat(path).st_mode)
        os.replace(tmp, path)
    print(f"ok: {len(hidden)} newly hidden, {len(unexposed)} removed from Assist")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
