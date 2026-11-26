"""Property 8: every live control is continuous in the shader, swept across its whole knob range.

Same pop detector as tests/test_continuity.py (a single-frame spike against its neighbours),
run on the shader with the uniforms a controller would send. A stepped control (mix_shape) is
exempt by design. Also: time (warp.speed > 0) must flow without pops.
"""

from __future__ import annotations

import cv2
import numpy as np
import pytest

import gpu_ref as R
from gpu import gen_shader, spec

W, H, FRAMES = 192, 108, 80


@pytest.fixture(scope="module")
def src():
    rng = np.random.default_rng(3)
    img = rng.random((256, 384, 3)).astype(np.float32)
    img = cv2.GaussianBlur(img, (0, 0), 6)
    img = (img - img.min()) / (img.max() - img.min())
    return (img * 255).astype(np.uint8)


@pytest.fixture(scope="module")
def setup():
    p = R.params()
    return gen_shader.shader(p, target="harness", aa=2), R.uniforms(p)


def pop_ratio(fr):
    d = np.array([np.abs(a - b).mean() for a, b in zip(fr, fr[1:])])
    floor = 0.02 * d.max()
    r = 0.0
    for i in range(len(d)):
        nb = np.concatenate([d[max(0, i - 4):i], d[i + 1:i + 5]])
        r = max(r, d[i] / max(np.median(nb), floor, 1e-6))
    return r


SWEEPS = [c for c in spec.CONTROLS if c.curve != "step"]


@pytest.mark.parametrize("ctl", SWEEPS, ids=[c.name for c in SWEEPS])
def test_control_has_no_pops(src, setup, ctl):
    text, base = setup
    if ctl.curve == "log":
        vals = np.geomspace(max(ctl.lo, 1e-3), ctl.hi, FRAMES)
    else:
        vals = np.linspace(ctl.lo, ctl.hi, FRAMES)
    fr = [R.host().render(text, src, W, H, base | {ctl.glsl: float(v)}, time=2.0).astype(np.float32) for v in vals]
    r = pop_ratio(fr)
    print(f"{ctl.name:14s} {ctl.lo}->{ctl.hi}: pop ratio {r:.2f}")
    assert r < 3.0


def test_time_flows(src, setup):
    text, base = setup
    u = base | {"warp_speed": 0.5}
    fr = [R.host().render(text, src, W, H, u, time=t).astype(np.float32) for t in np.linspace(0, 4, FRAMES)]
    r = pop_ratio(fr)
    print(f"time 0->4 s at warp.speed 0.5: pop ratio {r:.2f}")
    assert r < 3.0
