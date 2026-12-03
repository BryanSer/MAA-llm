"""Offline route selection and verified coverage for the Azur flight controller."""

from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import groupby
import json
import math
from pathlib import Path

from azur_flight_scan import SCENES, SPACING_M, lanes
from azur_map import MARKERS, NAV


SAMPLE_M = 5
SECTOR_M = 150
SAMPLES_PER_SECTOR = SECTOR_M // SAMPLE_M
GEOMETRY_FAILURES = {
    "forward_input_without_map_displacement",
    "position_fixes_show_no_advance_toward_waypoint",
    "reverse_climb_forward_probe_did_not_advance",
}
GROUND_PROOFS = {"verified_clearance_walk", "verified_teleport", "nearby_world_marker_stable"}


def projection(point, start, end):
    """Distance and fractional position on the finite connector, in the caller's units."""
    dx, dy = end[0] - start[0], end[1] - start[1]
    length2 = dx*dx + dy*dy
    if not length2:
        return math.dist(point, start), 0.0
    t = min(1.0, max(0.0, ((point[0]-start[0])*dx + (point[1]-start[1])*dy) / length2))
    return math.hypot(point[0]-start[0]-t*dx, point[1]-start[1]-t*dy), t


def valid_height(reset):
    return (reset.get("mode_after") == "flying"
            and reset.get("landing_basis") != "timed_on_foot_unverified"
            and (reset.get("still_pairs", 0) >= 3 or reset.get("landing_basis") in GROUND_PROOFS))


@dataclass(frozen=True)
class Entry:
    node: str | None
    point: tuple[float, float]
    landing: tuple[float, float]
    verified_node: bool
    distance: float
    cost: float
    obstacles: int
    failed_jobs: tuple[str, ...]

    @property
    def risk(self):
        # A zero-gain job on its own does not establish a repeatedly failed corridor.
        return (len(self.failed_jobs) >= 2, self.obstacles)

    def evidence(self):
        return {
            "node": self.node, "previously_verified": self.verified_node, "entry_m": self.point,
            "landing_m": self.landing, "connector_m": round(self.distance, 2),
            "measured_obstructions": self.obstacles, "zero_gain_jobs": self.failed_jobs,
        }


class FlightRegion:
    def __init__(self, key, catalog, markers):
        scene = SCENES[key]
        self.key = key
        self.width = scene.east - scene.west
        self.scale = scene.atlas_size / self.width
        self.columns = sorted(scene.atlas_xy(*line[0])[0] / self.scale for line in lanes(scene))
        self.rows = [i*SAMPLE_M + SAMPLE_M/2 for i in range(math.ceil(self.width/SAMPLE_M))]
        self.seen = set()
        self.catalog_nodes = {n["Name"]: self.metres((n["LandingX"], n["LandingY"]))
                              for n in catalog["Teleports"] if n["ArrivalMapId"] == key}
        self.confirmed_nodes = {}
        self.unavailable_nodes = set()
        self.unresolved_views = {}
        self.blocked = set()
        self.failed_approaches = defaultdict(dict)
        self.habitat_blocks = set()
        for item in markers:
            if (item["t"], item["sub"]) == (5, 3):
                x, y = self.metres((item["x"], item["y"]))
                self.habitat_blocks.add((int(x // SECTOR_M), int(y // SECTOR_M)))

    def metres(self, xy):
        return xy[0]/self.scale, xy[1]/self.scale

    def pixels(self, xy):
        return [round(xy[0]*self.scale, 3), round(xy[1]*self.scale, 3)]

    @property
    def total(self):
        return len(self.columns) * len(self.rows)

    def learn(self, receipt, gain=None):
        if receipt.get("map") != self.key:
            return
        transfer = receipt.get("verified_transfer") or {}
        node = transfer.get("node")
        if node in self.catalog_nodes and len(transfer.get("position", ())) == 2:
            self.confirmed_nodes[node] = self.metres(transfer["position"])
            self.unavailable_nodes.discard(node)
            self.unresolved_views.pop(node, None)
        missing = receipt.get("unavailable_node_at_selection")
        if missing in self.catalog_nodes:
            origin = receipt.get("selection_from_px")
            if origin is not None and receipt.get("selection_from_map") == self.key:
                self.unresolved_views[missing] = self.metres(origin)
            elif missing not in self.confirmed_nodes:
                self.unavailable_nodes.add(missing)
        # A five-failure handoff may contain events from several sorties. Attribute
        # only this actual job's measurements to its own verified landing.
        local = [self.metres(e["at_px"]) for e in receipt.get("failure_events", ())
                 if e["reason"] in GEOMETRY_FAILURES]
        local.extend(self.metres(s["at_px"]) for s in receipt.get("stalls", ()) if s.get("stalled"))
        global_points = [self.metres(e["position"]) for e in (receipt.get("skip_after_five") or {}).get("events", ())
                         if e["reason"] in GEOMETRY_FAILURES]
        self.blocked.update(local + global_points)
        if node in self.confirmed_nodes and gain == 0 and receipt.get("job_id") and local:
            landing = self.metres(transfer["position"])
            points = {p for p in local if math.dist(p, landing) >= SAMPLE_M}
            if points:
                self.failed_approaches[node][receipt["job_id"]] = (landing, points)

    def audit(self, receipt):
        """Add unique registered lane-centre samples. A gap never becomes a drawn line."""
        if receipt.get("map") != self.key:
            return 0
        heights = receipt.get("height_resets", ())
        resets = [r["at_s"] for r in heights]
        eligible = [valid_height(r) for r in heights]
        switches = sorted(s["confirmed_s"] for s in receipt.get("switches", ())
                          if 0 <= s.get("confirmed_s", -100)-s["t"] <= 2)
        if not switches or not resets:
            return 0
        excluded = receipt.get("uncredited_intervals", ())
        poses = receipt.get("positions", ())
        before = len(self.seen)
        for a, b in zip(poses, poses[1:]):
            t, end = a[0], b[0]
            dt = end - t
            h = bisect_right(resets, t) - 1
            n = bisect_right(switches, t + 2.4) - 1
            if (not 0 < dt <= 1.5 or h < 0 or not eligible[h] or end-resets[h] > 21.5
                    or bisect_right(resets, end)-1 != h or n < 0 or switches[n] < end-2.4):
                continue
            if any(t < interval.get("end_s", math.inf) and end > interval["start_s"] for interval in excluded):
                continue
            p, q = self.metres(a[1:3]), self.metres(b[1:3])
            if math.dist(p, q) > 18*dt + 3:
                continue
            ci = range(bisect_left(self.columns, min(p[0], q[0])-SAMPLE_M),
                       bisect_right(self.columns, max(p[0], q[0])+SAMPLE_M))
            ri = range(bisect_left(self.rows, min(p[1], q[1])-SAMPLE_M),
                       bisect_right(self.rows, max(p[1], q[1])+SAMPLE_M))
            for col in ci:
                for row in ri:
                    if projection((self.columns[col], self.rows[row]), p, q)[0] <= SAMPLE_M:
                        self.seen.add((col, row))
        return len(self.seen)-before

    def intervals(self, col, row):
        result = []
        for iy in range(row, min(len(self.rows), row+SAMPLES_PER_SECTOR)):
            if (col, iy) in self.seen:
                continue
            lo = self.rows[iy]-SAMPLE_M/2
            hi = min(self.width, lo+SAMPLE_M)
            if result and result[-1][1] == lo:
                result[-1] = result[-1][0], hi
            else:
                result.append((lo, hi))
        return result

    def sectors(self, deferred):
        # Sector IDs are physical 150 m bins, including when the lane spacing
        # does not divide 150. Habitat markers use these same bins.
        for sector_x, indices in groupby(range(len(self.columns)), key=lambda i: int(self.columns[i] // SECTOR_M)):
            cols = tuple(indices)
            for row in range(0, len(self.rows), SAMPLES_PER_SECTOR):
                block = sector_x, row//SAMPLES_PER_SECTOR
                available = {}
                for i in cols:
                    if f"{self.key}/{i+1}/{block[1]}" in deferred:
                        continue
                    portions = self.intervals(i, row)
                    if portions:
                        available[i] = portions
                if available:
                    yield f"{self.key}-{block[0]}-{block[1]}", block, available

    def entry(self, col, intervals, departure, transfer, excluded=None):
        """Compare both ends and the closest projection on each missing lane interval."""
        sources = []
        if departure is not None and transfer is not True:
            sources.append((None, departure, True))
        if transfer is not False:
            for name, position in (self.catalog_nodes | self.confirmed_nodes).items():
                if name == excluded or name in self.unavailable_nodes:
                    continue
                last_view = self.unresolved_views.get(name)
                if last_view is not None and departure is not None and math.dist(last_view, departure) < SPACING_M:
                    continue
                sources.append((name, position, name in self.confirmed_nodes))
        best = None
        for name, start, verified in sources:
            for low, high in intervals:
                options = dict.fromkeys((max(low, min(start[1], high)), low, high))
                for y in options:
                    end = self.columns[col], y
                    distance = math.dist(start, end)
                    conflicts = sum(0 < t < 1 and clearance < 12 for clearance, t in
                                    (projection(obstacle, start, end) for obstacle in self.blocked))
                    rejected = []
                    for job, (old_start, points) in self.failed_approaches.get(name, {}).items():
                        # Compare bearings from the actual landing, not the name
                        # of a node alone. Short entries before a wall remain usable.
                        for point in points:
                            depth = math.dist(point, old_start)
                            if not distance or depth > distance + SAMPLE_M:
                                continue
                            dot = ((point[0]-old_start[0])*(end[0]-start[0]) +
                                   (point[1]-old_start[1])*(end[1]-start[1]))
                            if dot >= math.cos(math.radians(22.5)) * depth * distance:
                                rejected.append(job)
                                break
                    cost = distance + (0 if verified else SPACING_M)
                    if name is not None and transfer is None and departure is not None:
                        cost += 160  # Existing local-flight preference, in equivalent metres.
                    result = Entry(name, end, start, verified, distance, cost, conflicts, tuple(sorted(rejected)))
                    rank = (*result.risk, cost, len(rejected))
                    if best is None or rank < best[0]:
                        best = rank, result
        return best[1] if best else None

    def route(self, available, first, entry):
        columns = sorted(available)
        near_left = first-columns[0] < columns[-1]-first
        left = [i for i in reversed(columns) if i < first]
        right = [i for i in columns if i > first]
        order = [first] + (left+right if near_left else right+left)
        route = [self.pixels(entry)]
        y = entry[1]
        for col in order:
            intervals = available[col]
            ascending = abs(y-intervals[0][0]) <= abs(y-intervals[-1][1])
            for low, high in (intervals if ascending else reversed(intervals)):
                for target_y in ((low, high) if ascending else (high, low)):
                    point = self.pixels((self.columns[col], target_y))
                    if point != route[-1]:
                        route.append(point)
                    y = target_y
        return route


def choose_job(regions, state):
    """Produce a plan without mutating campaign state or sending any input."""
    current = state["current"]
    current_pos = regions[current].metres(state["position"])
    forced = state.get("next_lane")
    deferred = state.get("deferred_lanes", {})
    sectors = [(r, sid, block, lines) for r in regions.values() for sid, block, lines in r.sectors(deferred)]
    if not sectors:
        return None
    force_col = None
    if forced:
        possible = {col for reg, _, _, lines in sectors if reg.key == forced["map"] for col in lines}
        if possible:
            desired = forced["lane"]-1
            force_col = min(possible, key=lambda c: (abs(c-desired), (c-desired)*forced.get("direction", 1)<0))
            sectors = [s for s in sectors if s[0].key == forced["map"] and force_col in s[3]]
    transfer_required = (bool(forced.get("transfer")) if force_col is not None else
                         True if state.get("escape_via_node") else None)
    # Untouched habitat blocks take the first pass. Survey remaining blocks
    # when no fresh habitat remains; a failed block stays eligible for recovery.
    def tier(s):
        reg, sid, block, _ = s
        attempts = state.get("attempts", {}).get(sid, ())
        return (bool(attempts), block not in reg.habitat_blocks, len(attempts))

    if force_col is None:
        sectors.sort(key=tier)
    last = state.get("events", [])
    balance = bool(last and last[-1]["phase"] == "section_finished" and force_col is None)
    least = min(regions, key=lambda k: len(regions[k].seen)/regions[k].total) if balance else None
    best = None
    first_reachable_tier = None
    for sector in sectors:
        if force_col is None and first_reachable_tier is not None and tier(sector)!=first_reachable_tier:
            break
        reg, sid, block, lines = sector
        depart = current_pos if reg.key == current else None
        for col in ([force_col] if force_col is not None else lines):
            entry = reg.entry(col, lines[col], depart, True if depart is None else transfer_required,
                              forced.get("exclude_node") if forced else None)
            if entry is None:
                continue
            rank = (*entry.risk, block not in reg.habitat_blocks,
                    balance and reg.key != least, entry.cost + (300 if depart is None else 0),
                    len(entry.failed_jobs), sid, col)
            if best is None or rank < best[0]:
                best = rank, reg, sid, block, lines, col, entry
                first_reachable_tier = tier(sector)
    if best is None:
        return None
    _, reg, sid, block, lines, col, entry = best
    result = {
        "map": reg.key, "sector": sid, "entry_lane": col+1, "habitat": block in reg.habitat_blocks,
        "targets": reg.route({col: lines[col]} if force_col is not None else lines, col, entry.point),
        "transfer": entry.node is not None, "start_detour": True, "ingress": entry.evidence(),
        "selection_from_px": list(state["position"]), "selection_from_map": current,
    }
    if entry.node is not None:
        result["preferred_node"] = entry.node
    if force_col is not None:
        result["dispatch"] = dict(forced, lane=col+1)
        if forced.get("exclude_node"):
            result["exclude_node"] = forced["exclude_node"]
        if not forced["transfer"]:
            result["start_detour"] = False
    return result


def load_regions(catalog_path=NAV/"maps.json", marker_dir=MARKERS):
    maps = json.loads(Path(catalog_path).read_text("utf-8-sig"))["Maps"]
    return {m["Id"]: FlightRegion(m["Id"], m, json.loads(
        (Path(marker_dir)/f"markers_{m['Id'][:3]}.json").read_text("utf-8-sig")))
            for m in maps if m["Id"] in ("100000", "101000")}


def restore_evidence(regions, root, state):
    gains = {e.get("job_id"): e.get("gain") for e in state.get("events", ())}
    for path in sorted(Path(root).glob("sortie-*/receipt.json")):
        receipt = json.loads(path.read_text("utf8"))
        for reg in regions.values():
            reg.learn(receipt, gains.get(receipt.get("job_id")))
        if receipt.get("map") in regions:
            regions[receipt["map"]].audit(receipt)


def receipt_period(path, record):
    if "started_at" in record and "finished_at" in record:
        return record["started_at"], record["finished_at"], "recorded"
    # Legacy receipts were created in Beijing time and atomically written at finish.
    stamp = Path(path).parent.name.removeprefix("sortie-")
    try:
        fmt = "%Y%m%d-%H%M%S-%f" if stamp.count("-") == 2 else "%Y%m%d-%H%M%S"
        start = datetime.strptime(stamp, fmt).replace(tzinfo=timezone(timedelta(hours=8))).timestamp()
    except ValueError:
        return None
    end = Path(path).stat().st_mtime
    return (start, end, "legacy_file_time") if end >= start else None


def productivity(events):
    """A ten-minute rate uses wall time including transit, calibration and inter-job gaps."""
    count = len(events)
    gain = sum(e["gain"] for e in events)
    periods = []
    nodes = {}
    for event in events:
        path = Path(event["receipt"])
        receipt = json.loads(path.read_text("utf8"))
        period = receipt_period(path, receipt)
        if period:
            periods.append(period)
        node = (receipt.get("verified_transfer") or {}).get("node")
        if node:
            item = nodes.setdefault(node, {"landings": 0, "zero_gain": 0, "new_samples": 0})
            item["landings"] += 1
            item["zero_gain"] += int(event["gain"] == 0)
            item["new_samples"] += event["gain"]
    span = max(p[1] for p in periods)-min(p[0] for p in periods) if count and len(periods)==count else None
    return {"jobs": count, "new_samples": gain, "zero_gain_jobs": sum(e["gain"] == 0 for e in events),
            "wall_seconds": round(span, 2) if span is not None else None,
            "new_samples_per_10min": round(600*gain/span, 2) if span and span > 0 else None,
            "legacy_file_periods": sum(p[2]=="legacy_file_time" for p in periods), "nodes": nodes}


def retrospective(regions, root, state):
    """Compare decisions on a recorded target lane, before learning its outcome."""
    events = {e["job_id"]: e for e in state.get("events", ())}
    comparisons = []
    for path in sorted(Path(root).glob("sortie-*/receipt.json")):
        record = json.loads(path.read_text("utf8"))
        event = events.get(record.get("job_id"))
        region = regions.get(record.get("map"))
        transfer = record.get("verified_transfer") or {}
        # The lane is the subject of the comparison, never an input to learning
        # the outcome. Private legacy jobs did not preserve an explicit lane field.
        on_lane = []
        if region and event and transfer.get("node") and record.get("targets"):
            for target in record["targets"]:
                p = region.metres(target)
                col = min(range(len(region.columns)), key=lambda i: abs(region.columns[i]-p[0]))
                if abs(region.columns[col]-p[0]) < 0.02:
                    on_lane.append((col,p))
        if on_lane:
            col, target = on_lane[0]
            row = int(event["sector"].split("-")[-1])*SAMPLES_PER_SECTOR
            entry = region.entry(col, region.intervals(col,row), None, True)
            if entry:
                comparisons.append({"job_id": event["job_id"], "map": region.key, "lane": col+1,
                                    "original_node": transfer["node"], "original_entry_m": target,
                                    "original_connector_m": round(math.dist(region.metres(transfer["position"]),target),2),
                                    "original_gain": event["gain"], "proposed": entry.evidence(),
                                    "changed": (entry.node!=transfer["node"] or math.dist(entry.point,target)>2.5)})
        for reg in regions.values():
            reg.learn(record, event["gain"] if event else None)
        if region:
            region.audit(record)
    return comparisons


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--receipts", required=True, type=Path)
    cli.add_argument("--state", required=True, type=Path)
    cli.add_argument("--compare", action="store_true", help="replay historical entries in time order")
    cli.add_argument("--report", type=Path, help="write the complete offline report")
    args = cli.parse_args(argv)
    state = json.loads(args.state.read_text("utf8"))
    regions = load_regions()
    if args.compare:
        comparisons = retrospective(regions,args.receipts,state)
    else:
        restore_evidence(regions, args.receipts, state)
    result = {"input_sent": False, "job": choose_job(regions, state),
              "verified_samples": {k: len(r.seen) for k, r in regions.items()},
              "habitat_blocks": {k:len(r.habitat_blocks) for k,r in regions.items()}}
    if args.compare:
        result.update(baseline=productivity(state["events"]), comparisons=comparisons)
    if args.report:
        args.report.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps({k:v for k,v in result.items() if k!="comparisons"},ensure_ascii=False,indent=2))


if __name__ == "__main__":
    main()
