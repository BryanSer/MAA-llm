"""Measure a fixed-camera vertical probe on terrain on both sides of the rider."""

import math
import random
import time
from statistics import median


class LandingSites:
    """Remember verified clearances and size refusals in metres on one map."""

    def __init__(self):
        self.cramped = set()
        self.clear = set()

    def remember(self, point, clear):
        point = tuple(point)
        add, remove = (self.clear,self.cramped) if clear else (self.cramped,self.clear)
        remove.difference_update(p for p in tuple(remove) if math.dist(point,p) <= 3)
        add.add(point)

    def observe_receipt(self, receipt, scale):
        observations = []
        for failure in receipt.get("failure_events", ()):
            if "体型过大" in failure["reason"]:
                observations.append((failure["t"], failure["at_px"], False))
        for reset in receipt.get("height_resets", ()):
            if (reset.get("mode_after") == "flying" and reset.get("still_pairs",0) >= 3
                    and reset.get("remount_requests") == 1 and not reset.get("clearance_walks")):
                observations.append((reset["at_s"],reset["at_px"],True))
        for _, xy, clear in sorted(observations, key=lambda o:o[0]):
            self.remember((xy[0]/scale,xy[1]/scale), clear)

    def alternative(self, position, goal, recently_flown, spacing=30):
        """One bounded diversion per reset. Return the evidence type with the location."""
        if not any(math.dist(position,p) <= spacing/4 for p in self.cramped):
            return None
        candidates = []
        for source, points in (("verified_open_site",self.clear),("recent_flight_fix",recently_flown)):
            for p in points:
                distance = math.dist(position,p)
                if distance < spacing/4 or distance > spacing:
                    continue
                if any(math.dist(p,bad) <= spacing/4 for bad in self.cramped):
                    continue
                candidates.append((source != "verified_open_site",
                                   distance+math.dist(p,goal),distance,tuple(p),source))
        if not candidates:
            return None
        _,_,distance,point,source = min(candidates)
        return {"point_m": point, "basis": source, "distance_m": round(distance,2)}


class FlightDisplacement:
    """Check actual registered movement over time spent issuing forward input."""

    def __init__(self, minimum_input_s=2.0, minimum_motion_m=1.5):
        self.minimum_input_s = minimum_input_s
        self.minimum_motion_m = minimum_motion_m
        self.origin = None

    def reset(self):
        self.origin = None

    def observe(self, position_m, forward_seconds):
        if self.origin is None:
            self.origin = tuple(position_m)
            self.started = forward_seconds
            self.maximum = 0.0
            self.samples = 0
        self.samples += 1
        self.maximum = max(self.maximum, math.dist(self.origin, position_m))
        elapsed = forward_seconds - self.started
        if elapsed < self.minimum_input_s or self.samples < 3:
            return None
        result = {"forward_input_s": round(elapsed, 2), "fixes": self.samples,
                  "maximum_displacement_m": round(self.maximum, 2),
                  "stalled": self.maximum < self.minimum_motion_m}
        self.reset()
        return result


def terrain_response(before, after):
    import cv2
    import numpy as np

    if before.size != after.size:
        return None
    a = np.asarray(before.convert("L"))
    b = np.asarray(after.convert("L"))
    h, w = a.shape
    results = []
    for x0, x1 in ((0.20, 0.40), (0.63, 0.81)):
        mask = np.zeros_like(a)
        mask[round(h * 0.51):round(h * 0.87), round(w * x0):round(w * x1)] = 255
        points = cv2.goodFeaturesToTrack(a, 100, 0.015, 6, mask=mask)
        if points is None or len(points) < 10:
            return None
        forward, ok, _ = cv2.calcOpticalFlowPyrLK(a, b, points, None)
        if forward is None:
            return None
        back, ok_back, _ = cv2.calcOpticalFlowPyrLK(b, a, forward, None)
        if back is None:
            return None
        valid = (ok.ravel() & ok_back.ravel()).astype(bool)
        valid &= np.linalg.norm((back - points).reshape(-1, 2), axis=1) < 1.1
        src, dst = points[valid].reshape(-1, 2), forward[valid].reshape(-1, 2)
        if len(src) < 10:
            return None
        transform, inliers = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=1.8)
        if transform is None:
            return None
        keep = inliers.ravel().astype(bool)
        if keep.sum() < 10 or keep.mean() < 0.50:
            return None
        span = np.ptp(src[keep], axis=0)
        if span[0] < w * 0.045 or span[1] < h * 0.08:
            return None
        turn = math.degrees(math.atan2(transform[1, 0], transform[0, 0]))
        if abs(turn) > 4:
            return None
        results.append({
            "scale": round(math.hypot(transform[0, 0], transform[1, 0]), 4),
            "motion_px": round(float(np.median(np.linalg.norm(dst[keep] - src[keep], axis=1))), 2),
            "inliers": int(keep.sum()),
        })
    return {"bands": results, "scale": median(r["scale"] for r in results),
            "motion_px": median(r["motion_px"] for r in results)}


def settled(response):
    return response is not None and all(
        b["motion_px"] < 1.1 and abs(b["scale"] - 1) < 0.007 for b in response["bands"]
    )


def stationary_terrain_patches(before, after):
    """Look for textured, immobile patches among animated plants, away from the rider and HUD."""
    import cv2
    import numpy as np

    if before.size != after.size:
        return False
    a, b = (np.asarray(im.convert("L")) for im in (before, after))
    h, w = a.shape
    side = max(16, round(h * 0.05))
    stride = max(12, round(side * 5 / 6))
    for left, right in ((0.19, 0.41), (0.64, 0.84)):
        stable_rows = set()
        stable_columns = set()
        for y in range(round(0.40*h), round(0.90*h)-side, stride):
            for x in range(round(left*w), round(right*w)-side, stride):
                p = a[y:y+side, x:x+side]
                q = b[y:y+side, x:x+side]
                if p.std() < 3 or q.std() < 3:
                    continue
                signed = p.astype(np.int16)
                # Compare actual change with a four-pixel displacement of this
                # patch itself. Smooth walls can have low contrast but stable,
                # distinguishable edges; a flat, unmeasurable region supplies no proof.
                shift_signal = min(np.abs(signed[:, 4:]-signed[:, :-4]).mean(),
                                   np.abs(signed[4:, :]-signed[:-4, :]).mean())
                if shift_signal >= 1 and np.mean(np.abs(signed-q)) <= min(3.5, 0.30 * shift_signal) and \
                        cv2.matchTemplate(p, q, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.98:
                    stable_rows.add(y)
                    stable_columns.add(x)
        if len(stable_rows) < 2 or len(stable_columns) < 2:
            return False
    return True


def move_for_mount_clearance(read_frame, read_mode, set_motion, direction, seconds,
                             ground_position_m=None):
    if direction not in ("w", "a", "s", "d") or not 0 < seconds <= 3:
        raise ValueError("Expected a short ground step in a movement direction")
    first = read_frame()
    if read_mode(first) != "on_foot":
        raise RuntimeError("Ground mode not verified before clearance step")
    start = ground_position_m(first) if ground_position_m else None
    end = time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            read_frame()
            set_motion(direction)
    finally:
        set_motion(None)
    end = time.monotonic() + 0.65
    while time.monotonic() < end:
        frame = read_frame()
    if read_mode(frame) != "on_foot":
        raise RuntimeError("Movement stopped; ground mode not verified")
    finish = ground_position_m(frame) if ground_position_m else None
    return None if start is None or finish is None else round(math.dist(start, finish), 2)


def back_away_and_climb(read_frame, read_mode, set_motion, locate, pixels_per_metre,
                        climb_seconds=0.8):
    """Brake, reverse, and lift in verified flight; return measured horizontal displacement."""
    set_motion(None)
    initial = read_frame()
    if read_mode(initial) != "flying":
        raise RuntimeError("Flight not verified for obstacle recovery")
    origin = locate(initial)
    if origin is None:
        raise RuntimeError("No position fix before reversing")

    def pulse(key, seconds):
        deadline = time.monotonic() + seconds
        try:
            while time.monotonic() < deadline:
                read_frame()
                set_motion(key)
        finally:
            set_motion(None)
        deadline = time.monotonic() + 0.45
        while time.monotonic() < deadline:
            frame = read_frame()
        return frame

    backed = pulse("s", 1.15)
    reverse_fix = locate(backed)
    raised = pulse("space", climb_seconds)
    final_fix = locate(raised)
    if final_fix is None or read_mode(raised) != "flying":
        raise RuntimeError("No verified mounted position after obstacle recovery")
    return {
        "before_px": list(map(float, origin)),
        "after_px": list(map(float, final_fix)),
        "reverse_m": None if reverse_fix is None else round(math.dist(origin, reverse_fix) / pixels_per_metre, 2),
        "net_m": round(math.dist(origin, final_fix) / pixels_per_metre, 2),
        "lift_command_s": climb_seconds,
        "lift_terrain_response": terrain_response(backed, raised),
    }


def reset_near_surface(client, read_frame, read_mode, set_motion, lift_seconds=0.38,
                       read_mount_notice=None, on_failure=None, known_ground=None,
                       read_ground_markers=None, allow_timed_remount=False, ground_position_m=None):
    """Rebase flight on a locally observed landing. read_frame checks for sightings."""
    start = read_frame()
    initial_mode = read_mode(start)
    if initial_mode == "flying":
        client.key("t")
    elif initial_mode != "on_foot":
        raise RuntimeError("Cannot toggle mount from an unknown mode")
    began = time.monotonic()
    previous = None
    reference = None
    reference_at = began
    still = 0
    mode = None
    last_mode = last_sample = began
    landing_basis = "stable_terrain"
    marker_anchor = None
    marker_at = last_marker = began
    ground_reads = 0
    while time.monotonic() - began < 30:
        if initial_mode == "on_foot" and known_ground in ("verified_clearance_walk", "verified_teleport"):
            landing_basis = known_ground
            break
        frame = read_frame()
        now = time.monotonic()
        if now - last_mode >= 1.0:
            mode = read_mode(frame)
            ground_reads = ground_reads + 1 if mode == "on_foot" else 0
            last_mode = now
        if now - last_sample < 0.35:
            continue
        response = terrain_response(previous, frame) if previous is not None else None
        stable = settled(response)
        if mode == "on_foot" and reference is not None and now - reference_at >= 1.2:
            stable = stable or stationary_terrain_patches(reference, frame)
        if reference is None or now - reference_at >= 2.8:
            reference, reference_at = frame, now
        still = still + 1 if mode == "on_foot" and stable else 0
        previous, last_sample = frame, now
        if still >= 3 and now - began >= 1.8 and read_mode(frame) == "on_foot":
            break
        if read_ground_markers and mode == "on_foot" and now-began >= 5 and now-last_marker >= 1.6:
            marks = read_ground_markers(frame)
            last_marker = now
            if marker_anchor is not None and now-marker_at >= 1.6:
                matched = any(m == n and math.dist(p, q) <= 1.5
                              for m, p in marker_anchor for n, q in marks)
                if matched and read_mode(read_frame()) == "on_foot":
                    landing_basis = "nearby_world_marker_stable"
                    break
            marker_anchor, marker_at = marks, now
        if (allow_timed_remount and now - began >= 12 and ground_reads >= 5
                and read_mode(read_frame()) == "on_foot"):
            # Permit another mounted observation after the natural fall. This
            # interval is explicitly excluded from verified low-altitude coverage.
            if on_failure and initial_mode == "flying":
                on_failure("landing_not_verified_after_natural_fall")
            landing_basis = "timed_on_foot_unverified"
            break
    else:
        if on_failure and initial_mode == "flying":
            on_failure("landing_not_verified")
        raise RuntimeError("Landing unresolved; movement remains released")
    landed = time.monotonic()
    mounted = False
    requests = 0
    relocations = []
    directions = ["w", "a", "s", "d"]
    random.shuffle(directions)
    unconfirmed = 0
    while True:
        client.key("t")
        requests += 1
        sent = time.monotonic()
        deadline = sent + 9
        notice_frame = None
        notice = None
        on_foot_pairs = 0
        while time.monotonic() < deadline:
            frame = read_frame()
            if read_mount_notice and time.monotonic() - sent < 0.55:
                continue
            if read_mount_notice and notice_frame is None and time.monotonic() - sent >= 0.55:
                notice_frame = frame
            if notice_frame is not None and notice is None:
                notice = read_mount_notice(notice_frame) or ""
                if notice and read_mode(read_frame()) == "on_foot":
                    break
            if time.monotonic() - last_mode < 0.5:
                continue
            last_mode = time.monotonic()
            mode = read_mode(frame)
            if mode == "flying":
                mounted = True
                break
            on_foot_pairs = on_foot_pairs + 1 if mode == "on_foot" else 0
        if mounted:
            break
        if notice and read_mode(read_frame()) == "on_foot":
            if on_failure:
                on_failure(notice)
            while directions:
                direction = directions.pop()
                seconds = random.uniform(2.1, 3.0)
                moved = move_for_mount_clearance(read_frame, read_mode, set_motion,
                                                 direction, seconds, ground_position_m)
                relocations.append({"direction": direction, "seconds": round(seconds, 2),
                                    "actual_displacement_m": moved, "notice": notice})
                if moved is None or moved >= 1:
                    break
                if on_failure:
                    on_failure("clearance_step_without_position_change")
            else:
                raise RuntimeError("Mount lacks clearance after trying all four directions")
            continue
        unconfirmed += 1
        if on_failure:
            on_failure("remount_not_verified")
        if unconfirmed >= 2 or on_foot_pairs < 2 or read_mode(read_frame()) != "on_foot":
            break
    if not mounted:
        raise RuntimeError("Remount unconfirmed; no lift sent")
    try:
        end = time.monotonic() + lift_seconds
        while time.monotonic() < end:
            set_motion("space")
            read_frame()
    finally:
        set_motion(None)
    final = read_frame()
    if read_mode(final) != "flying":
        raise RuntimeError("Flight controls lost after short lift")
    return {"initial_mode": initial_mode, "landing_seconds": round(landed - began, 2),
            "landing_basis": landing_basis, "still_pairs": still,
            "remount_requests": requests, "clearance_walks": relocations,
            "lift_command_s": lift_seconds, "mode_after": "flying"}
