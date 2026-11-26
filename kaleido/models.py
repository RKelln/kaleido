"""Optional AI models (OpenModelDB-style .pth / .safetensors), loaded with spandrel.

  --upscale MODEL   sharpen/enlarge the SOURCE once, before it goes into the kaleidoscope.
                    Cached on disk, so a source is only ever processed once per model.
  --post MODEL      a 1x deblur model run on the finished picture (stills).

Why the source and not every frame: a generative model invents slightly different detail each
time it runs, which flickers in video; run once on the source it is stable for any animation.

Needs the extra install:  uv sync --extra models   (or: uv run --extra models kaleido ...)
Model files go in tools/kaleido/models/ (not committed; check each model's licence before
using its output in TPL material).
"""

from __future__ import annotations

import hashlib
import sys
import time
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
MODEL_DIR = ROOT / "models"
CACHE_DIR = ROOT / ".cache" / "upscale"
_LOADED: dict = {}


def find_model(name: str) -> Path:
    p = Path(name)
    if p.exists():
        return p
    for ext in ("", ".safetensors", ".pth"):
        q = MODEL_DIR / (name + ext)
        if q.exists():
            return q
    norm = lambda s: s.lower().replace("_", "-")  # 1x_ArtClarity and 1x-ArtClarity are the same name
    files = [f for f in MODEL_DIR.rglob("*") if f.suffix in (".pth", ".safetensors")]
    exact = [f for f in files if norm(f.stem) == norm(name)]
    part = [f for f in files if norm(name) in norm(f.stem)]
    hits = sorted(exact or part, key=lambda f: len(f.name))
    if hits:
        return hits[0]
    have = ", ".join(sorted(f.stem for f in files)) or "none"
    raise SystemExit(f"model {name!r} not found (looked for a path, then in {MODEL_DIR}/). Have: {have}")


def _torch():
    try:
        import spandrel
        import torch
    except ImportError:
        raise SystemExit("AI models need the extra install:  uv sync --extra models   (or: uv run --extra models kaleido ...)")
    return torch, spandrel


def load(path: Path, device: str):
    key = (str(path), device)
    if key not in _LOADED:
        torch, spandrel = _torch()
        dev = device
        if dev == "auto":
            dev = "cuda" if torch.cuda.is_available() else "cpu"
        desc = spandrel.ModelLoader().load_from_file(str(path))
        desc.model.eval()
        desc.to(torch.device(dev))
        _LOADED[key] = (desc, torch.device(dev))
    return _LOADED[key]


def _ramp(n: int, ramp: int, lo_edge: bool, hi_edge: bool) -> np.ndarray:
    """Blend weight across a tile, fading at interior edges only (image borders stay at 1)."""
    w = np.ones(n, np.float32)
    r = min(ramp, n // 2)
    if r > 0:
        t = (np.arange(r, dtype=np.float32) + 0.5) / r
        if not lo_edge:
            w[:r] = t
        if not hi_edge:
            w[n - r:] = t[::-1]
    return w


def run(srgb: np.ndarray, model_name: str, tile: int, overlap: int, device: str, label: str,
        backend: str = "torch", fp16: bool = True) -> np.ndarray:
    """Run a model over an sRGB float32 image in [0,1], tiled with feathered overlap.
    backend "vulkan" runs 1x RRDBNet models on the GPU through ncnn (see vk.py)."""
    if backend == "vulkan":
        from . import vk
        scale, infer = vk.load(find_model(model_name), fp16)
    else:
        torch, _ = _torch()
        desc, dev = load(find_model(model_name), device)
        scale = int(desc.scale)

        def infer(patch):
            inp = torch.from_numpy(np.ascontiguousarray(patch.transpose(2, 0, 1)))[None].to(dev)
            with torch.inference_mode():
                return desc.model(inp)[0].clamp(0, 1).cpu().numpy().transpose(1, 2, 0)
    h, w, _ = srgb.shape
    step = max(tile - 2 * overlap, 16)
    ys = list(range(0, max(h - 2 * overlap, 1), step)) or [0]
    xs = list(range(0, max(w - 2 * overlap, 1), step)) or [0]
    out = np.zeros((h * scale, w * scale, 3), np.float32)
    acc = np.zeros((h * scale, w * scale), np.float32)
    n, t0 = len(ys) * len(xs), time.time()
    i = 0
    for y in ys:
        for x in xs:
            y0, x0 = min(y, max(h - tile, 0)), min(x, max(w - tile, 0))
            y1, x1 = min(y0 + tile, h), min(x0 + tile, w)
            patch = srgb[y0:y1, x0:x1]
            ph, pw = patch.shape[:2]
            pad_h, pad_w = max(16 - ph, 0), max(16 - pw, 0)
            if pad_h or pad_w:
                patch = np.pad(patch, ((0, pad_h), (0, pad_w), (0, 0)), mode="reflect")
            res = np.clip(infer(patch), 0.0, 1.0)[: ph * scale, : pw * scale]
            wy = _ramp(ph * scale, overlap * scale, y0 == 0, y1 == h)
            wx = _ramp(pw * scale, overlap * scale, x0 == 0, x1 == w)
            wt = wy[:, None] * wx[None, :]
            out[y0 * scale:y1 * scale, x0 * scale:x1 * scale] += res * wt[..., None]
            acc[y0 * scale:y1 * scale, x0 * scale:x1 * scale] += wt
            i += 1
            el = time.time() - t0
            print(f"\r{label}: tile {i}/{n}  {el:.0f}s elapsed, ~{el / i * (n - i):.0f}s left   ", end="", file=sys.stderr, flush=True)
    print(file=sys.stderr)
    return out / np.maximum(acc, 1e-6)[..., None]


def upscale_source(srgb8_rgb: np.ndarray, image_path: str, model_name: str, from_px: int, max_px: int,
                   tile: int, device: str) -> np.ndarray:
    """Upscale the (already border-cropped) source. Returns sRGB uint8. Cached on disk."""
    mpath = find_model(model_name)
    h = hashlib.sha1()
    h.update(srgb8_rgb.tobytes()[:: max(srgb8_rgb.size // 2_000_000, 1)])  # cheap fingerprint of the pixels
    h.update(f"{srgb8_rgb.shape}|{mpath.name}|{mpath.stat().st_size}|{from_px}|{max_px}|{tile}".encode())
    cache = CACHE_DIR / f"{Path(image_path).stem[:30]}_{h.hexdigest()[:12]}.png"
    if cache.exists():
        print(f"upscaled source from cache: {cache.name}", file=sys.stderr)
        return cv2.cvtColor(cv2.imread(str(cache)), cv2.COLOR_BGR2RGB)

    im = srgb8_rgb
    long = max(im.shape[:2])
    if long > from_px:  # shrink first: the result only needs to reach about max_px
        k = from_px / long
        im = cv2.resize(im, (round(im.shape[1] * k), round(im.shape[0] * k)), interpolation=cv2.INTER_AREA)
    srgb = im.astype(np.float32) / 255.0
    res = run(srgb, model_name, tile, max(tile // 8, 8), device, f"upscale {mpath.stem}")
    long = max(res.shape[:2])
    if long > max_px:
        k = max_px / long
        res = cv2.resize(res, (round(res.shape[1] * k), round(res.shape[0] * k)), interpolation=cv2.INTER_AREA)
    out = np.clip(np.rint(res * 255), 0, 255).astype(np.uint8)
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(cache), cv2.cvtColor(out, cv2.COLOR_RGB2BGR))
    return out


def post_process(lin: np.ndarray, model_name: str, strength: float, tile: int, device: str,
                 backend: str = "torch", fp16: bool = True) -> np.ndarray:
    """Run a 1x model on a finished linear-light picture; `strength` mixes it with the original."""
    from .render_cpu import linear_to_srgb, srgb_to_linear
    srgb = linear_to_srgb(lin).astype(np.float32)
    res = run(srgb, model_name, tile, max(tile // 16, 8), device,
              f"post {Path(model_name).stem} ({backend})", backend, fp16)
    out = srgb_to_linear(res).astype(np.float32)
    return lin + strength * (out - lin) if strength < 1 else out
