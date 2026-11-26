"""Slide treatment: tone, the calm-zone simplification of contrast, legibility check, encode.

All in linear light until the final sRGB encode. The legibility check looks only at the calm
zone, using the WCAG contrast ratio against white or black text.
"""

from __future__ import annotations

import cv2
import numpy as np

from .render_cpu import linear_to_srgb

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def luminance(rgb: np.ndarray) -> np.ndarray:
    return rgb @ LUMA


def contrast_white(y: float) -> float:
    return 1.05 / (y + 0.05)


def contrast_black(y: float) -> float:
    return (y + 0.05) / 0.05


def zone_stats(rgb: np.ndarray, m: np.ndarray) -> dict | None:
    sel = m > 0.5
    if sel.sum() < 100:
        return None
    y = luminance(rgb)[sel]
    y95, y05 = float(np.percentile(y, 95)), float(np.percentile(y, 5))
    return {
        "y95": y95,
        "y05": y05,
        "white_text": contrast_white(y95),
        "black_text": contrast_black(y05),
    }


def ambient_tint(rgb: np.ndarray, amount: float, sigma_frac: float) -> np.ndarray:
    """Give neutral (grey/white) areas the colour of their surroundings, like ambient light.

    The colour of each pixel is its chromaticity (rgb / luminance). Chromaticity is blurred with
    the saturated pixels as the weight, so colour spreads outwards from colourful areas into the
    neutral ones. Each neutral pixel then takes that colour at its OWN luminance, so brightness
    and structure are unchanged (the contrast against text does not move); only the tint does.
    """
    h, w, _ = rgb.shape
    y = luminance(rgb)
    mx, mn = rgb.max(axis=2), rgb.min(axis=2)
    sat = (mx - mn) / np.maximum(mx, 1e-6)
    chroma = rgb / np.maximum(y, 1e-4)[..., None]  # relative colour, 1 = neutral
    s = 4  # blur at quarter size: it is a soft field, and this keeps 4K cheap
    sm = (max(w // s, 1), max(h // s, 1))
    wt = cv2.resize(sat.astype(np.float32), sm, interpolation=cv2.INTER_AREA)
    num = cv2.resize((chroma * sat[..., None]).astype(np.float32), sm, interpolation=cv2.INTER_AREA)
    sigma = max(sigma_frac * h / s, 1.0)
    num = cv2.GaussianBlur(num, (0, 0), sigma)
    wt = cv2.GaussianBlur(wt, (0, 0), sigma)
    field = num / np.maximum(wt, 0.02)[..., None]
    field = cv2.resize(field, (w, h), interpolation=cv2.INTER_LINEAR)
    wt_full = cv2.resize(wt, (w, h), interpolation=cv2.INTER_LINEAR)
    field = 1.0 + (field - 1.0) * np.clip(wt_full / 0.1, 0, 1)[..., None]  # fade out where no colour is near
    # the field's brightness is arbitrary, so keep only its colour: rescale to unit luminance
    field = field / np.maximum(luminance(field), 1e-4)[..., None]
    dull = (1.0 - sat) ** 2  # neutral pixels take the tint fully, saturated ones keep their own colour
    k = (amount * dull)[..., None]
    return np.maximum(rgb + k * (y[..., None] * field - rgb), 0.0)


def grade(rgb: np.ndarray, m: np.ndarray, g: dict, target: float | None = None, text: str = "light"):
    """Returns (graded linear RGB, report dict)."""
    h, w = m.shape
    y = luminance(rgb)
    mid = float(np.median(y))

    mode = g.get("calm_mode", "flatten")
    if mode == "flatten":
        # contrast flattening inside the zone, on luminance only so colour is kept
        c = g["calm_contrast"] * m
        y_new = mid + (y - mid) * (1.0 - c)
        rgb = rgb * (y_new / np.maximum(y, 1e-6))[..., None]

    ev = g["exposure"] + (g["calm_dim"] * m if mode != "none" and not (mode == "range" and text == "dark") else np.zeros_like(m))
    rgb = rgb * (2.0 ** ev)[..., None]

    if mode == "range" and text == "light":
        # Highlight shoulder inside the zone: luminance above the knee rolls off smoothly towards a
        # ceiling, so nothing competes with the text, while midtones and darks are left alone and
        # colour is kept (RGB is scaled by Y'/Y, not desaturated or flattened).
        ceil = g.get("calm_ceiling") or (1.05 / (target or 4.5) - 0.05)
        knee = g.get("calm_knee", 0.5) * ceil
        y = luminance(rgb)
        over = np.maximum(y - knee, 0.0)
        y_s = np.where(y > knee, knee + (ceil - knee) * (1.0 - np.exp(-over / (ceil - knee))), y)
        y_new = y + m * (y_s - y)
        rgb = rgb * (y_new / np.maximum(y, 1e-6))[..., None]

    if g.get("ambient", 0.0) > 0:
        rgb = ambient_tint(rgb, g["ambient"], g.get("ambient_sigma", 0.06))

    y = luminance(rgb)[..., None]
    calm_desat = g.get("calm_desat")
    desat = g["desat"] if (calm_desat is None or mode == "none") else g["desat"] + (calm_desat - g["desat"]) * m
    desat = desat[..., None] if np.ndim(desat) else desat
    rgb = y + (rgb - y) * (1.0 - desat)

    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    rr = np.hypot((xx - w / 2) / (w / 2), (yy - h / 2) / (h / 2)) / np.sqrt(2)  # 0 centre .. 1 corners

    if g.get("edge_sat", 0.0) > 0:
        # Vibrance towards the edges: saturation grows smoothly with distance from the centre, and
        # more for dull colours than for ones that are already vivid, so greys come alive without
        # the vivid parts blowing out. Luminance is kept (the push is away from the grey axis).
        t = np.clip((rr - g.get("edge_start", 0.35)) / (1.0 - g.get("edge_start", 0.35)), 0, 1)
        w_edge = t * t * (3 - 2 * t)
        mx, mn = rgb.max(axis=2), rgb.min(axis=2)
        dull = 1.0 - (mx - mn) / np.maximum(mx, 1e-6)  # 1 = grey, 0 = fully saturated
        k = 1.0 + g["edge_sat"] * w_edge * dull
        y = luminance(rgb)[..., None]
        rgb = np.maximum(y + (rgb - y) * k[..., None], 0.0)

    if g["vignette"] > 0:
        t = np.clip((rr - 0.35) / 0.65, 0, 1)
        rgb = rgb * (1.0 - g["vignette"] * t * t * (3 - 2 * t))[..., None]

    rgb = np.maximum(rgb, 0.0)
    report = {"gain": 1.0}
    stats = zone_stats(rgb, m)
    if stats and target and text == "light" and mode != "none":
        # largest gain that still gives `target` against white text (only ever darkens)
        gain = min(1.0, (1.05 / target - 0.05) / max(stats["y95"], 1e-6))
        rgb = rgb * (1.0 + np.clip(2.0 * m, 0.0, 1.0) * (gain - 1.0))[..., None]  # full gain wherever the zone is measured (m>0.5), fading out beyond; only inside the zone: the rest of the picture keeps its brightness
        report["gain"] = gain
        stats = zone_stats(rgb, m)
    report["zone"] = stats
    return rgb, report


def encode(rgb: np.ndarray, seed: int = 0) -> np.ndarray:
    """sRGB 8-bit with triangular dither (dark gradients band without it)."""
    rng = np.random.default_rng(seed)
    s = linear_to_srgb(rgb) * 255.0
    s = s + (rng.random(s.shape, dtype=np.float32) - rng.random(s.shape, dtype=np.float32))
    return np.clip(np.rint(s), 0, 255).astype(np.uint8)


def save(path: str, rgb8: np.ndarray, jpeg_quality: int = 95) -> None:
    bgr = cv2.cvtColor(rgb8, cv2.COLOR_RGB2BGR)
    if str(path).lower().endswith((".jpg", ".jpeg")):
        cv2.imwrite(str(path), bgr, [cv2.IMWRITE_JPEG_QUALITY, jpeg_quality])
    else:
        cv2.imwrite(str(path), bgr)
