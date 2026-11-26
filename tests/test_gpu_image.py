"""Whole-image parity: the shader's frame against kaleido's CPU render (map + pyramid + grade).

The CPU filters with a Gaussian pyramid, the Jacobian footprint and Catmull-Rom; the shader with
hardware trilinear mips (K_AA=1) or a supersampled footprint at level 0 (K_AA=2). The geometry is
the same (test_gpu_parity), so what this measures is filtering. G1/G3 in live-kaleido.md §10 set the
bar at p99 <= 28-32/255; a wrong wrap mode or flip lands near 95/255 and fails.
"""

from __future__ import annotations

import os
from pathlib import Path

import cv2
import numpy as np
import pytest

import gpu_ref as R
from gpu import gen_shader
from gpu.testcard import card
from kaleido import params as pm
from kaleido.grade import grade
from kaleido.render_cpu import Pyramid, linear_to_srgb, srgb_to_linear, render_linear

PHOTO = Path(os.environ.get("KALEIDO_TEST_PHOTO", "tests/data/photo.jpg"))  # optional: any photo; the photo cases skip without one


def bars(w=1024, h=576) -> np.ndarray:
    """Hard edges everywhere: colour bars, a fine checker, a gradient, a circle."""
    im = np.zeros((h, w, 3), np.uint8)
    cols = [(255, 255, 255), (255, 255, 0), (0, 255, 255), (0, 255, 0), (255, 0, 255), (255, 0, 0), (0, 0, 255), (20, 20, 20)]
    for i, c in enumerate(cols):
        im[: h // 2, i * w // 8:(i + 1) * w // 8] = c
    yy, xx = np.mgrid[0:h // 2, 0:w]
    im[h // 2:, : w // 2] = (((xx[:, : w // 2] // 8 + yy[:, : w // 2] // 8) % 2) * 255)[..., None]
    im[h // 2:, w // 2:, 0] = np.linspace(0, 255, w - w // 2)[None, :].astype(np.uint8)
    im[h // 2:, w // 2:, 2] = 128
    cv2.circle(im, (3 * w // 4, 3 * h // 4), h // 6, (255, 200, 40), -1)
    return im


def cpu_frame(p: dict, rgb8: np.ndarray, W: int, H: int, seed: int = R.SEED) -> np.ndarray:
    lin = srgb_to_linear(rgb8.astype(np.float32) / 255.0).astype(np.float32)
    pyr = Pyramid(lin)
    P, flat = pm.resolve(p, W / H)
    out, m = render_linear(pyr, P, seed, W, H, flat["render.sharp"], 0.0)
    out, _ = grade(out, m, p["grade"], None)
    return np.clip(np.rint(linear_to_srgb(out) * 255.0), 0, 255).astype(np.uint8)


def gpu_frame(p: dict, rgb8: np.ndarray, W: int, H: int, aa: int, seed: int = R.SEED, srgb: bool = False) -> np.ndarray:
    text = gen_shader.shader(p, target="harness", aa=aa, seed=seed, srgb_texture=srgb)
    return R.host().render(text, rgb8, W, H, R.uniforms(p), mipmaps=(aa == 1), srgb=srgb)


def diff_stats(a: np.ndarray, b: np.ndarray) -> tuple[float, float]:
    d = np.abs(a.astype(np.float64) - b.astype(np.float64)).max(axis=2)
    return float(d.mean()), float(np.percentile(d, 99))


SOURCES = {"bars": bars, "card": lambda: card(1024, 576)}  # gpu/testcard.py: every patch labelled
if PHOTO.exists():
    SOURCES["photo"] = lambda: cv2.cvtColor(cv2.resize(cv2.imread(str(PHOTO)), (1536, 864), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2RGB)


def blurred(a: np.ndarray, sigma: float = 2.0) -> np.ndarray:
    return cv2.GaussianBlur(a.astype(np.float32), (0, 0), sigma)


def ground_truth(p: dict, rgb8: np.ndarray, W: int, H: int, s: int = 4) -> np.ndarray:
    """4x4 supersampled, unfiltered, area-averaged in linear light: what a pixel 'should' show."""
    big = gpu_frame(p, rgb8, W * s, H * s, aa=0, srgb=True)
    lin = cv2.resize(srgb_to_linear(big.astype(np.float32) / 255.0), (W, H), interpolation=cv2.INTER_AREA)
    return np.clip(np.rint(linear_to_srgb(lin) * 255.0), 0, 255).astype(np.uint8)


KNOWN = {  # measured, explained, and recorded in gpu/ACCEPTANCE.md; strict, so a fix shows up as XPASS
    ("geometry", "card", 2): "test card's black-on-white text: AA 2 is crisper than the CPU pyramid (p99 27 > 24)",
    ("aa", "card", "vimix"): "stock Vimix filters in gamma space: on the card's text edges p99 54 > 28 "
                             "(patched Vimix and kaleido-live: 14)",
}


def _known(*key):
    return pytest.mark.xfail(reason=KNOWN[key], strict=True) if key in KNOWN else ()


@pytest.mark.parametrize("source,aa", [pytest.param(s, a, marks=_known("geometry", s, a)) for s in SOURCES for a in (1, 2)])
def test_frame_geometry_matches_cpu(source, aa):
    """Blurred, most of the filtering-style difference goes and geometry and tone remain.

    Not all of it goes: where the fold compresses the photo the CPU blurs more than sigma 2 (its
    pyramid + render.sharp=0.5), and K_AA=2 stays crisper. Geometry itself is pinned far tighter by
    test_gpu_parity (uv median ~4e-4 px); this test catches tone, colour and gross mapping errors."""
    W, H = 640, 360
    rgb8 = SOURCES[source]()
    p = R.params()
    cpu = cpu_frame(p, rgb8, W, H)
    gpu = gpu_frame(p, rgb8, W, H, aa, srgb=True)
    d = np.abs(blurred(cpu) - blurred(gpu)).max(axis=2)
    print(f"{source} aa={aa}: blurred diff mean {d.mean():.2f} p99 {np.percentile(d, 99):.1f} /255")
    assert d.mean() < 6.0 and np.percentile(d, 99) < 24.0


HOSTS = {  # what the shader is given in each host
    "vimix": dict(aa=2, mipmaps=False, srgb=False),          # stock Vimix 0.9 clone: RGB8, no mips
    "vimix-patched": dict(aa=3, mipmaps=True, srgb=True),    # ~/src/vimix kaleido-live: mipmapped sRGB copy
    "live": dict(aa=2, mipmaps=False, srgb=True),            # kaleido-live (gpu/live.py)
}


@pytest.mark.parametrize("source,host", [pytest.param(s, h, marks=_known("aa", s, h)) for s in SOURCES for h in HOSTS])
def test_aa_against_ground_truth(source, host):
    """G3 (live-kaleido.md §10): within p99 28/255 of a supersampled reference, and no worse than
    the CPU renderer is against the same reference."""
    W, H = 640, 360
    h = HOSTS[host]
    rgb8 = SOURCES[source]()
    p = R.params()
    gt = ground_truth(p, rgb8, W, H, s=8)
    cpu_mean, _ = diff_stats(cpu_frame(p, rgb8, W, H), gt)
    text = gen_shader.shader(p, target="harness", aa=h["aa"], srgb_texture=h["srgb"])
    out = R.host().render(text, rgb8, W, H, R.uniforms(p), mipmaps=h["mipmaps"], srgb=h["srgb"])
    mean, p99 = diff_stats(out, gt)
    print(f"{source} {host}: vs ground truth mean {mean:.2f} p99 {p99:.1f} (CPU mean {cpu_mean:.2f})")
    assert p99 <= 28.0 and mean <= cpu_mean + 0.5


def test_wrong_wrap_would_fail():
    """The test discriminates: the same frame with clamp instead of mirror addressing is far off."""
    W, H = 640, 360
    rgb8 = bars()
    p = R.params(["src.scale=2.5"])  # sample well outside the source so the wrap mode matters
    cpu = cpu_frame(p, rgb8, W, H)
    text = gen_shader.shader(p, target="harness", aa=1).replace(
        "return mix(t, 2.0 - t, step(1.0, t));", "return clamp((uv + 0.5) / src, 0.0, 1.0);")
    assert text != gen_shader.shader(p, target="harness", aa=1), "the mirror line moved: update this test"
    bad = R.host().render(text, rgb8, W, H, R.uniforms(p))
    good = gpu_frame(p, rgb8, W, H, 1)
    print(f"mirror {diff_stats(cpu, good)[0]:.2f} vs clamp {diff_stats(cpu, bad)[0]:.2f}")
    assert diff_stats(cpu, bad)[0] > 3 * diff_stats(cpu, good)[0]


def test_mix_zero_is_the_input():
    W, H = 320, 180
    rgb8 = cv2.resize(bars(), (W, H), interpolation=cv2.INTER_AREA)
    p = R.params()
    u = R.uniforms(p) | {"fold_mix": 0.0}
    text = gen_shader.shader(p, target="harness", aa=1)
    out = R.host().render(text, rgb8, W, H, u)
    assert np.abs(out.astype(int) - rgb8.astype(int)).max() <= 1


def test_mix_shape_six_keeps_the_zone():
    """mix_shape 6 at half mix: the fold has arrived outside the zone (m~0) before inside it (m~1)."""
    W, H = 320, 180
    p = R.params()
    u = R.uniforms(p) | {"fold_mix": 0.5, "mix_shape": 6.0}
    text = "#define KALEIDO_NO_MAIN\n" + gen_shader.shader(p, target="harness") + """
void mainImage(out vec4 o, in vec2 fc) {
    KMap k = kaleido_map(fc, iResolution.xy, iChannelResolution[0].xy, iTime);
    o = vec4(k_mix_weight(k, iResolution.x / iResolution.y, vec3(0.5), vec3(0.5)), k.m, 0.0, 1.0);
}"""
    out = R.host().render(text, np.zeros((64, 64, 3), np.uint8), W, H, u, dtype="f4", components=4, mipmaps=False)
    w, m = out[..., 0], out[..., 1]
    assert w[m < 0.05].mean() > 0.9 and w[m > 0.95].mean() < 0.1


def test_mix_shape_four_is_a_luma_key():
    """4: the input's black is see-through to the fold, its bright parts cover it, scaled by fold_mix; the
    key is crisp (nothing half-way at the ends)."""
    p = R.params()
    text = "#define KALEIDO_NO_MAIN\n" + gen_shader.shader(p, target="harness") + """
void mainImage(out vec4 o, in vec2 fc) {
    KMap k = kaleido_map(fc, iResolution.xy, iChannelResolution[0].xy, iTime);
    float a = iResolution.x / iResolution.y;
    vec3 dark = vec3(0.02), mid = vec3(0.5), bright = vec3(0.9);
    o = vec4(k_mix_weight(k, a, mid, dark), k_mix_weight(k, a, mid, bright),   // fold mid over dark / bright input
             k_mix_weight(k, a, bright, mid), k_mix_weight(k, a, dark, mid));  // fold brighter / darker
}"""
    for shape in (4.0,):
        for mix in (1.0, 0.5):
            u = R.uniforms(p) | {"fold_mix": mix, "mix_shape": shape}
            out = R.host().render(text, np.zeros((64, 64, 3), np.uint8), 32, 18, u, dtype="f4", components=4,
                                  mipmaps=False)
            w = out.reshape(-1, 4).mean(0)
            if shape == 4.0:
                assert np.allclose(w[:2], [mix, 0.0], atol=1e-5)
            else:
                assert np.allclose(w[2:], [mix, 0.0], atol=1e-5)


@pytest.mark.parametrize("shape, both", [(1.0, [0.8, 0.4, 0.2]), (5.0, [0.6, 0.4, 0.2])])
def test_mix_shapes_one_and_five_add_both_images(shape, both):
    """1 screen, 5 lighten (per-channel max): fold alone at fold_mix 1, the input alone at 0, both at full
    strength at 0.5."""
    p = R.params()
    text = "#define KALEIDO_NO_MAIN\n" + gen_shader.shader(p, target="harness") + """
void mainImage(out vec4 o, in vec2 fc) {
    KMap k = kaleido_map(fc, iResolution.xy, iChannelResolution[0].xy, iTime);
    o = vec4(k_mix(k, iResolution.x / iResolution.y, vec3(0.6, 0.0, 0.2), vec3(0.5, 0.4, 0.0)), 1.0);
}"""
    for mix, want in ((1.0, [0.6, 0.0, 0.2]), (0.0, [0.5, 0.4, 0.0]), (0.5, both)):
        u = R.uniforms(p) | {"fold_mix": mix, "mix_shape": shape}
        out = R.host().render(text, np.zeros((64, 64, 3), np.uint8), 32, 18, u, dtype="f4", components=4,
                              mipmaps=False)
        assert np.allclose(out[..., :3].reshape(-1, 3).mean(0), want, atol=1e-5)
