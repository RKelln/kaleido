"""Shared scaffolding for the GPU tests: one EGL host per session, CPU references, probes."""

from __future__ import annotations

import functools

import numpy as np

from gpu import gen_shader, spec
from gpu.harness import Host
from kaleido import params as pm
from kaleido.mapping import build_maps

SEED = 1


@functools.lru_cache(maxsize=1)
def host() -> Host:
    return Host()


def params(sets: list[str] | None = None, preset: str | None = None, look: str = "art") -> dict:
    return gen_shader.build_params(preset, look, sets)


def uniforms(p: dict) -> dict:
    """Every scalar as a GLSL-name -> value dict (the harness target makes them all uniforms)."""
    values, _ = gen_shader.resolve_values(p)
    return {spec.glsl_name(k): v for k, v in values.items()}


def cpu_maps(p: dict, width: int, height: int, src_w: int, src_h: int, t: float = 0.0, seed: int = SEED):
    P, _ = pm.resolve(p, aspect=width / height, t=t)
    out = np.zeros((height, width, 8), dtype=np.float64)
    build_maps(width, height, P, seed, src_w, src_h, out)
    return out


MAP_PROBE = """
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    KMap k = kaleido_map(fragCoord, iResolution.xy, iChannelResolution[0].xy, iTime * time_scale);
    fragColor = PROBE_OUT;
}
"""


def probe_text(p: dict, out: str = "vec4(k.uv, k.m, k.hue)", aa: int = 1, seed: int = SEED) -> str:
    text = gen_shader.shader(p, target="harness", aa=aa, seed=seed)
    return "#define KALEIDO_NO_MAIN\n" + text + MAP_PROBE.replace("PROBE_OUT", out)


def gpu_maps(p: dict, width: int, height: int, src_w: int, src_h: int, t: float = 0.0, seed: int = SEED,
             out: str = "vec4(k.uv, k.m, k.hue)") -> np.ndarray:
    src = np.zeros((src_h, src_w, 3), dtype=np.uint8)
    return host().render(probe_text(p, out, seed=seed), src, width, height, uniforms(p), time=t,
                         dtype="f4", components=4, mipmaps=False)
