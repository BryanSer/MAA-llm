"""Single-purpose daily stages on the already-bound CloudShell window."""
import json

from azur_cloud import close_receipt_point, world
from .assets import aa_dir, point


def wait_point(client, group, key):
    frame = client.wait(lambda im: point(im, group, key), description=f"{group}/{key}")
    return frame, point(frame, group, key)


def click_point(client, group, key):
    _, target = wait_point(client, group, key)
    client.click(target)


def enter(client, key, page):
    frame = client.frame()
    if page(frame):
        return frame
    if not world(frame):
        raise RuntimeError("Daily stage requires the world HUD or its own page")
    client.key(key)
    return client.wait(page, description="daily stage page")


def exit_to_field(client):
    # Closing a panel may first return to the game's main menu.
    client.key("esc")
    frame = client.wait(lambda im: world(im) or point(im, "daily", "menu-home"))
    if not world(frame):
        client.key("esc")
        client.wait(world)


def harvest(client, journal):
    key = "harvest"
    journal.require_resolved(key)
    hub = lambda im: point(im, "ok-ap", "home_kibo_manage")
    if not hub(client.frame()):
        enter(client, "esc", lambda im: point(im, "daily", "menu-home"))
        click_point(client, "daily", "menu-home")
    frame = client.wait(hub)

    def collect():
        nonlocal frame
        collected = []
        for feature in ("home_building_claim", "home_ranch_claim"):
            target = point(frame, "ok-ap", feature)
            if target:
                client.click(target)
                click_point(client, "ok-ap", "home_claim_cross")
                frame = client.wait(hub, description="return to home hub")
                if point(frame, "ok-ap", feature):
                    raise RuntimeError(f"{feature} still present after receipt")
                collected.append(feature)
        return {"status": "verified" if collected else "nothing_available",
                "collected": collected}, frame

    result = journal.submit(key, frame, collect)
    exit_to_field(client)
    return result


def free_gift(client, journal):
    key = "free-gift"
    journal.require_resolved(key)
    frame = enter(client, "f6", lambda im: point(im, "shop", "title") and point(im, "shop", "close"))
    # A horizontally scrolled tab row may hide the requested tab.
    for tab, selected, y in (
        ("featured-tab", lambda im: point(im, "shop", "featured-tab-selected"), 1033),
        ("limited-tab", limited_selected, 149),
    ):
        for step in range(7):
            if selected(frame):
                break
            target = point(frame, "shop", tab)
            if target:
                client.click(target)
                frame = client.wait(selected, description=tab)
                break
            if step == 6:
                raise RuntimeError(f"Shop tab not visible: {tab}")
            start, end = (1590, 810) if step < 3 else (810, 1590)
            client.check()
            if not client.backend.drag(start, y, end, y, gw=client.window):
                raise RuntimeError("Shop tab drag failed")
            frame = client.wait(lambda im: point(im, "shop", "title"))

    def listing(im):
        if not limited_selected(im):
            return None
        title, free, paid = (point(im, "shop", k) for k in ("gift-title", "gift-free", "price-yuan"))
        if title and free and not paid:
            return "free"
        if paid and not title and not free:
            return "paid"
        return None

    frame = client.wait(listing, description="first limited gift slot")
    if listing(frame) == "paid":
        result = journal.save(key, status="nothing_available", reason="paid_first_slot")
    else:
        client.click(point(frame, "shop", "gift-free"))
        detail = client.wait(lambda im: point(im, "shop", "detail-title") and point(im, "shop", "detail-free"))

        def claim():
            client.click(point(detail, "shop", "detail-free"))
            reward = client.wait(lambda im: point(im, "shop", "reward-title") and point(im, "shop", "reward-dismiss")
                                 or close_receipt_point(im), description="free gift receipt")
            client.click(point(reward, "shop", "reward-dismiss") or close_receipt_point(reward))
            client.wait(lambda im: listing(im) == "paid", description="free slot removed")
            return {"status": "verified"}, reward

        result = journal.submit(key, detail, claim)
    exit_to_field(client)
    return result


def limited_selected(frame):
    if not point(frame, "shop", "title") or not point(frame, "shop", "close"):
        return None
    tab = point(frame, "shop", "limited-tab")
    if tab and point(frame, "shop", "featured-tab-selected"):
        x = round(tab[0])
        return point(frame, "shop", "selected-marker", (x-21, 160, x+22, 187))


def activity_view(frame, period, layout):
    if not point(frame, "activity", period+"-tab") or not point(frame, "activity", "close"):
        return None
    other = "day" if period == "week" else "week"
    if point(frame, "activity", other+"-tab"):
        return None
    ready, unknown = {}, []
    for i, y in enumerate(layout["RowCenters"]):
        box = (1625, y-30, 1768, y+35)
        target = point(frame, "activity", "row-claim-"+period, box)
        if target:
            ready[f"row-{i}"] = target
        elif not any(point(frame, "activity", s, box) for s in
                     ("row-claimed", "row-go", "row-progress", "row-locked", "row-go-highlighted",
                      *(("row-go-day",) if period == "day" else ()))):
            unknown.append(f"row-{i}")
    for i, x in enumerate(layout["ChestCenters"]):
        roi = layout["ChestAlertSearch"]
        left = roi["X"] + x - layout["ChestCenters"][0]
        alert = point(frame, "activity", "chest-alert" if period == "day" else "chest-alert-week",
                      (left, roi["Y"], left+roi["Width"], roi["Y"]+roi["Height"]))
        box = (x-57, 935, x+63, 1022)
        if alert and red_badge(frame, alert):
            offset = layout["ChestAlertOffset"]
            ready[f"chest-{i}"] = (alert[0]+offset["X"], alert[1]+offset["Y"])
        elif not any(point(frame, "activity", s, box) for s in
                     ("chest-open", "chest-locked", *(("chest-open-week",) if period == "week" else ()))):
            unknown.append(f"chest-{i}")
    return ready, unknown


def red_badge(frame, center):
    # AzurAssistant also checks the red ink around the exclamation mark. A
    # grayscale outline on a locked chest can have a high template score.
    im = frame.convert("RGB").resize((1920, 1080))
    x, y = map(round, center)
    return sum(r >= 160 and r-g >= 45 and r-b >= 30
               for r, g, b in im.crop((x-5, y-6, x+5, y+6)).getdata()) >= 20


def activity(client, journal, key):
    journal.require_resolved(key)
    layout = json.loads((aa_dir() / "activity/layout.json").read_text("utf-8-sig"))
    period = "day" if key == "daily-activity" else "week"
    frame = enter(client, "f5", lambda im: point(im, "activity", "day-tab") or point(im, "activity", "week-tab"))
    if not point(frame, "activity", period+"-tab"):
        click_point(client, "activity", "week-label" if period == "week" else "day-label-inactive")
    view = lambda im: activity_view(im, period, layout)
    frame = client.wait(view)

    def claim():
        nonlocal frame
        claimed = []
        while True:
            ready, unknown = view(frame)
            if not ready:
                return {"status": "partial" if unknown else "verified" if claimed else "nothing_available",
                        "claimed": claimed, "unread_slots": unknown}, frame
            slot = next(iter(ready))
            client.click(ready[slot])

            def progressed(im):
                current = view(im)
                return current and slot not in current[0] and slot not in current[1]

            frame = client.wait(lambda im: progressed(im) or close_receipt_point(im),
                                description=f"{period} {slot} reward")
            if not progressed(frame):
                client.click(close_receipt_point(frame))
                frame = client.wait(progressed)
            claimed.append(slot)

    result = journal.submit(key, frame, claim)
    exit_to_field(client)
    return result
