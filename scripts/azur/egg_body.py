"""Local, visually reviewed egg-body crops for the last walking steps inside a nest."""
from functools import cache

from project_paths import runtime_root


@cache
def references(folder):
    import cv2
    import numpy as np
    from PIL import Image
    refs = []
    for path in sorted(folder.glob("*.png")):
        with Image.open(path) as file:
            if file.mode != "RGBA" or max(file.size) > 256:
                continue
            tile = file.crop(file.getchannel("A").getbbox())
            ref = np.array(tile)
        alpha = (ref[:,:,3] >= 200).astype("uint8")
        if alpha.sum() < 120:
            continue
        rgb = ref[:,:,:3].copy()
        hsv = cv2.cvtColor(rgb,cv2.COLOR_RGB2HSV)[alpha>0]
        low,high = np.percentile(hsv,(3,97),axis=0)
        refs.append((rgb,alpha,np.uint8(np.maximum(low-(3,21,28),0)),
                     np.uint8(np.minimum(high+(3,21,28),(179,255,255)))))
    return refs


def body_point(frame):
    import cv2
    import numpy as np
    refs = references(runtime_root()/"config/azur/egg-bodies")
    if not refs:
        return None
    rgb = np.array(frame.convert("RGB").resize((1280,720)))
    left,top = 125,100
    scene = rgb[top:686,left:1155]
    hsv = cv2.cvtColor(scene,cv2.COLOR_RGB2HSV)
    hits = []
    for ref,alpha,low,high in refs:
        plane = cv2.inRange(hsv,low,high)
        plane = cv2.morphologyEx(plane,cv2.MORPH_CLOSE,np.ones((3,3),np.uint8))
        contours,_ = cv2.findContours(plane,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x,y,w,h = cv2.boundingRect(contour)
            if not (15<=w<=220 and 15<=h<=220 and .55<=w/h<=1.45 and cv2.contourArea(contour)>.45*w*h):
                continue
            item = cv2.resize(scene[y:y+h,x:x+w],(ref.shape[1],ref.shape[0]))
            actual = cv2.resize(plane[y:y+h,x:x+w],(ref.shape[1],ref.shape[0])) > 127
            overlap = (actual & (alpha>0)).sum() / (actual | (alpha>0)).sum()
            if overlap < .75:
                continue
            for image in (item,cv2.flip(item,1)):
                color = cv2.matchTemplate(image,ref,cv2.TM_SQDIFF_NORMED,mask=alpha)[0,0]
                detail = cv2.matchTemplate(image,ref,cv2.TM_CCOEFF_NORMED,mask=alpha)[0,0]
                if color < .055 and .45 <= detail <= 1.001:
                    # Compare the base of the egg with the character's feet.
                    # Its visual centre is well above the ground at close range.
                    hits.append((float(detail)*overlap,left+x+w/2,top+y+h))
    if hits:
        hits.sort(reverse=True)
        best,x,y = hits[0]
        if not any(best-score < .09 and abs(x-cx)+abs(y-cy)>16 for score,cx,cy in hits[1:]):
            return x,y


def walk_visible_body(client, selected, check_scene):
    """Use the actual on-foot egg model for short steps; the F label proves arrival."""
    import math
    import time
    from .takeoff import mount_mode
    if not references(runtime_root()/"config/azur/egg-bodies"):
        return None
    frame = client.frame()
    pitched = False
    for view in range(16):
        if selected(frame) or body_point(frame):
            break
        check_scene(client,frame)
        if mount_mode(frame) != "on_foot":
            return None
        client.check()
        dy = 145 if view==7 else 0
        if not client.backend.turn_camera(260,dy,steps=9,gw=client.window):
            return None
        pitched |= bool(dy)
        time.sleep(.4)
        frame = client.frame()
    else:
        if pitched:
            client.backend.turn_camera(0,-145,steps=9,gw=client.window)
        return None
    for _ in range(10):
        frame = client.frame()
        if selected(frame):
            return frame
        check_scene(client,frame)
        if mount_mode(frame) != "on_foot":
            return None
        point = body_point(frame)
        time.sleep(.22)
        current = client.frame()
        target = body_point(current)
        if not point or not target or math.dist(point,target)>20:
            return None
        x,y = target
        keys = []
        if abs(x-640)>65:
            keys.append("d" if x>640 else "a")
        if y<557 or not keys:
            keys.append("w" if y<630 else "s")
        client.check()
        if not client.backend.hold_keys(keys,.27,gw=client.window):
            return None
        time.sleep(1.)
    frame = client.frame()
    return frame if selected(frame) else None
