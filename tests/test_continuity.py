"""Smoothness: sweep each parameter at constant speed and look for single-frame pops.

For a sweep at constant speed the frame-to-frame difference should be roughly steady. A pop
shows up as one frame whose difference is far above its neighbours. Run with `uv run pytest -s`
to see the ratios.
"""

import cv2
import numpy as np
import pytest

from kaleido import params as pm
from kaleido.grade import encode, grade
from kaleido.render_cpu import Pyramid, render_linear

W, H, FRAMES = 192, 108, 80


@pytest.fixture(scope="module")
def pyr():
    rng = np.random.default_rng(3)
    img = rng.random((256, 384, 3)).astype(np.float32)
    img = cv2.GaussianBlur(img, (0, 0), 6)
    img = (img - img.min()) / (img.max() - img.min())
    return Pyramid(img)


def frames(pyr, key, a, b, safe="left"):
    out = []
    for v in np.linspace(a, b, FRAMES):
        p = pm.load_preset(None)
        p["safe"]["area"] = safe
        pm.set_path(p, key, float(v))
        P, fl = pm.resolve(p, W / H)
        lin, m = render_linear(pyr, P, 1, W, H, fl["render.sharp"], fl["render.unsharp"])
        lin, _ = grade(lin, m, p["grade"])
        out.append(encode(lin, 0).astype(np.float32))
    return out


def pop_ratio(fr):
    """Largest frame-to-frame change relative to its neighbours' median.

    Local, so parameters whose effect grows (a disc getting bigger) pass as the smooth ramps
    they are, while a one-frame spike stands out. The floor stops the near-zero first frames
    from dominating.
    """
    d = np.array([np.abs(a - b).mean() for a, b in zip(fr, fr[1:])])
    floor = 0.02 * d.max()
    r = 0.0
    for i in range(len(d)):
        nb = np.concatenate([d[max(0, i - 4):i], d[i + 1:i + 5]])
        r = max(r, d[i] / max(np.median(nb), floor, 1e-6))
    return r


SWEEPS = [
    ("fold.n", 5.0, 8.0),
    ("fold.rot", 0.0, 60.0),
    ("fold.soft", 0.0, 0.6),
    ("view.logzoom", -0.5, 0.5),
    ("warp.amp", 0.0, 3.0),
    ("warp.freq", 1.0, 4.0),
    ("warp.oct", 1.0, 4.0),
    ("wedge.rot", 0.0, 12.0),
    ("src.rot", 0.0, 40.0),
    ("src.scale", 0.3, 0.7),
    ("fold.cx", 0.5, 0.8),
    ("core.radius", 0.0, 0.3),
    ("core.wobble", 0.0, 0.6),
]


@pytest.mark.parametrize("key,a,b", SWEEPS)
def test_no_pops(pyr, key, a, b):
    r = pop_ratio(frames(pyr, key, a, b))
    print(f"{key:14s} {a}->{b}: frame diff vs neighbours (max) = {r:.2f}")
    assert r < 3.0


def test_integer_n_is_seamless_across_the_atan2_cut(pyr):
    """At integer N the source coordinate must have no jump along the branch cut."""
    p = pm.load_preset(None)
    p["warp"]["amp"] = 0.0
    p["safe"]["area"] = "none"
    p["fold"]["cx"], p["fold"]["cy"] = 0.0, 0.0
    P, _ = pm.resolve(p, 16 / 9)
    from kaleido.mapping import build_maps
    maps = np.empty((540, 960, 8), np.float32)
    build_maps(960, 540, P, 1, pyr.src_w, pyr.src_h, maps)
    row = maps[270 + 2, :400, 0]  # just below the horizontal cut, left of the hub
    above = maps[270 - 3, :400, 0]
    assert np.abs(row - above).max() < 0.1 * pyr.src_w  # same neighbourhood, no jump


def test_tone_zone_changes_tone_not_pattern(pyr):
    """safe.tone_area moves where the slide look dims, without moving the pattern."""
    from kaleido.mapping import build_maps

    def maps_for(tone):
        p = pm.load_preset(None)
        p["safe"]["area"] = "left"
        p["safe"]["tone_area"] = tone
        P, _ = pm.resolve(p, 16 / 9)
        out = np.empty((108, 192, 8), np.float32)
        build_maps(192, 108, P, 1, pyr.src_w, pyr.src_h, out)
        return out

    a, b = maps_for(None), maps_for("centre")
    assert np.array_equal(a[..., 5], a[..., 7])  # default: the tone zone is the pattern zone
    assert np.array_equal(a[..., 0:2], b[..., 0:2])  # the pattern does not move
    assert not np.array_equal(a[..., 7], b[..., 7])  # the tone mask does
    assert b[54, 130, 7] > 0.9 and a[54, 130, 7] < 0.3  # right of the middle: quiet only with tone_area=centre
