"""CPU renderer: build the source pyramid, run the coordinate map, sample, grade.

The map gives each output pixel a source coordinate. The footprint of that pixel in the source
(from finite differences of the map) picks a pyramid level, so heavily compressed regions
(near the hub, in the folds) are averaged instead of aliasing. The calm zone adds a level
bias, which simplifies the picture there instead of blurring a finished image.
Everything up to the final encode is float32 linear light.
"""

from __future__ import annotations

import math

import cv2
import numpy as np
from numba import njit, prange

from . import params as pm
from .mapping import build_maps


def srgb_to_linear(x: np.ndarray) -> np.ndarray:
    return np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, 0.0, 1.0)
    return np.where(x <= 0.0031308, 12.92 * x, 1.055 * x ** (1 / 2.4) - 0.055)


def crop_borders(im: np.ndarray, dark: int = 12, inset: int = 3) -> np.ndarray:
    """Trim black letterbox / pillarbox bars: a bar would otherwise get folded into the pattern."""
    lit = im.max(axis=2) > dark
    rows = np.where(lit.mean(axis=1) > 0.05)[0]
    cols = np.where(lit.mean(axis=0) > 0.05)[0]
    if len(rows) == 0 or len(cols) == 0:
        return im
    h, w = lit.shape
    # the inset trims the soft edge of a bar, so only on a side that has one: an image without bars is
    # left exactly as it is (it used to lose 3 px per side, so stills and the live shader differed)
    y0 = rows[0] + inset if rows[0] > 0 else 0
    y1 = rows[-1] - inset + 1 if rows[-1] < h - 1 else h
    x0 = cols[0] + inset if cols[0] > 0 else 0
    x1 = cols[-1] - inset + 1 if cols[-1] < w - 1 else w
    return im[y0:y1, x0:x1] if y1 - y0 > 16 and x1 - x0 > 16 else im


def load_source(path: str, upscale: str | None = None, upscale_from: int = 1024,
                source_max: int = 4096, tile: int = 128, device: str = "auto") -> np.ndarray:
    """Read the source, trim black bars, optionally AI-upscale it, return linear float32 RGB."""
    im = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if im is None:
        raise SystemExit(f"cannot read image: {path}")
    im = crop_borders(im)
    if upscale:
        from .models import upscale_source
        rgb8 = upscale_source(cv2.cvtColor(im, cv2.COLOR_BGR2RGB), str(path), upscale, upscale_from, source_max, tile, device)
        im = cv2.cvtColor(rgb8, cv2.COLOR_RGB2BGR)
    elif max(im.shape[:2]) > source_max:
        k = source_max / max(im.shape[:2])
        im = cv2.resize(im, (round(im.shape[1] * k), round(im.shape[0] * k)), interpolation=cv2.INTER_AREA)
    rgb = cv2.cvtColor(im, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    return srgb_to_linear(rgb).astype(np.float32)


class Pyramid:
    """Gaussian pyramid packed into one flat array so numba can index it."""

    def __init__(self, lin_rgb: np.ndarray):
        levels = [np.ascontiguousarray(lin_rgb)]
        while min(levels[-1].shape[:2]) > 4:
            levels.append(cv2.pyrDown(levels[-1]))
        self.n = len(levels)
        self.hs = np.array([lv.shape[0] for lv in levels], dtype=np.int64)
        self.ws = np.array([lv.shape[1] for lv in levels], dtype=np.int64)
        sizes = self.hs * self.ws * 3
        self.offs = np.concatenate([[0], np.cumsum(sizes)[:-1]]).astype(np.int64)
        self.flat = np.concatenate([lv.reshape(-1) for lv in levels]).astype(np.float32)
        self.src_h, self.src_w = int(self.hs[0]), int(self.ws[0])


@njit(cache=True)
def _wrap(i, n):
    """Mirror addressing, so every coordinate is valid and no source edge shows."""
    m = i % (2 * n)
    if m >= n:
        m = 2 * n - 1 - m
    return m


@njit(cache=True)
def _catmull_rom(t):
    t2 = t * t
    t3 = t2 * t
    return -0.5 * t3 + t2 - 0.5 * t, 1.5 * t3 - 2.5 * t2 + 1.0, -1.5 * t3 + 2.0 * t2 + 0.5 * t, 0.5 * t3 - 0.5 * t2


@njit(cache=True)
def _bicubic(flat, off, w, h, x, y):
    """Catmull-Rom: keeps edges crisp where bilinear would soften them when magnifying."""
    x0 = math.floor(x)
    y0 = math.floor(y)
    wx0, wx1, wx2, wx3 = _catmull_rom(x - x0)
    wy0, wy1, wy2, wy3 = _catmull_rom(y - y0)
    r = 0.0
    g = 0.0
    b = 0.0
    for j in range(4):
        yy = _wrap(int(y0) - 1 + j, h)
        wy = wy0 if j == 0 else (wy1 if j == 1 else (wy2 if j == 2 else wy3))
        for i in range(4):
            xx = _wrap(int(x0) - 1 + i, w)
            wx = wx0 if i == 0 else (wx1 if i == 1 else (wx2 if i == 2 else wx3))
            k = off + (yy * w + xx) * 3
            wt = wx * wy
            r += wt * flat[k]
            g += wt * flat[k + 1]
            b += wt * flat[k + 2]
    return max(r, 0.0), max(g, 0.0), max(b, 0.0)


@njit(cache=True)
def _trilinear(flat, offs, ws, hs, nl, u, v, lod):
    lod = min(max(lod, 0.0), nl - 1.0)
    l0 = int(math.floor(lod))
    l1 = min(l0 + 1, nl - 1)
    f = lod - l0
    # cv2.pyrDown puts level-l pixel j on source pixel 2**l * j (same index convention at every level, both axes)
    s0 = 0.5 ** l0
    s1 = 0.5 ** l1
    r0, g0, b0 = _bicubic(flat, offs[l0], ws[l0], hs[l0], u * s0, v * s0)
    if f < 1e-4:
        return r0, g0, b0
    r1, g1, b1 = _bicubic(flat, offs[l1], ws[l1], hs[l1], u * s1, v * s1)
    return r0 + f * (r1 - r0), g0 + f * (g1 - g0), b0 + f * (b1 - b0)


@njit(cache=True)
def _hue(r, g, b, a):
    """Rotate colour about the grey axis (linear light)."""
    c = math.cos(a)
    s = math.sin(a) * 0.5773502691896258
    k = (1.0 - c) / 3.0
    nr = (c + k) * r + (k - s) * g + (k + s) * b
    ng = (k + s) * r + (c + k) * g + (k - s) * b
    nb = (k - s) * r + (k + s) * g + (c + k) * b
    return max(nr, 0.0), max(ng, 0.0), max(nb, 0.0)


@njit(parallel=True, cache=True)
def _sample(flat, offs, ws, hs, nl, maps, lod, soften, out):
    height, width = maps.shape[0], maps.shape[1]
    for row in prange(height):
        for col in range(width):
            bias = soften * maps[row, col, 5]
            r, g, b = _trilinear(flat, offs, ws, hs, nl, maps[row, col, 0], maps[row, col, 1], lod[row, col] + bias)
            r, g, b = _hue(r, g, b, maps[row, col, 6])
            out[row, col, 0] = r
            out[row, col, 1] = g
            out[row, col, 2] = b


def _footprint_lod(u: np.ndarray, v: np.ndarray, sharp: float) -> np.ndarray:
    """Pyramid level from the Jacobian of the map. Blurring by its longest axis (sharp=0) is safe
    but soft wherever the fold compresses one direction; the shortest axis (sharp=1) is crisp."""
    dudy, dudx = np.gradient(u)
    dvdy, dvdx = np.gradient(v)
    f = dudx**2 + dudy**2 + dvdx**2 + dvdy**2
    det = np.abs(dudx * dvdy - dudy * dvdx)
    s1 = np.sqrt(f + 2 * det)
    s2 = np.sqrt(np.maximum(f - 2 * det, 0.0))
    major = (s1 + s2) / 2
    minor = np.abs(s1 - s2) / 2
    lod = (1 - sharp) * np.log2(np.maximum(major, 1.0)) + sharp * np.log2(np.maximum(minor, 1.0))
    return lod.astype(np.float32)


def render_linear(pyr: Pyramid, P: np.ndarray, seed: int, width: int, height: int,
                  sharp: float = 0.5, unsharp: float = 0.0):
    """Returns (linear RGB float32 HxWx3, tone-zone mask float32 HxW)."""
    maps = np.empty((height, width, 8), dtype=np.float32)
    build_maps(width, height, P, seed, pyr.src_w, pyr.src_h, maps)
    lod = _footprint_lod(maps[..., 0], maps[..., 1], sharp)
    out = np.empty((height, width, 3), dtype=np.float32)
    _sample(pyr.flat, pyr.offs, pyr.ws, pyr.hs, pyr.n, maps, lod, float(P[pm.I_CALM_SOFTEN]), out)
    if unsharp > 0:
        blur = cv2.GaussianBlur(out, (0, 0), 1.1 * height / 1080)
        out = np.maximum(out + unsharp * (out - blur), 0.0)
    return out, np.ascontiguousarray(maps[..., 7])  # the tone-zone mask (the pattern's own mask is channel 5)
