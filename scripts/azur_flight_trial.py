"""Time, health and measurement rules for a bounded flight trial; no game I/O."""

from contextlib import contextmanager
from datetime import datetime
import hashlib
import math
import os
from pathlib import Path
import re
import time
import uuid


def trial_start(spec, now=None):
    earliest = datetime.fromisoformat(spec["not_before"])
    if earliest.utcoffset() is None:
        raise ValueError("A trial needs an explicit UTC offset")
    now = time.time() if now is None else now
    duration = spec["duration_seconds"]
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Trial duration must be finite and positive")
    if now <= earliest.timestamp():
        raise ValueError(f"Trial starts after {earliest.isoformat()}")
    return now, now+duration


def pause_identity(path):
    path = Path(path)
    return {"mtime_ns": path.stat().st_mtime_ns, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


@contextmanager
def trial_pause(path, expected):
    """Park this particular pause once; preserve a newer user stop and the prior file."""
    path = Path(path)
    held = path.with_name(f"pause-before-test-{uuid.uuid4().hex}.txt")
    if not path.is_file() or pause_identity(path) != expected:
        raise RuntimeError("The approved pause changed before the trial")
    path.rename(held)
    try:
        if pause_identity(held) != expected:
            raise RuntimeError("The pause changed during handoff")
        yield
    finally:
        # On Windows rename cannot overwrite a new STOP. Exclusive link creation
        # provides the same property on POSIX.
        try:
            if os.name == "nt":
                held.rename(path)
            else:
                os.link(held, path)
                held.unlink()
        except FileExistsError:
            pass


def read_hp_text(text, maximum):
    """Read current HP only when a known maximum and plausible current value agree."""
    s = "".join(text.split())
    explicit = re.fullmatch(r"(\d+)[/／|Il](\d+)", s)
    if explicit:
        current, limit = map(int, explicit.groups())
        return current if limit == maximum and current <= limit else None
    if not s.isdecimal() or not s.endswith(str(maximum)):
        return None
    prefix = s[:-len(str(maximum))]
    if not prefix:
        return None
    value = int(prefix)
    if value <= maximum:
        return value
    if prefix.endswith("1") and len(prefix)>1 and int(prefix[:-1]) <= maximum:
        return int(prefix[:-1])  # OCR rendered the slash as an extra vertical stroke.
    return None


def rate_per_ten_minutes(gain, seconds):
    return round(gain*600/seconds, 2) if seconds>0 else None


def roster_list_proof(rgb, active_y, blank_y, *, allow_third=False, reference_rgb=None):
    """Compare the actual game's empty character/pet glyphs in two rows of the preset list.

    Header y coordinates are discovered by OCR. Measurements use a 1280-wide client.
    The reference row must independently show three identical empty character AND
    pet placeholders. The selected row must show two occupied character cards,
    an empty third card (or another occupied character when allowed), and
    three matching empty companion slots.
    """
    import cv2
    import numpy as np

    h,w = rgb.shape[:2]
    image = cv2.cvtColor(cv2.resize(rgb,(1280,720)),cv2.COLOR_RGB2GRAY)
    reference = image if reference_rgb is None else cv2.cvtColor(
        cv2.resize(reference_rgb, (1280, 720)), cv2.COLOR_RGB2GRAY)
    active_y = round(active_y*720/h)
    blank_y = round(blank_y*720/(h if reference_rgb is None else reference_rgb.shape[0]))
    if ((reference_rgb is None and abs(blank_y-active_y)<80)
            or min(blank_y,active_y)<0 or max(blank_y,active_y)+76>=720):
        return {"ok": False, "reason": "preset_rows_not_visible"}

    def glyphs(columns, radius):
        cx = columns[-1]
        cy = blank_y+56
        model = reference[cy-radius:cy+radius+1,cx-radius:cx+radius+1]
        if model.std()<6:
            return [], []
        scores = []
        for source, row in ((reference,blank_y),(image,active_y)):
            items = []
            for x in columns:
                y = row+56
                area = source[y-radius-6:y+radius+7,x-radius-6:x+radius+7]
                items.append(round(float(cv2.matchTemplate(area,model,cv2.TM_CCOEFF_NORMED).max()),3))
            scores.append(items)
        return scores

    ref_chars, active_chars = glyphs((103,258,414),14)
    ref_pets, active_pets = glyphs((169,324,480),12)
    third_known = bool(active_chars and (active_chars[2]>=.78 or allow_third and active_chars[2]<.70))
    ok = bool(ref_chars and ref_pets and min(ref_chars+ref_pets)>=.78 and third_known
              and max(active_chars[:2])<.70 and min(active_pets)>=.78)
    return {"ok":ok, "empty_reference_roles":ref_chars, "empty_reference_companions":ref_pets,
            "selected_roles":active_chars, "selected_companions":active_pets}
