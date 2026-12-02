"""Read elemental badges exposed by the game's exploration scan."""

from functools import cache
from pathlib import Path


def closest_affinity(candidates):
    """Select a stable badge by apparent size and horizontal alignment with the target."""
    if not candidates:
        return None
    ordered = sorted(
        candidates, key=lambda entry: (-entry[0]["diameter"], abs(entry[0]["x"] - 640))
    )
    best = ordered[0][0]
    for other, _, _ in ordered[1:]:
        if other["element"] == best["element"]:
            continue
        if best["diameter"] - other["diameter"] < 2 and abs(
            best["x"] - 640
        ) + 70 >= abs(other["x"] - 640):
            return None
    return ordered[0]


@cache
def badge_templates(directory):
    import cv2
    import numpy as np
    from PIL import Image

    size = 32
    v = (np.arange(size) + 0.5) / size - 0.5
    radius2 = v[:, None] ** 2 + v[None, :] ** 2
    center = radius2 < 0.36**2
    ring = (radius2 > 0.37**2) & (radius2 < 0.44**2)
    names, shapes, colors = [], [], []
    for name in (
        "dark",
        "earth",
        "fire",
        "ice",
        "light",
        "thunder",
        "water",
        "wind",
        "wood",
    ):
        with Image.open(Path(directory) / f"{name}.png") as source:
            rgba = np.asarray(source.convert("RGBA"))
        y, x = np.where(rgba[:, :, 3] > 160)
        img = cv2.resize(
            rgba[y.min() : y.max() + 1, x.min() : x.max() + 1, :3], (size, size)
        ).astype(float)
        color = np.median(img[ring], axis=0)
        white = np.clip(
            ((img - color) * (255 - color)).sum(axis=2) / ((255 - color) ** 2).sum(),
            0,
            1,
        )
        shape = white[center] - white[center].mean()
        hue = color - color.mean()
        names.append("grass" if name == "wood" else name)
        shapes.append(shape / np.linalg.norm(shape))
        colors.append(hue / np.linalg.norm(hue))
    return names, np.array(shapes), np.array(colors), center


def scan_badges(image, directory):
    import cv2
    import numpy as np
    from PIL import Image

    names, shapes, colors, center = badge_templates(directory)
    rgb = np.asarray(
        image.convert("RGB").resize((1280, 720), Image.Resampling.BILINEAR)
    ).astype(np.int16)
    white = ((rgb.min(2) > 176) & (np.ptp(rgb, axis=2) < 75)).astype(np.uint8)
    _, _, stats, _ = cv2.connectedComponentsWithStats(white)
    dark = (255 - rgb.min(2)).astype(np.uint8)
    found = []
    for x, y, w, h, filled in stats[1:]:
        if not (
            140 < x < 1130
            and 80 < y < 600
            and 9 <= w <= 32
            and 9 <= h <= 32
            and 0.76 < w / h < 1.23
            and 0.43 < filled / (w * h) < 0.94
        ):
            continue
        cx, cy = x + (w - 1) / 2, y + (h - 1) / 2
        # The world marker has a bright dot or a narrow stem below its white disk.
        stem = white[y + h : y + h + 9, round(cx) - 2 : round(cx) + 3]
        if np.count_nonzero(stem.any(axis=1)) < 2:
            continue
        crop = rgb[y + 2 : y + h - 2, x + 2 : x + w - 2].reshape(-1, 3)
        colored = crop[(np.ptp(crop, axis=1) > 22) & (crop.min(1) < 211)]
        if len(colored) < 3:
            continue
        hue = np.median(colored, axis=0)
        hue -= hue.mean()
        hues = colors @ (hue / max(1.0, np.linalg.norm(hue)))
        scores = np.full(len(names), -1.0)
        for scale in (0.80, 0.94, 1.08, 1.22):
            diameter = (w + h) / 2 * scale
            for dx in (-0.8, 0, 0.8):
                for dy in (-0.8, 0, 0.8):
                    step = diameter / 32
                    matrix = np.float32(
                        (
                            (step, 0, cx - 15.5 * step + dx),
                            (0, step, cy - 15.5 * step + dy),
                        )
                    )
                    patch = cv2.warpAffine(
                        dark,
                        matrix,
                        (32, 32),
                        flags=cv2.WARP_INVERSE_MAP | cv2.INTER_LINEAR,
                    )
                    shape = patch[center].astype(float)
                    shape -= shape.mean()
                    corr = shapes @ (shape / max(1.0, np.linalg.norm(shape)))
                    scores = np.maximum(scores, corr)
        ranked = scores - 0.33 * (1 - hues)
        first, second = np.argsort(ranked)[-2:][::-1]
        margin = ranked[first] - ranked[second]
        distinct_color = ranked[first] > 0.40 and hues[first] > 0.9 and margin > 0.21
        if (ranked[first] > 0.53 and margin > 0.075) or distinct_color:
            found.append(
                {
                    "element": names[first],
                    "x": float(cx),
                    "y": float(cy),
                    "diameter": int(min(w, h)),
                    "score": round(float(ranked[first]), 3),
                }
            )
    return found
