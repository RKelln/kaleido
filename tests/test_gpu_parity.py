"""The shader against the CPU reference: noise, the map, and whole images.

Tolerances are set from what the design measured (docs/live/live-kaleido-rt-design.md App. A) with
room for honest float32 differences, and tight enough that the classic mistakes (half-pixel
offset: 0.5 px everywhere; v-flip: hundreds of px; wrong wrap mode: ~95/255) fail loudly.
"""

from __future__ import annotations

import numpy as np
import pytest

from gpu.harness import Host
from kaleido.noise import fbm3, simplex3

import gpu_ref as R

NOISE_PROBE = """
#define KALEIDO_NO_MAIN
{decl}
uniform float probe_oct = 3.0;
uniform float probe_scale = 40.0;
void mainImage(out vec4 fragColor, in vec2 fragCoord) {{
    ivec2 ij = ivec2(fragCoord);
    vec3 p = texelFetch(iChannel0, ij, 0).xyz * probe_scale - 0.5 * probe_scale;
    fragColor = vec4(fbm3(p, probe_oct, 7), simplex3(p, 3), 0.0, 1.0);
}}
"""


def _noise_shader():
    from gpu import gen_shader

    return NOISE_PROBE.format(decl=gen_shader.shader(R.params(), target="harness"))


@pytest.mark.parametrize("octaves", [1.0, 2.0, 2.5, 3.0, 4.0])
def test_noise_matches_cpu(octaves):
    rng = np.random.default_rng(7)
    n = 64
    src = rng.integers(0, 256, size=(n, n, 3), dtype=np.uint8)
    out = R.host().render(_noise_shader(), src, n, n, {"probe_oct": octaves}, dtype="f4", components=4, mipmaps=False)
    pts = src.astype(np.float64) / 255.0 * 40.0 - 20.0  # exactly what texelFetch of an RGB8 texel gives
    # the host flips the source on upload and the output on read, so array row r <-> array row r
    cpu_f = np.array([[fbm3(*pts[r, c], octaves, 7) for c in range(n)] for r in range(n)])
    cpu_s = np.array([[simplex3(*pts[r, c], 3) for c in range(n)] for r in range(n)])
    # float32 sums at |p| ~ 20 leave a few points at ~1e-3; a hash or gradient-order mistake gives O(1)
    for name, gpu, cpu in (("simplex", out[..., 1], cpu_s), ("fbm", out[..., 0], cpu_f)):
        err = np.abs(gpu - cpu)
        print(f"{name} oct={octaves}: p99 {np.percentile(err, 99):.1e} max {err.max():.1e}")
        assert np.percentile(err, 99) < 1e-4 and err.max() < 5e-3, name


CASES = {
    "polar left (defaults)": [],
    "no zone": ["safe.area=none"],
    "fractional n": ["fold.n=5.6", "fold.rot=17"],
    "core 0.3": ["core.radius=0.3"],
    "strong warp": ["warp.amp=2.5", "warp.freq=2.2", "warp.oct=3.5"],
    "drift": ["wedge.rot=10", "wedge.scale=0.15", "wedge.shift=0.25", "wedge.hue=20", "wedge.freq=2.0"],
    "frame mode": ["fold.mode=frame"],
    "right zone + src": ["safe.area=right", "src.scale=1.4", "src.rot=30", "src.ox=-0.2", "view.logzoom=0.4"],
    "centre zone": ["safe.area=centre", "safe.power=2.5", "safe.wobble=0.3"],
}


@pytest.mark.parametrize("case", list(CASES))
def test_map_matches_cpu(case):
    W, H, SW, SH = 320, 180, 1024, 576
    p = R.params(CASES[case])
    t = 1.7
    p["warp"]["speed"] = 0.3  # exercise the time coordinate too
    cpu = R.cpu_maps(p, W, H, SW, SH, t=t)
    gpu = R.gpu_maps(p, W, H, SW, SH, t=t)
    du = np.hypot(gpu[..., 0] - cpu[..., 0], gpu[..., 1] - cpu[..., 1])
    med, p99, mx = np.median(du), np.percentile(du, 99), du.max()
    print(f"{case}: uv err median {med:.2e} p99 {p99:.2e} max {mx:.2e} px; "
          f"m {np.abs(gpu[..., 2] - cpu[..., 5]).max():.1e} hue {np.abs(gpu[..., 3] - cpu[..., 6]).max():.1e}")
    assert med < 0.05 and p99 < 0.5, f"uv median {med:.3f}, p99 {p99:.3f} px"
    assert np.abs(gpu[..., 2] - cpu[..., 5]).max() < 1e-3  # calm mask
    assert np.abs(gpu[..., 3] - cpu[..., 6]).max() < 1e-3  # hue (radians)


def test_tone_mask_matches_cpu():
    W, H, SW, SH = 320, 180, 1024, 576
    p = R.params(["safe.tone_area=centre"])
    cpu = R.cpu_maps(p, W, H, SW, SH)
    gpu = R.gpu_maps(p, W, H, SW, SH, out="vec4(k.m_tone, k.m, 0.0, 1.0)")
    assert np.abs(gpu[..., 0] - cpu[..., 7]).max() < 1e-3
