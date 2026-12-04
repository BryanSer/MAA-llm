"""Buy the available stock of seeds, one confirmed offer at a time."""
from functools import cache
import json
import math
import re
import time

from azur_cloud import close_receipt_point, words, world
from azur_map import Atlas, MARKERS
from azur_navigation import minimap_position
from prepare_azur_assets import asset
from project_paths import PROJECT


def prepare_home(download=False):
    hashes = json.loads((PROJECT / "policies/azur-home-tiles.json").read_text("utf-8"))
    for name, sha in hashes.items():
        asset(MARKERS / "home-nav-tiles", name, f"https://ap-tiles.csxylic.com/701001/2/{name}", sha, download)


@cache
def home_atlas():
    from PIL import Image
    prepare_home()
    overview = Image.new("RGB", (2048, 2048))
    for x in range(4):
        for y in range(4):
            with Image.open(MARKERS / "home-nav-tiles" / f"{x}_{y}.webp") as tile:
                overview.paste(tile, (x*512, y*512))
    return Atlas.from_overview(overview, "701001", 8192)


def texts(frame, roi):
    return [(r["text"].replace(" ", ""), r["center"]) for r in words(frame, roi) if r["score"] >= 0.65]


def exact(rows, *names):
    hits = [xy for t, xy in rows if t in names]
    return hits[0] if len(hits) == 1 else None


def shop_open(frame):
    return exact(texts(frame, (220, 126, 680, 226)), "栗栗花小铺", "栗栗种子铺")


def single_item_mode(frame):
    from PIL import ImageStat
    labels = texts(frame, (445, 929, 860, 1058))
    on, off = exact(labels, "开启"), exact(labels, "关闭")
    if not on or not off or not exact(labels, "批量购买"):
        return None
    gray = frame.convert("L").resize((1920, 1080))
    def brightness(point):
        x, y = map(round, point)
        return ImageStat.Stat(gray.crop((x-20, y-12, x+21, y+13))).mean[0]
    difference = brightness(off) - brightness(on)
    if abs(difference) > 40:
        return difference > 0, off


def enter_shop(client):
    from azp.minimap import estimate_player_heading
    from azp.screen_semantics import read_interact_prompt
    from azp.vision import is_confirm_dialog
    frame = client.frame()
    if shop_open(frame):
        # Re-enter to discard any previously selected basket before spending.
        client.key("esc")
        frame = client.wait(lambda im: not shop_open(im))
    prompt = read_interact_prompt(frame)
    known_seed_merchant = (prompt["has_interact_f"] and (
        any(s in prompt["primary"] for s in ("栗栗", "种子铺"))
        or (prompt["primary"] in ("交谈", "对话")
            and exact(texts(frame, (300, 180, 1500, 800)), "栗栗花", "栗栗花小铺"))))
    if known_seed_merchant:
        # The on-screen NPC and real F prompt are a stronger near-field anchor
        # than the atlas, which can miss a minimap from this corner of the yard.
        client.key("f")
    else:
        atlas = home_atlas()
        locate = lambda im: minimap_position(atlas, im, near=None)
        if locate(frame) is None:
            if not world(frame):
                raise RuntimeError("World HUD or localized home island required")
            client.key("h")
            dialog = client.wait(is_confirm_dialog)
            rows = texts(dialog, (350, 270, 1580, 810))
            confirm = exact(rows, "确认", "确定")
            if not confirm or not any("家园" in t for t, _ in rows):
                raise RuntimeError("Home entry confirmation unreadable")
            client.click(confirm)
            frame = client.wait(locate, timeout=35, description="home island minimap")
        # Public home marker 701301 (栗栗种子铺); world and atlas coordinates differ.
        target = (4061.1, 3284.6)
        closest = math.inf
        stalls = 0
        while True:
            fix = locate(frame)
            if fix is None:
                # A quick step can drop a partially decoded cloudy minimap frame.
                # Read only until it resolves; do not walk using a stale position.
                frame = client.wait(locate, timeout=7, description="home minimap position before movement")
                fix = locate(frame)
                if fix is None:
                    raise RuntimeError("Home minimap localization lost")
            xy = fix[0]
            distance = math.dist(xy, target)
            if distance < 85:
                prompt = read_interact_prompt(frame)
                named = any(s in prompt["primary"] for s in ("栗栗", "种子铺"))
                if not named and prompt["primary"] in ("交谈", "对话"):
                    named = bool(exact(texts(frame, (520, 180, 1430, 700)), "栗栗花"))
                if prompt["has_interact_f"] and named:
                    client.key("f")
                    break
            heading = estimate_player_heading(frame)
            if heading is None or stalls >= 4:
                raise RuntimeError("Seed merchant approach blocked or prompt unreadable")
            bearing = math.degrees(math.atan2(target[0]-xy[0], xy[1]-target[1]))
            delta = (bearing-heading+180) % 360-180
            if abs(delta) > 8 and not client.backend.turn_camera(round(delta*5.8), 0, gw=client.window):
                raise RuntimeError("Home camera turn failed")
            if not client.backend.hold_keys(["w"], min(0.65, max(0.12, distance/290)), gw=client.window):
                raise RuntimeError("Home movement failed")
            stalls = 0 if closest-distance > 4 else stalls+1
            closest = min(closest, distance)
            time.sleep(0.35)
            frame = client.frame()
    def option(im):
        return exact(texts(im, (920, 390, 1870, 940)), "栗栗花小铺", "购买种子", "打开商店", "商店")
    frame = client.wait(lambda im: shop_open(im) or option(im), description="seed merchant")
    if not shop_open(frame):
        client.click(option(frame))
        client.wait(shop_open)


def number(rows):
    values = [int(t.replace(",", "")) for t, _ in rows if re.fullmatch(r"[0-9][0-9,]*", t)]
    return values[0] if len(values) == 1 else None


def quota(rows):
    matches = [re.fullmatch(r"(本日|每日|永久|本周)限购[:：]?(\d+)", t) for t, _ in rows]
    matches = [m for m in matches if m]
    return (matches[0][1], int(matches[0][2])) if len(matches) == 1 else None


def seed_name(text):
    name = re.fullmatch(r"([\u4e00-\u9fff]+种子)(?:[*×xX]?\d+(?:[.…]+)?|[*×.…]+)?", text)
    return name[1] if name else None


def offers(rows):
    """Pair each seed label with its own card's quota and price, including shifted rows."""
    result = []
    for label, (x, y) in rows:
        name = seed_name(label)
        if not name or not 246 <= y <= 961:
            continue
        card = [(t, xy) for t, xy in rows if abs(xy[0]-x) < 78]
        available = quota([(t, xy) for t, xy in card if 104 < xy[1]-y < 150])
        prices = [(t, xy) for t, xy in card if 154 < xy[1]-y < 194]
        price = 0 if exact(prices, "免费") else number(prices)
        if available and available[1] and price is not None:
            result.append({"name": name, "label": label, "price": price, "limit": available[0],
                           "stock": available[1], "xy": (x, y)})
    return result


def unread_offers(frame, rows, available):
    """An unlocked offer has a cyan quota badge. Keep obscured seed cards unresolved."""
    import cv2
    import numpy as np
    rgb = np.asarray(frame.convert("RGB").resize((1920, 1080)))
    r, g, b = rgb[250:962, 94:801].astype("int16").transpose(2, 0, 1)
    blue = ((b > 165) & (g > 100) & (b-r > 72) & (g-r > 42)).astype("uint8")
    joined = cv2.morphologyEx(blue, cv2.MORPH_CLOSE, np.ones((3, 9), "uint8"))
    _, _, stats, _ = cv2.connectedComponentsWithStats(joined)
    missing = []
    for x, y, w, h, area in stats[1:]:
        if not (68 <= w <= 148 and 11 <= h <= 32 and area > 410):
            continue
        cx, cy = int(x+w/2+94), int(y+h/2+250)
        if any(abs(cx-o["xy"][0]) < 76 and 104 < cy-o["xy"][1] < 150 for o in available):
            continue
        titles = [t for t, (tx, ty) in rows if abs(tx-cx) < 76 and 103 < cy-ty < 152]
        if not titles or any("种" in t or "…" in t or ".." in t for t in titles):
            missing.append({"at": [cx, cy], "labels": titles})
    return missing


def quote(frame):
    return {
        "name": next((t for t, _ in texts(frame, (1205, 719, 1605, 788)) if seed_name(t)), None),
        "quantity": number(texts(frame, (1432, 882, 1560, 945))),
        "cost": number(texts(frame, (1109, 975, 1280, 1042))),
        "balance": number(texts(frame, (1690, 12, 1815, 78))),
        "button": exact(texts(frame, (1520, 971, 1800, 1040)), "全部购买", "购买"),
    }


def validate_quote(q, offer, quantity):
    return (q["name"] is not None and seed_name(q["name"]) == offer["name"] and q["button"]
            and q["quantity"] == quantity and q["cost"] == offer["price"]*quantity
            and q["balance"] is not None and q["balance"] >= q["cost"])


def buy_seeds(client, journal):
    for key in journal.rows:
        if key.startswith("seed/"):
            journal.require_resolved(key)
    enter_shop(client)
    results, missing, unread, pages = [], {}, [], set()
    frame = client.wait(single_item_mode, description="seed shop batch selector")
    single, off = single_item_mode(frame)
    if not single:
        client.click(off)
        frame = client.wait(lambda im: (single_item_mode(im) or (False,))[0],
                            description="single item shopping")
    if quote(frame)["button"]:
        raise RuntimeError("A basket was already selected on entering the seed shop")
    while True:
        if not shop_open(frame):
            raise RuntimeError("Seed shop no longer visible")
        rows = texts(frame, (93, 243, 802, 981))
        signature = tuple((t, round(x/12), round(y/12)) for t, (x, y) in rows
                          if seed_name(t) or t.isdigit() or "限购" in t)
        if not signature:
            raise RuntimeError("Empty or unreadable shop listing")
        balance = number(texts(frame, (1690, 12, 1815, 78)))
        if balance is None:
            raise RuntimeError("Home coin balance unreadable")
        available = offers(rows)
        for offer in available:
            price = offer["price"]
            quantity = min(offer["stock"], balance // price) if price else offer["stock"]
            key = f"seed/{offer['name']}/{offer['limit']}/{price}"
            journal.require_resolved(key)
            if not quantity:
                missing[key] = offer["stock"]
                continue
            client.click(offer["xy"])
            client.wait(lambda im: seed_name(quote(im)["name"] or "") == offer["name"])
            # MAX and MIN flank the slider on the visually identified seed detail.
            if not exact(texts(client.frame(), (1690, 885, 1772, 947)), "MAX", "最大"):
                if quote(client.frame())["quantity"] != quantity:
                    raise RuntimeError("MAX control not identified")
            else:
                client.click((1728, 916))
            frame = client.wait(lambda im: quote(im)["quantity"] in (offer["stock"], quantity))
            selected = quote(frame)["quantity"]
            if selected > quantity:
                client.click((1254, 916))
                frame = client.wait(lambda im: quote(im)["quantity"] == 1)
                for n in range(2, quantity+1):
                    client.click((1687, 916))
                    frame = client.wait(lambda im: quote(im)["quantity"] == n)
            frame = client.frame()
            q = quote(frame)
            if (not shop_open(frame) or not (single_item_mode(frame) or (False,))[0]
                    or not validate_quote(q, offer, quantity)):
                raise RuntimeError("Seed detail, quantity, balance or total cost changed")

            def purchase():
                client.click(q["button"])
                proof = client.wait(close_receipt_point, description="seed purchase reward")
                client.click(close_receipt_point(proof))
                listing = client.wait(shop_open)
                remaining = number(texts(listing, (1690, 12, 1815, 78)))
                if remaining != q["balance"]-q["cost"]:
                    raise RuntimeError("Seed purchase balance not reconciled")
                return {"status": "verified", "item": offer["label"], "packages": quantity,
                        "spent": q["cost"], "stock_before": offer["stock"],
                        "unbought": offer["stock"]-quantity}, proof

            prior = journal.rows.get(key, {})
            if prior.get("status") == "verified" and prior.get("unbought") != offer["stock"]:
                raise RuntimeError("Previously purchased seed still shows inconsistent stock")
            results.append(journal.submit(key, frame, purchase))
            frame = client.frame()
            break  # Stock can re-sort the whole grid. Read it again before selecting.
        else:
            unread.extend(card for card in unread_offers(frame, rows, available) if card not in unread)
            if signature in pages:
                break
            pages.add(signature)
            if not client.backend.scroll(-3, 545, 818, gw=client.window):
                raise RuntimeError("Seed grid scroll failed")
            time.sleep(0.45)
            frame = client.frame()
    result = journal.save("home-shop", status="partial" if missing or unread else "scanned",
                          purchases=results, unaffordable=missing, unread_cards=unread, pages=len(pages))
    client.key("esc")
    from .daily_tasks import daily_field
    after=client.wait(daily_field,timeout=12,description="live field after shopping")
    if not world(after):
        from azp.world_ops import exit_home_ranch
        leaving=exit_home_ranch()
        if not leaving["ok"]:
            # A delayed outdoor HUD is not permission to submit another exit.
            client.wait(world,timeout=12,description="outdoor HUD after the first home exit")
    return result
