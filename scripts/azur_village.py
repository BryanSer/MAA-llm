"""On-site evidence for the village, whose adventure map has no regional counters."""

from __future__ import annotations

import json
import math
import time

from azur_cloud import (
    close_receipt_point,
    exploration_button,
    open_map,
    panel,
    words,
    world,
)
from azur_navigation import kibo_hint, map_fit, minimap_position
from project_paths import runtime_root
from runner import atomic_json


def arrival_panel(client, atlas):
    frame = open_map(client)
    if map_fit(atlas, frame) is None:
        frame = client.wait(lambda f: map_fit(atlas, f) is not None,
                            description="registered village map")
    if exploration_button(frame):
        return panel(client)
    return frame, {"ok": True, "region": "夏露露村", "kibo_puzzles": None}


def local_coverage(markers):
    folder = runtime_root() / "state/azur-kibo"
    verified = []
    for marker in markers:
        path = folder / (marker["id"].replace("/", "-") + ".json")
        if (
            path.is_file()
            and json.loads(path.read_text("utf-8")).get("status") == "verified"
        ):
            verified.append(marker["id"])
    return {
        "夏露露村": {
            "completed": len(verified),
            "total": len(markers),
            "basis": "verified_local_route_sites",
            "in_game_counter": None,
            "verified_sites": verified,
        }
    }


def field_observation(atlas, frame, anchor):
    from azur.providers import pickup_lines as _pickup_lines

    match = minimap_position(atlas, frame, anchor)
    pos = None if match is None else [round(float(v), 1) for v in match[0]]
    return {
        "position": pos,
        "q_hint": kibo_hint(frame),
        "pickup_lines": sorted(_pickup_lines(frame)),
    }


def local_proof(before, after, rewards, explicit_receipt, clear_frames):
    a, b = before["position"], after["position"]
    return bool(
        before["q_hint"]
        and not after["q_hint"]
        and clear_frames >= 2
        and a is not None
        and b is not None
        and math.dist(a, b) <= 20
        and (rewards or explicit_receipt)
    )


def finish_site(client, atlas, marker, result, folder, record):
    from azp import ocr_tpl
    from azp.vision import mask_uid_image

    before = result["local_before"]
    anchor = (marker["x"], marker["y"])
    rewards = set()
    explicit_receipt = False
    clear_frames = 0
    deadline = time.monotonic() + 18
    while time.monotonic() < deadline:
        frame = client.frame()
        dismiss = close_receipt_point(frame)
        if dismiss is not None:
            mask_uid_image(frame, str(folder / "pickup.png"))
            explicit_receipt = True
            client.click(dismiss)
            client.wait(world)
            continue
        if world(frame):
            obs = field_observation(atlas, frame, anchor)
            new = set(obs["pickup_lines"]) - set(before["pickup_lines"])
            if new - rewards:
                mask_uid_image(frame, str(folder / "pickup.png"))
            rewards.update(new)
            clear_frames = 0 if obs["q_hint"] else clear_frames + 1
            result.update(
                local_after=obs,
                new_pickups=sorted(rewards),
                reward_popup=explicit_receipt,
            )
            if local_proof(before, obs, rewards, explicit_receipt, clear_frames):
                mask_uid_image(frame, str(folder / "after.png"))
                result["status"] = "verified"
                break
            if not result.get("investigated") and ocr_tpl.read_interact_prompt(frame)[
                "options"
            ] == ["调查"]:
                confirm = client.frame()
                if world(confirm) and ocr_tpl.read_interact_prompt(confirm)[
                    "options"
                ] == ["调查"]:
                    result["investigated"] = True
                    atomic_json(record, result)
                    client.key("f")
        time.sleep(0.4)
    atomic_json(record, result)
    return result
