"""Cloud extensions missing from the published azp-cli revision."""
import re


def region_progress(frame):
    from azp import screen_semantics
    if hasattr(screen_semantics, "read_region_progress"):
        return screen_semantics.read_region_progress(frame)
    from azp.ocr_engine import ocr_roi
    rows = [(r["text"].replace(" ", ""), *r["center"])
            for r in ocr_roi(frame, roi=(1320, 63, 1880, 315))["items"]]
    regions = [t for t, x, y in rows if 1490 <= x <= 1710 and 90 <= y <= 125
               and re.fullmatch(r"[\u4e00-\u9fff]{2,12}", t)]
    if len(regions) != 1:
        return {"ok": False, "reason": "region_unreadable"}
    result = {"ok": True, "region": regions[0]}
    for prefix, key in (("奇波解", "kibo_puzzles"), ("探索挑战", "exploration_challenges"),
                        ("乌咪", "wumi"), ("星律", "star_melodies")):
        labels = [x for t, x, y in rows if 250 <= y <= 276 and t.startswith(prefix)]
        counts = [m for t, x, y in rows if len(labels) == 1 and abs(x-labels[0]) <= 35 and 277 <= y <= 308
                  if (m := re.fullmatch(r"(\d+)/(\d+)", t))]
        if len(counts) != 1 or int(counts[0][1]) > int(counts[0][2]):
            return {"ok": False, "reason": "counter_unreadable", "counter": key}
        result[key] = {"completed": int(counts[0][1]), "total": int(counts[0][2])}
    return result


def pickup_lines(frame):
    from azp import rewards
    if hasattr(rewards, "_pickup_lines"):
        return rewards._pickup_lines(frame)
    from azp.ocr_engine import ocr_roi
    rows = ocr_roi(frame, roi=(35, 450, 660, 810))["items"]
    return {m[1]+"×"+m[2] for row in rows if (m := re.fullmatch(
        r"([\u4e00-\u9fff][\u4e00-\u9fff·]+)[×xX]([1-9]\d*)", row["text"].replace(" ", "")))}


def open_chest(client):
    from azp import rewards
    if hasattr(rewards, "open_cloud_chest"):
        def abort():
            client.check()
            return False
        return rewards.open_cloud_chest(client.backend, abort_fn=abort)
    from azp.screen_semantics import read_interact_prompt
    from azur_cloud import observed_hud

    def selected(im):
        hud = observed_hud(im)
        if not hud["in_world_hud"] or hud["in_combat"] or hud["hazard_vignette"]:
            return None
        p = read_interact_prompt(im)
        if p["has_interact_f"] and p["category"] == "chest" and "宝箱" in p["primary"]:
            return p["primary"]
    before = client.frame()
    label = selected(before)
    old = pickup_lines(before)
    confirm = client.frame()
    if not label or selected(confirm) != label:
        return {"ok": False, "input_sent": False, "reason": "chest_prompt_changed"}
    old.update(pickup_lines(confirm))
    client.key("f")
    after = client.wait(lambda im: selected(im) != label and pickup_lines(im)-old,
                        description="new pickup after opening chest")
    return {"ok": True, "input_sent": True, "reason": "reward_verified",
            "rewards": sorted(pickup_lines(after)-old)}
