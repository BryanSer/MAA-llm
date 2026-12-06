"""Reorder the cultivation hut's existing sowing queue using the labelled warehouse."""
from functools import cache
from statistics import median
import time

from azur_cloud import words
from azur_map import MARKERS
from .assets import SEED_ART
from .home_crops import end_panel, open_seed_warehouse, warehouse


# Centers of the six columns, normalized to the 1280x720 warehouse.
COLUMNS = (378, 482, 586, 690, 794, 898)


@cache
def templates():
    import numpy as np
    from PIL import Image
    result = {}
    for name, (filename, _) in SEED_ART.items():
        with Image.open(MARKERS / filename) as file:
            art = file.convert("RGBA")
            art = art.crop(art.getbbox())
        result[name] = []
        for width in (61, 71):  # The selected slot enlarges the seed bag.
            tile = np.array(art.resize((width, round(art.height*width/art.width)), Image.Resampling.LANCZOS))
            result[name].append((tile[:, :, :3].copy(), (tile[:, :, 3] > 190).astype("uint8")))
    return result


def wheat_grade(rgb, x, y):
    import cv2
    import numpy as np
    r,g,b = rgb[y-6:y+7, x-24:x+25].astype("int16").transpose(2,0,1)
    mask = np.uint8((b > 189) & (b > r+11) & (g > r+3))
    _, _, stats, centers = cv2.connectedComponentsWithStats(mask)
    diamonds = [pos[0]-24 for (_,_,w,h,area),pos in zip(stats[1:],centers[1:])
                if 3 <= w <= 8 and 3 <= h <= 8 and 9 <= area <= 38]
    if diamonds and abs(sum(diamonds)/len(diamonds)) <= 2.5:
        return len(diamonds)
    raise RuntimeError("Wheat quality diamonds unreadable")


def seed_view(frame):
    """Use count baselines to find complete rows even after scrolling."""
    import cv2
    import numpy as np
    if not warehouse(frame):
        raise RuntimeError("Seed warehouse is no longer open")
    labels = words(frame,(445,375,1460,693))
    numbers = sorted(round(row["center"][1]/1.5) for row in labels
                     if row["text"].strip().isdigit() and row["score"] >= .8)
    rows = []
    for y in numbers:
        if not rows or y-rows[-1][-1] > 6:
            rows.append([])
        rows[-1].append(y)
    image = frame.convert("RGB").resize((1280,720))
    rgb = np.asarray(image)
    slots = {}
    for row in rows:
        y = round(median(row))
        if not 321 <= y <= 456:
            continue
        for x in COLUMNS:
            patch = rgb[y-92:y-4,x-52:x+53]
            scores = {}
            for name,variants in templates().items():
                for art,mask in variants:
                    match = cv2.matchTemplate(patch, art, cv2.TM_SQDIFF_NORMED, mask=mask)
                    score, _, (left,top), _ = cv2.minMaxLoc(match)
                    if score > .047:
                        continue
                    h,w = mask.shape
                    detail = cv2.matchTemplate(patch[top:top+h,left:left+w],art,cv2.TM_CCOEFF_NORMED,mask=mask)[0,0]
                    if .72 <= detail <= 1.001:
                        scores[name] = min(scores.get(name, 1.),score)
            name = min(scores, key=scores.get) if scores else None
            if name == "金麦" and wheat_grade(rgb,x,y-13) != 1:
                name = None
            slots[(x,y-39)] = name
    if not slots:
        raise RuntimeError("No complete seed row could be read")
    return slots


def high_star(frame):
    import numpy as np
    if not warehouse(frame):
        raise RuntimeError("Missing warehouse before priority toggle")
    labels = words(frame,(1360,740,1620,820))
    if not any(v["text"].strip()=="优先播种高星种子" and v["score"] >= .85 for v in labels):
        raise RuntimeError("Cannot identify high-star planting control")
    rgb = np.asarray(frame.convert("RGB").resize((1280,720)))[515:529,1045:1059].astype("int16")
    # Unchecked circle has a uniform charcoal interior. The selected control
    # has a bright mark/fill; intermediate or obscured paints stay unresolved.
    if rgb.max() < 130 and rgb.max(axis=(0,1)).max()-rgb.min(axis=(0,1)).min() < 32:
        return False
    if (rgb.min(axis=2)>180).sum() >= 12:
        return True
    raise RuntimeError("High-star planting toggle state unreadable")


def scroll(client, frame, direction):
    from PIL import ImageChops, ImageStat
    def grid(im):
        return im.convert("RGB").resize((1280,720)).crop((330,253,945,455))
    before = grid(frame)
    client.check()
    if not client.backend.scroll(direction, 950, 550, gw=client.window):
        raise RuntimeError("Seed warehouse scroll not delivered")
    time.sleep(.45)
    after = client.wait(warehouse)
    changed = max(ImageStat.Stat(ImageChops.difference(before, grid(after))).mean) > 2
    return after, changed


def drag(client, source, dest):
    backend, window = client.backend, client.window
    start, end = [tuple(v*1.5 for v in xy) for xy in (source,dest)]
    client.check()
    if not backend.move_to(*start, gw=window):
        raise RuntimeError("Could not position the pointer over the seed")
    time.sleep(.2)
    if not backend.mouse_button("left", True, *start, gw=window):
        raise RuntimeError("Could not hold the seed")
    try:
        time.sleep(.8)  # Warehouse instructions require a long press.
        for step in range(1, 19):
            client.check()
            xy = tuple(a+(b-a)*step/18 for a,b in zip(start,end))
            if not backend.move_to(*xy, gw=window):
                raise RuntimeError("Seed drag was not delivered")
            time.sleep(.045)
        time.sleep(.25)
    finally:
        if not backend.mouse_button("left", False, *end, gw=window):
            raise RuntimeError("Could not release the selected seed")
    # Hover magnifies just the hovered icon. Read the queue at its normal size.
    backend.move_to(960, 339, gw=window)
    time.sleep(.35)


def move_seed(client, journal, frame, name, index):
    slots = seed_view(frame)
    source = next((p for p,v in slots.items() if v == name), None)
    if source is None:
        raise RuntimeError(f"Lost {name} while scrolling to the front")
    dest = list(slots)[index]
    if source == dest:
        return frame
    def move():
        live = seed_view(client.frame())
        def same_slot(observation, position):
            x, y = position
            return next((v for (cx,cy),v in observation.items() if x == cx and abs(cy-y) <= 2), None)
        if same_slot(live, source) != name or same_slot(live, dest) != slots[dest]:
            raise RuntimeError("Seed queue changed before drag")
        drag(client, source, dest)
        after = client.wait(lambda im: warehouse(im) and same_slot(seed_view(im), dest) == name,
                            description=f"{name} at destination sowing slot")
        return {"status":"verified", "seed":name, "from":source, "to":dest}, after
    journal.submit("sow-order/"+name, frame, move)
    return client.frame()


def prioritize_seeds(client, journal):
    key = "home-seed-priority"
    for step in ("sow-high-star", *("sow-order/"+name for name in SEED_ART)):
        journal.require_resolved(step)
    frame = open_seed_warehouse(client)
    if high_star(frame):
        def disable():
            if not high_star(client.frame()):
                raise RuntimeError("High-star toggle changed")
            client.click((1578,783))
            after = client.wait(lambda im: warehouse(im) and high_star(im) is False)
            return {"status":"verified","high_star":False}, after
        journal.submit("sow-high-star",frame,disable)
    frame = client.frame()
    first, missing = [], []
    for name in SEED_ART:
        # Always start at the head. Find off-screen stock without removing seeds.
        while True:
            frame, changed = scroll(client, frame, 1)
            if not changed:
                break
        while name not in seed_view(frame).values():
            frame, changed = scroll(client, frame, -1)
            if not changed:
                missing.append(name)
                break
        else:
            while True:
                # Carry the seed up through overlapping rows. Using the same
                # column at every step keeps earlier priorities at the head.
                frame = move_seed(client,journal,frame,name,len(first))
                frame, changed = scroll(client,frame,1)
                if not changed:
                    break
            first.append(name)
    while True:
        frame, changed = scroll(client,frame,1)
        if not changed:
            break
    if list(seed_view(frame).values())[:len(first)] != first or high_star(frame):
        raise RuntimeError("Final one-star sowing order not confirmed")
    result = journal.save(key, status="verified" if first else "nothing_available",
                          first=first, not_in_queue=missing, high_star=False)
    end_panel(client)
    return result
