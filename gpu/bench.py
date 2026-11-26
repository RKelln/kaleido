"""Frame time of the shader on this GPU, headless (GL timer queries, no readback).

    uv run python -m gpu.bench --size 1920x1080 --oct 1 2 3 4 --aa 0 1 2
"""

from __future__ import annotations

import argparse
import statistics

import numpy as np

from . import gen_shader, spec
from .harness import Host


def bench(host: Host, text: str, src: np.ndarray, w: int, h: int, uniforms: dict, iters: int, mipmaps: bool, srgb: bool) -> float:
    ctx = host.ctx
    for _ in range(5):
        host.render(text, src, w, h, uniforms, read=False, mipmaps=mipmaps, srgb=srgb)
    ctx.finish()
    times = []
    for i in range(iters):
        q = ctx.query(time=True)
        with q:
            host.render(text, src, w, h, uniforms, time=i / 60.0, read=False, mipmaps=mipmaps, srgb=srgb)
        times.append(q.elapsed / 1e6)
    return statistics.median(times)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--size", nargs="+", default=["1920x1080"])
    ap.add_argument("--oct", nargs="+", type=float, default=[1, 2, 3, 4])
    ap.add_argument("--aa", nargs="+", type=int, default=[0, 1, 2])
    ap.add_argument("--src", default="1920x1080", help="source texture size")
    ap.add_argument("--iters", type=int, default=60)
    a = ap.parse_args(argv)
    host = Host()
    sw, sh = (int(x) for x in a.src.split("x"))
    src = (np.random.default_rng(0).random((sh, sw, 3)) * 255).astype(np.uint8)
    p = gen_shader.build_params()
    values, _ = gen_shader.resolve_values(p)
    base = {spec.glsl_name(k): v for k, v in values.items()}
    print(f"renderer: {host.ctx.info['GL_RENDERER']}")
    print(f"{'size':>10} {'aa':>3} " + " ".join(f"oct={o:<4g}" for o in a.oct) + "   (median ms, GPU time)")
    for size in a.size:
        w, h = (int(x) for x in size.split("x"))
        for aa in a.aa:
            text = gen_shader.shader(p, target="vimix", aa=aa)  # consts folded, as Vimix would run it
            row = []
            for o in a.oct:
                u = {k: v for k, v in base.items() if k in {c.glsl for c in spec.CONTROLS}} | {"warp_oct": o}
                row.append(bench(host, text, src, w, h, u, a.iters, mipmaps=(aa == 1), srgb=False))
            print(f"{size:>10} {aa:>3} " + " ".join(f"{t:8.2f}" for t in row))


if __name__ == "__main__":
    main()
