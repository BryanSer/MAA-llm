"""Evaluate locally labelled Kibo clips, preserving event timing and source provenance."""

import argparse
from collections import defaultdict
import json
import math
from pathlib import Path
from statistics import median
from time import perf_counter

from azur_flight_scan import FlightIcons


def matches(hit, bounds, size):
    if hit is None:
        return False
    if bounds is None:
        return True
    x, y, right, bottom = hit["bbox"]
    cx, cy = (x+right)/(2*size[0]), (y+bottom)/(2*size[1])
    return bounds[0] <= cx <= bounds[2] and bounds[1] <= cy <= bounds[3]


def video_frames(path, start, end, hz):
    import cv2

    video = cv2.VideoCapture(str(path))
    try:
        fps = video.get(cv2.CAP_PROP_FPS)
        if not video.isOpened() or not math.isfinite(fps) or fps <= 0:
            raise ValueError(f"Cannot read video timebase: {path.name}")
        video.set(cv2.CAP_PROP_POS_MSEC, start*1000)
        due = start
        while video.grab():
            t = video.get(cv2.CAP_PROP_POS_MSEC)/1000
            if t <= 0:
                t = (video.get(cv2.CAP_PROP_POS_FRAMES)-1)/fps
            if t >= end:
                break
            if t+1e-7 < due:
                continue
            ok, frame = video.retrieve()
            if not ok:
                raise ValueError(f"Cannot decode {path.name} at {t:.3f} s")
            yield t, cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            due = start + (math.floor((t-start)*hz + 1e-6)+1)/hz
    finally:
        video.release()


def samples(item, root, window, hz):
    import numpy as np
    from PIL import Image

    if "video" in item:
        yield from video_frames(root/item["video"], window["start"], window["end"], hz)
        return
    if "image" in item:
        with Image.open(root/item["image"]) as image:
            yield window["start"], np.asarray(image.convert("RGB"))
        return
    last = -math.inf
    for shot in item["frames"]:
        t = shot["t"]
        if not math.isfinite(t) or t <= last:
            raise ValueError("Frame timestamps must be strictly increasing")
        last = t
        if window["start"] <= t < window["end"]:
            with Image.open(root/shot["path"]) as image:
                yield t, np.asarray(image.convert("RGB"))


def score_window(window, observations, hz, still):
    label = window["label"]
    first = None
    episodes = 0
    previous_hit = False
    previous_t = None
    seconds = 0.0
    count = 0
    for t, hit in observations:
        if previous_t is not None:
            seconds += min(t-previous_t, 1/hz)
        if hit:
            if first is None:
                first = t
            if not previous_hit or (previous_t is not None and t-previous_t > 2/hz):
                episodes += 1
        previous_hit, previous_t = hit, t
        count += 1
    if count and not still:
        seconds += min(1/hz, window["end"]-previous_t)
    return {
        "label": label, "frames": count, "observed_s": 0 if still else round(seconds, 5),
        "hit": first is not None, "first_hit_s": first,
        "delay_ms": (round((first-window["start"])*1000, 2)
                     if first is not None and label=="present" and not still else None),
        "false_alerts": episodes if label=="absent" else 0,
    }


def evaluate(manifest, detector, hz=10):
    if not math.isfinite(hz) or hz <= 0:
        raise ValueError("Sampling frequency must be positive")
    manifest = Path(manifest)
    data = json.loads(manifest.read_text("utf-8-sig"))
    results = []
    timings = defaultdict(list)
    excluded = defaultdict(lambda: {"menu":0,"unconfirmed":0})
    for item in data["sources"]:
        if sum(k in item for k in ("image","video","frames")) != 1:
            raise ValueError("Each source needs exactly one image, video, or timestamped frame sequence")
        previous_end = -math.inf
        for window in item["windows"]:
            start, end = window["start"], window["end"]
            if not (math.isfinite(start) and math.isfinite(end) and previous_end <= start < end):
                raise ValueError("Labelled intervals must be finite, ordered, and disjoint")
            previous_end = end
            if window["label"] in ("menu","unconfirmed"):
                excluded[item["kind"]][window["label"]] += 1
                continue
            if window["label"] not in ("present","absent"):
                raise ValueError("Unknown annotation")
            bounds = window.get("roi")
            if bounds is not None and not (len(bounds)==4 and 0<=bounds[0]<bounds[2]<=1 and 0<=bounds[1]<bounds[3]<=1):
                raise ValueError("ROI must be a normalized rectangle")
            observations = []
            for t, frame in samples(item, manifest.parent, window, hz):
                began = perf_counter()
                hit = detector.find(frame)
                timings[item["kind"]].append((perf_counter()-began)*1000)
                observations.append((t,matches(hit,bounds,(frame.shape[1],frame.shape[0]))))
            still = "image" in item
            result = score_window(window, observations, hz, still)
            results.append(dict(source=item["source"], kind=item["kind"], still=still,
                                start=start, end=end, **result))
    summaries = {}
    for kind in sorted({item["kind"] for item in data["sources"]}):
        group = [r for r in results if r["kind"] == kind and r["frames"]]
        pos = [r for r in group if r["label"] == "present"]
        neg = [r for r in group if r["label"] == "absent"]
        durations = [r["delay_ms"] for r in pos if r["delay_ms"] is not None]
        negative_s = sum(r["observed_s"] for r in neg if not r["still"])
        false_events = sum(r["false_alerts"] for r in neg if not r["still"])
        latencies = sorted(timings[kind])
        summaries[kind] = {
            "positive_events": len(pos), "events_detected": sum(r["hit"] for r in pos),
            "event_recall": sum(r["hit"] for r in pos)/len(pos) if pos else None,
            "median_delay_ms": median(durations) if durations else None,
            "negative_stills": sum(r["still"] for r in neg),
            "false_stills": sum(r["hit"] for r in neg if r["still"]),
            "negative_seconds_observed": round(negative_s, 3), "false_alert_episodes": false_events,
            "false_alerts_per_hour": false_events*3600/negative_s if negative_s else None,
            "detector_p95_ms": round(latencies[math.ceil(len(latencies)*.95)-1], 2) if latencies else None,
            "unscorable_intervals": sum(not r["frames"] for r in results if r["kind"] == kind),
            "excluded_intervals": excluded[kind],
        }
    return {"sample_hz": hz, "by_source_kind": summaries, "intervals": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--hz", type=float, default=10)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    report = evaluate(args.manifest, FlightIcons(), args.hz)
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf8")
    print(json.dumps(report["by_source_kind"], ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
