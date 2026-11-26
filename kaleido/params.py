"""Parameters: defaults, presets, --set overrides, keyframe evaluation.

Every parameter is a number, or a keyframe track: [{t: 0, v: 6}, {t: 4, v: 8, ease: smooth}].
A still image evaluates every track at one time t, so a preset and a v2 timeline are the same
file format.

The kernel reads parameters from one flat float64 array (like shader uniforms). NAMES fixes the
order, and this module defines an index constant for each name (I_FOLD_N for "fold.n") so the
numba code never touches a dict.
"""

from __future__ import annotations

import copy
import math
from pathlib import Path

import numpy as np
import yaml

PRESET_DIR = Path(__file__).resolve().parent.parent / "presets"

# None means "decide automatically" (the fold centre is placed away from the calm zone).
DEFAULTS: dict = {
    # mode: polar (point hub) | frame (symmetry wraps around the calm zone)
    "fold": {"n": 5.0, "soft": 0.30, "rot": 0.0, "cx": None, "cy": None, "mode": "polar", "seam": None},
    "view": {"logzoom": 0.0},
    # amp: bendiness, 0 = none, ~0.3 gentle, 1 firm, 3+ watery.  freq: size of the bends
    # (features per frame height; 0.5 = big slow curves, 3 = fine ripples). Independent of each other.
    "warp": {"amp": 0.3, "freq": 1.0, "oct": 3, "speed": 0.0},
    # shift: each wedge shows a slightly different patch of the source (screen units)
    "wedge": {"rot": 3.0, "scale": 0.04, "hue": 5.0, "freq": 1.0, "shift": 0.06},
    "src": {"scale": 1.0, "ox": 0.12, "oy": 0.0, "rot": 0.0, "cx": 0.0, "cy": 0.0},
    # Calm zone: a soft, irregular rounded rectangle where the pattern thins out.
    # area: none | left | right | centre | box:x,y,w,h   (fractions of the frame)
    "safe": {
        "area": "left",
        # tone_area: where the slide look dims and rolls off highlights (the quiet zone for text). None = same
        # as `area`. Set it to centre to put centred text on a pattern whose hub was placed for a side zone.
        "tone_area": None,
        "power": 4.0,  # superellipse exponent: 2 = ellipse, large = rectangle
        "feather": 0.40,
        "wobble": 0.14,  # how far noise pushes the edge in and out
        "wobfreq": 1.4,
    },
    # zoom: magnify the pattern inside the zone (0 = off, 0.8 = 5x). None = 0.75 in frame mode, 0 in polar,
    # where magnifying only smears the pattern radially.
    "calm": {"warp": 0.9, "wedge": 0.9, "soften": 0.0, "zoom": None},  # strength of each simplification
    "grade": {
        "exposure": 0.0,  # EV
        "desat": 0.0,
        "calm_contrast": 0.55,  # flatten contrast inside the zone
        "calm_dim": -0.35,  # extra EV inside the zone
        "vignette": 0.1,
        # edge_sat: vibrance towards the frame edges (0 = off, 1 = strong); edge_start: distance from the
        # centre where it begins (0 centre .. 1 corners)
        "edge_sat": 0.0,
        # ambient: neutral areas take on the colour of their surroundings (0 off .. 1 full); sigma is the
        # spread as a fraction of the frame height. Brightness is unchanged.
        "ambient": 0.0,
        "ambient_sigma": 0.06,
        "edge_start": 0.35,
        # calm_mode: none (the zone changes the pattern only) | range (roll highlights off towards a
        # ceiling, keep colour) | flatten (flatten contrast in the zone). Set by --look art|slide|flatten.
        "calm_mode": "none",
        "calm_ceiling": None,  # range mode: max zone luminance (linear); None = from --target-contrast
        "calm_knee": 0.5,  # range mode: where the roll-off starts, as a fraction of the ceiling
        "calm_desat": None,  # desaturation inside the zone; None = same as `desat`
    },
    # core: an irregular disc at the hub (polar) or zone centre (frame) showing the source
    # unfolded, so the wedges do not pinch to a point. radius: frame heights (polar) or fraction
    # of the zone (frame); None = 0.10 / 0.45.  feather and wobble are relative to the radius.
    "core": {"radius": None, "feather": 0.5, "wobble": 0.25, "scale": 1.0},
    # sharp: 0 = blur by the longest side of each pixel's footprint (safe, soft), 1 = by the shortest
    # (crisp, can alias on fine detail). unsharp: amount of unsharp mask after sampling.
    "render": {"sharp": 0.5, "unsharp": 0.35},
    "time": 0.0,
}

# Numeric parameters the kernel sees, in this order. Resolved values for the
# computed ones (safe.cx ...) are filled in by resolve().
NAMES = [
    "fold.n", "fold.soft", "fold.rot", "fold.cx", "fold.cy", "fold.seam",
    "view.logzoom",
    "warp.amp", "warp.freq", "warp.oct", "warp.speed",
    "wedge.rot", "wedge.scale", "wedge.hue", "wedge.freq", "wedge.shift",
    "src.scale", "src.ox", "src.oy", "src.rot", "src.cx", "src.cy",
    "safe.cx", "safe.cy", "safe.hw", "safe.hh", "safe.tcx", "safe.tcy", "safe.thw", "safe.thh", "safe.ton",
    "safe.power", "safe.feather", "safe.wobble", "safe.wobfreq", "safe.on",
    "calm.warp", "calm.wedge", "calm.soften", "calm.zoom", "fold.mode",
    "core.radius", "core.feather", "core.wobble", "core.scale",
    "time",
]
for _i, _n in enumerate(NAMES):
    globals()["I_" + _n.replace(".", "_").upper()] = _i

AREAS = {  # x, y, w, h as fractions of the frame
    "left": (0.05, 0.12, 0.55, 0.76),
    "right": (0.40, 0.12, 0.55, 0.76),
    "centre": (0.15, 0.15, 0.70, 0.70),
    "center": (0.15, 0.15, 0.70, 0.70),
    "title": (0.20, 0.28, 0.60, 0.44),  # a centred band: title and a few lines
}
# Where the kaleidoscope hub goes for each zone, in frame heights from the centre (the frame spans +-0.89 in x at 16:9), always outside the zone.
HUBS = {"left": (0.62, 0.0), "right": (-0.62, 0.0), "centre": (0.72, 0.40), "none": (0.0, 0.0)}


def deep_update(base: dict, new: dict) -> dict:
    for k, v in new.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_update(base[k], v)
        else:
            base[k] = v
    return base


def load_preset(name: str | None) -> dict:
    p = copy.deepcopy(DEFAULTS)
    if name:
        path = Path(name)
        if not path.exists():
            path = PRESET_DIR / (name if name.endswith(".yaml") else name + ".yaml")
        deep_update(p, yaml.safe_load(path.read_text()) or {})
    return p


def set_path(p: dict, dotted: str, value) -> None:
    keys = dotted.split(".")
    d = p
    for k in keys[:-1]:
        if not isinstance(d.get(k), dict):
            raise KeyError(f"unknown parameter group: {dotted}")
        d = d[k]
    if keys[-1] not in d:
        raise KeyError(f"unknown parameter: {dotted}")
    d[keys[-1]] = value


def apply_overrides(p: dict, sets: list[str]) -> None:
    for s in sets:
        k, _, v = s.partition("=")
        set_path(p, k.strip(), yaml.safe_load(v))


def _ease(name: str | None, x: float) -> float:
    if name == "smooth":
        return x * x * (3 - 2 * x)
    return x


def eval_track(v, t: float):
    """A number passes through; a keyframe list is evaluated at time t."""
    if not isinstance(v, list):
        return v
    keys = sorted(v, key=lambda k: k["t"])
    if t <= keys[0]["t"]:
        return keys[0]["v"]
    for a, b in zip(keys, keys[1:]):
        if t <= b["t"]:
            x = (t - a["t"]) / (b["t"] - a["t"])
            return a["v"] + (b["v"] - a["v"]) * _ease(b.get("ease"), x)
    return keys[-1]["v"]


def flatten(p: dict, t: float = 0.0) -> dict:
    out = {}
    for g, v in p.items():
        if isinstance(v, dict):
            for k, x in v.items():
                out[f"{g}.{k}"] = eval_track(x, t)
        else:
            out[g] = eval_track(v, t)
    return out


def parse_area(area: str):
    """'left' / 'centre' / 'box:x,y,w,h' / 'none' -> (box or None, which hub position to use)."""
    if area.startswith("box:"):
        box = tuple(float(x) for x in area[4:].split(","))
        return box, ("left" if box[0] + box[2] / 2 < 0.5 else "right")
    if area in AREAS:
        return AREAS[area], ("centre" if area in ("center", "title") else area)
    if area == "none":
        return None, "none"
    raise ValueError(f"zone {area!r} is not none/left/right/centre/title/box:x,y,w,h")


def resolve(p: dict, aspect: float, t: float = 0.0):
    """Evaluate tracks at t and fill in the computed values (zone box, hub position).

    Returns (float64 array in NAMES order, flat dict with the resolved values).
    """
    f = flatten(p, t)
    area = str(f["safe.area"]).lower()
    box, hub_key = parse_area(area)

    if box:
        x, y, w, h = box
        f["safe.cx"] = (x + w / 2 - 0.5) * aspect
        f["safe.cy"] = y + h / 2 - 0.5
        f["safe.hw"] = w / 2 * aspect
        f["safe.hh"] = h / 2
        f["safe.on"] = 1.0
    else:
        f.update({"safe.cx": 0.0, "safe.cy": 0.0, "safe.hw": 1.0, "safe.hh": 1.0, "safe.on": 0.0})

    # the tone zone (where the slide look dims and rolls off highlights) follows the pattern zone unless set
    tone = f.get("safe.tone_area")
    tbox = parse_area(str(tone).lower())[0] if tone else box
    if tbox:
        x, y, w, h = tbox
        f["safe.tcx"] = (x + w / 2 - 0.5) * aspect
        f["safe.tcy"] = y + h / 2 - 0.5
        f["safe.thw"] = w / 2 * aspect
        f["safe.thh"] = h / 2
        f["safe.ton"] = 1.0
    else:
        f.update({"safe.tcx": 0.0, "safe.tcy": 0.0, "safe.thw": 1.0, "safe.thh": 1.0, "safe.ton": 0.0})

    hx, hy = HUBS[hub_key]
    if f["fold.cx"] is None:
        f["fold.cx"] = hx
    if f["fold.cy"] is None:
        f["fold.cy"] = hy
    mode = str(f["fold.mode"]).lower()
    if mode not in ("polar", "frame"):
        raise ValueError(f"fold.mode: {mode!r} is not polar/frame")
    if mode == "frame" and not box:
        raise ValueError("fold.mode=frame needs a calm zone (safe.area is none)")
    f["fold.mode"] = 1.0 if mode == "frame" else 0.0
    if f["calm.zoom"] is None:
        f["calm.zoom"] = 0.75 if mode == "frame" else 0.0
    if f["core.radius"] is None:
        f["core.radius"] = 0.45 if mode == "frame" else 0.10
    if f["fold.seam"] is None:
        # the squeezed wedge goes on the side of the hub facing away from the calm zone
        if mode == "frame":
            f["fold.seam"] = 0.0 if f["safe.cx"] <= 0 else 180.0
        elif box:
            f["fold.seam"] = math.degrees(math.atan2(f["fold.cy"] - f["safe.cy"], f["fold.cx"] - f["safe.cx"]))
        else:
            f["fold.seam"] = 0.0
    f["time"] = t
    arr = [float(f[n]) for n in NAMES]
    return np.array(arr, dtype="float64"), f
