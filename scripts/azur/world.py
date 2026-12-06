"""World visits use atlas positions, onsite prompts and upstream action receipts."""
from collections import Counter
from functools import cache
import json
import math

from azur_cloud import field, open_map, panel, words, world
from azur_map import Atlas, MARKERS, NAV, SCENES
from azur_navigation import approach, map_fit, position, travel, WaypointUnavailable
from runner import game_day
from .state import Journal, read


TYPES = {"chest": (3, 1), "challenge": (7, 1), "wumi": (7, 3)}
SOLVERS = {"祖赞卡之梯": "solve_zuzanka_ladder", "坐骑挑战": "solve_mount_race",
           "变身菜鸡": "solve_cabbage_run"}


def sites(task, map_id):
    rows = json.loads((MARKERS / f"markers_{SCENES[map_id]}.json").read_text("utf-8-sig"))
    return [{"id": f"{map_id}/{r['id']}", "kind": r["n"], "x": r["x"], "y": r["y"]} for r in rows
            if (r["t"], r["sub"]) == TYPES[task]]


def prompt(frame, task, kind):
    from azp.screen_semantics import read_interact_prompt, detect_floating_markers
    p = read_interact_prompt(frame)
    if not p["has_interact_f"] or not p["primary"]:
        return False
    label = p["primary"]
    if task == "chest":
        return p["category"] == "chest" and "宝箱" in label
    if task == "challenge":
        return kind in label or (p["category"] == "challenge" and label in ("开启挑战", "开始挑战"))
    if "乌咪" in label:
        return True
    return label == "调查" and any(
        row.get("distance_m") is not None and row["distance_m"] <= 5
        for row in detect_floating_markers(frame, kinds=("wumi",)))


@cache
def jenga_detector():
    from .assets import ok_module
    return ok_module("jenga_detector").JengaDetector()


def challenge_started(im, kind):
    # Match the minigame objective before allowing its specialized key bindings.
    if kind == "祖赞卡之梯":
        import numpy as np
        return jenga_detector().is_active(np.asarray(im.convert("RGB"))[:, :, ::-1])
    labels = "".join(r["text"] for r in words(im, (0, 55, 1900, 800)))
    return any(term in labels for term in {
        "变身菜鸡": ("收集种子", "菜鸡形态"),
        "坐骑挑战": ("检查点", "通过光圈", "抵达终点"),
    }[kind])


def visit(client, atlas, task, site, ledger, key):
    kind = site["kind"]
    target = (site["x"], site["y"])
    hint = lambda im: prompt(im, task, kind)
    baseline = []
    def at_site():
        baseline.append(panel(client))
    outcome = approach(client, atlas, site, on_arrival=at_site if task != "chest" else None,
                       hint=hint, follow_symbol=False)
    if outcome != "hint":
        return ledger.save(key, status="unobserved", reason=outcome)
    frame = client.frame()
    if not hint(frame):
        return ledger.save(key, status="unobserved", reason="prompt_changed")

    def act():
        if task == "chest":
            from .providers import open_chest
            result = open_chest(client)
            state = ("verified" if result.get("ok") and result.get("reason") == "reward_verified"
                     else "unknown" if result.get("input_sent") else "unobserved")
            return {"status": state, "result": result}, client.frame()
        _, before = baseline[0]
        client.key("f")
        if task == "challenge":
            from azp import minigames
            from .session import ChallengeScreenLost
            active = lambda im: challenge_started(im, kind)
            client.wait(active, description=kind)
            client.challenge_screen = active
            try:
                getattr(minigames, SOLVERS[kind])()
            except ChallengeScreenLost:
                pass  # The regional counter below decides the result.
            finally:
                client.challenge_screen = None
        from azur_cloud import close_receipt_point
        receipt = client.wait(lambda im: close_receipt_point(im) or world(im) and not hint(im),
                              timeout=20, description="interaction resolved or reward visible")
        dismiss = close_receipt_point(receipt)
        if dismiss:
            client.click(dismiss)
            client.wait(world)
        after_frame, after = panel(client)
        counter = "wumi" if task == "wumi" else "exploration_challenges"
        b, a = before[counter], after[counter]
        verified = (before["region"] == after["region"] and b["total"] == a["total"]
                    and a["completed"] == b["completed"] + 1)
        return {"status": "verified" if verified else "unknown", "region_before": before["region"],
                "region_after": after["region"], "before": b, "after": a, "target_xy": target}, after_frame

    return ledger.submit(key, frame, act)


def explore(client, map_id, task, site_id=None, limit=None):
    from azur_kibo import sweep
    atlas = Atlas(NAV, map_id)
    if task == "rare":
        return search_lanes(client, atlas, limit)
    client.watch.atlas = atlas
    if task == "egg":
        from .eggs import gather_eggs
        return gather_eggs(client, atlas, limit)
    if task == "puzzle":
        return sweep(client, [map_id])
    ledger = Journal("world")
    candidates = sites(task, map_id)
    if site_id is not None:
        candidates = [p for p in candidates if p["id"] == f"{map_id}/{site_id}"]
        if not candidates:
            raise ValueError("Unknown site for the selected map and task")
    prefix = f"{task}/{game_day()}/" if task == "chest" else task+"/"
    tally = Counter()
    pending = []
    for site in candidates:
        state = ledger.rows.get(prefix+site["id"], {}).get("status")
        if state in ("verified", "unknown", "pending"):
            tally[state] += 1
        elif task == "challenge" and site["kind"] not in SOLVERS:
            tally["unsupported"] += 1
        else:
            pending.append(site)
    if pending:
        if not map_fit(atlas, open_map(client)):
            travel(client, atlas, (pending[0]["x"], pending[0]["y"]))
        loc, _ = position(client, atlas)
    count = 0
    interrupted = False
    while pending and (limit is None or count < limit):
        client.watch.fix(atlas, loc)
        site = min(pending, key=lambda p: math.dist(loc, (p["x"], p["y"])))
        target = site["x"], site["y"]
        nodes = [n for n in atlas.map["Teleports"] if n["ArrivalMapId"] == map_id]
        if any(math.dist((n["LandingX"], n["LandingY"]), target)+300 < math.dist(loc, target) for n in nodes):
            try:
                landed = travel(client, atlas, target)
                client.watch.fix(atlas, landed["position"])
            except WaypointUnavailable:
                field(client)
        result = visit(client, atlas, task, site, ledger, prefix+site["id"])
        tally[result["status"]] += 1
        pending.remove(site)
        count += 1
        if result["status"] == "unknown":
            interrupted = True
            break
        if pending and (limit is None or count < limit):
            loc, _ = position(client, atlas)
    return {"map": map_id, "status": "verified" if candidates and tally["verified"] == len(candidates)
            else "partial", "sites": dict(tally), "remaining": len(pending), "visited_this_run": count,
            "interrupted": interrupted, "unsupported_types": dict(Counter(p["kind"] for p in candidates
                                              if task == "challenge" and p["kind"] not in SOLVERS))}


def reach_scan_waypoint(client, atlas, site, scene, refresh):
    """Bring the player within two world metres, including an independent adventure-map fix."""
    from .patrol_area import CITY_MAP, bypass, excluded, segment_allowed
    radius = 2 * scene.atlas_size / (scene.east-scene.west)
    map_id = atlas.map["Id"]
    guard = ({"plan_guarded_route":lambda a,b: bypass(map_id,a,b),
              "segment_guard":lambda a,b: segment_allowed(map_id,a,b)}
             if map_id == CITY_MAP else {})
    for _ in range(2):
        outcome = approach(client, atlas, site, position_radius_px=radius, follow_symbol=False,
                           on_navigation_frame=refresh.observe, **guard)
        if outcome == "patrol_area_guard":
            raise RuntimeError("Waypoint approach stopped at the multiplayer city buffer")
        if outcome != "arrived":
            return outcome
        xy, _ = position(client, atlas)
        client.watch.fix(atlas, xy)
        if excluded(map_id, xy):
            raise RuntimeError("Independent waypoint fix is inside the multiplayer city buffer")
        field(client)
        if math.dist(xy, (site["x"], site["y"])) <= radius:
            return "arrived"
        # Start the correction from a fresh big-map fix after minimap drift.
    return "waypoint_position_unconfirmed"


def search_lanes(client, atlas, limit):
    from azur_flight_scan import SCENES as FLIGHT, SPACING_M, ScanRoute
    from project_paths import runtime_root
    from runner import atomic_json
    from .rare import Refresh
    from .patrol_area import CITY_MAP, eligible_node, excluded
    from .state import patrol_attempt

    root = runtime_root()
    map_id = atlas.map["Id"]
    route = ScanRoute(FLIGHT[map_id])
    path = root / "state/azur" / f"rare-route-{map_id}-{SPACING_M}m.json"
    cursor = read(path, None)
    site = route.current(cursor)
    destination = (site["x"], site["y"]) if site else None
    with patrol_attempt(root, map_id, client.watch) as (attempt, receipt):
        attempt["target"] = site
        atomic_json(receipt, attempt)
        landing = None
        client.watch.last_fix = None
        eligible = ({"allowed_node":lambda n: eligible_node(map_id,n)} if map_id == CITY_MAP else {})
        if not map_fit(atlas, open_map(client)):
            # Keep the labelled previous fix, but don't project a sighting
            # through a destination atlas before the transfer is confirmed.
            client.watch.atlas = None
            center = route.scene.atlas_size / 2
            landing = travel(client, atlas, destination or (center, center), **eligible)
            client.watch.fix(atlas, landing["position"])
        else:
            client.watch.atlas = atlas
            if map_id == CITY_MAP:
                xy, _ = position(client, atlas)
                client.watch.fix(atlas, xy)
                if excluded(map_id, xy):
                    landing = travel(client, atlas, destination or xy, **eligible)
                    client.watch.fix(atlas, landing["position"])
                    attempt["city_start_relocated"] = landing
        if landing is not None and excluded(map_id, landing["position"]):
            raise RuntimeError("Landing is inside the multiplayer city buffer")
        attempt.update(phase="formation", landing=landing)
        atomic_json(receipt, attempt)
        def record_takeoff(event):
            attempt.setdefault("takeoff", []).append(event)
            atomic_json(receipt, attempt)

        refresh = Refresh(client, atlas, landing=landing, destination=destination,
                          record_takeoff=record_takeoff)
        try:
            loc, _ = position(client, atlas)
            if excluded(map_id, loc):
                raise RuntimeError("Current patrol start is inside the multiplayer city buffer")
            client.watch.fix(atlas, loc)
            entry_fix = client.watch.last_fix
            if site is None:
                if cursor is not None:
                    archive = path.with_name(f"{path.stem}-pass-{cursor['pass']}.json")
                    if not archive.exists():
                        atomic_json(archive, cursor)
                cursor = route.start(loc, (cursor or {}).get("pass", 0)+1)
                atomic_json(path, cursor)
                site = route.current(cursor)
            while site is not None and (limit is None or attempt["attempted"] < limit):
                if excluded(map_id, (site["x"],site["y"])):
                    route.advance(cursor, site, "excluded_multiplayer_city")
                    atomic_json(path, cursor)
                    attempt["excluded_waypoints"] = attempt.get("excluded_waypoints", 0)+1
                    site = route.current(cursor)
                    continue
                attempt.update(phase="approach", target=site, entry_fix=entry_fix, last_fix=client.watch.last_fix,
                               confirmed_switches=refresh.confirmed_switches)
                atomic_json(receipt, attempt)
                result = reach_scan_waypoint(client, atlas, site, route.scene, refresh)
                route.advance(cursor, site, result)
                if result == "arrived":
                    cursor["last_verified"] = {"id": site["id"], "fix": client.watch.last_fix}
                # Do not advance on STOP, sightings, unresolved input or an exception.
                atomic_json(path, cursor)
                attempt["attempted"] += 1
                attempt["verified"] += int(result == "arrived")
                attempt["last_outcome"] = {"id": site["id"], "result": result}
                site = route.current(cursor)
            state = "route_traversed" if site is None and not cursor["gaps"] else "partial"
            attempt.update(status=state, phase="finished", next_waypoint=site)
            return {"status": state, "lane_spacing_m": SPACING_M, "cursor": cursor,
                    "waypoints_this_run": attempt["attempted"], "verified_waypoints_this_run": attempt["verified"],
                    "excluded_waypoints_this_run": attempt.get("excluded_waypoints", 0),
                    "confirmed_switches": refresh.confirmed_switches, "entry_fix": entry_fix,
                    "last_fix": client.watch.last_fix, "receipt": str(receipt)}
        finally:
            attempt["confirmed_switches"] = refresh.confirmed_switches
