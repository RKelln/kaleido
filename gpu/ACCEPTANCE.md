# Live kaleido — acceptance record

Measured 2026-11-26 on this box (Ryzen 7 8745HS / Radeon 780M, Mesa 25.2.8, radeonsi), Vimix
0.9.3-36-gf9f7e60 built from source, Chataigne 1.10.5b14. Every number below comes from a test in
`tests/test_gpu_*.py` (`uv run python -m pytest tests/ -s` prints them), from `gpu/bench.py`, or from
the Vimix runs described under G2. Criteria are from `docs/live/live-kaleido.md` §1 and §10.

## The gates

| Gate | Criterion | Result | Verdict |
|---|---|---|---|
| **G1** one pass holds the look and the budget | ≤ 16.7 ms/frame at 1080p, `warp.oct` 3 | **6.9 ms** (footprint AA), 6.3 ms (no AA) | **pass** |
| **G2** Vimix runs it at speed | ≥ 55 fps at 1080p, 18+ uniforms at 50 Hz for 60 s | **60.0 fps** throughout, 23 uniforms at 50 Hz (1,150 msg/s), 60 s, stock *and* patched Vimix; 0 rejected messages | **pass** |
| **G3** the AA strategy survives | p99 ≤ 28/255, against the reference | stock Vimix p99 **19–21**, patched Vimix / kaleido-live p99 **3–7** (vs an 8× supersampled reference), on the bars and the photo | **pass**; **fails on stock Vimix with the test card** (below) |

Frame time, `uv run python -m gpu.bench --size 1920x1080 3840x2160` (median GPU time, ms; AA 0 none,
1 mip LOD, 2 footprint taps):

| size | AA | oct 1 | oct 2 | oct 3 | oct 4 |
|---|---|---|---|---|---|
| 1920×1080 | 0 | 4.28 | 5.54 | 6.26 | 7.71 |
| 1920×1080 | 2 | 4.44 | 5.90 | 6.90 | 7.95 |
| 3840×2160 | 2 | 16.94 | 20.36 | 24.62 | 30.65 |

The design estimated 7.13 ms at oct 3 for the map alone; the full shader (map + AA + grade + mix)
comes in at 6.9. 4K30 fits, 4K60 does not (as predicted). The live window ran fullscreen at
**59.6 fps** with the shader at 10.5 ms on this monitor's mode.

**In-host check (new; not in the plan):** the same shader file and the same 1920×1080 input, rendered
by Vimix (captured with the patched `/vimix/output/capture`) and by the headless harness: mean
**0.00/255**, p99 **0**, max 11 (one edge pixel) — for both the stock and the patched variant. The
harness *is* Vimix, as far as this shader can tell. That check found the one real host surprise:
Vimix frame buffers are top-down (fragCoord y-down), the opposite of what the plan assumed.

**Test card (added 2026-11-26, `gpu/testcard.py`).** Black-on-white labels on every cell are the harshest
source yet. Patched Vimix and kaleido-live: p99 **14**, mean 0.9 (pass). **Stock Vimix: p99 54** (mean 4.2,
better than the CPU renderer's 5.1), so G3 fails there: an 8-bit gamma-encoded texture filters text edges
in gamma space. The only difference between that run and kaleido-live's is the sRGB texture, which
isolates the cause; the patch fixes it. Geometry vs the CPU, blurred, at AA 2: p99 27 (limit 24, set on
bars and photos; AA 1: 14). Both are strict `xfail`s in `tests/test_gpu_image.py`. The test card also
found that `kaleido still` trimmed 3 px off every edge of every source; fixed in `crop_borders`. The
still-vs-live comparison is in `docs/live/CONTROLS.md`.

## The eight properties

| # | Property | How | Checked by | Measured | Verdict |
|---|---|---|---|---|---|
| 1 | Fractional `fold.n`, no ghosting | `wedge_x` transliterated (one map, squeezed wedge) | `test_map_matches_cpu[fractional n]`; sweep 2→12 | uv median **3.8e-4 px**; sweep pop ratio **1.04** (limit 3) | pass |
| 2 | Soft creases | `fold_angle` with `asin` rewritten through `atan` | all map parity cases | uv median **2.4e-4 – 7.0e-4 px**, max **0.069 px** (design measured 1.6e-2 median, 0.37 max) | pass |
| 3 | Curl warp, amp/freq independent | `curl_fbm`, 4 fBm | `[strong warp]`; `warp.amp`/`warp.freq` sweeps | median **4.3e-4 px**; pop **1.01 / 1.03** | pass |
| 4 | Per-wedge drift | 5 fBm on a circle in theta | `[drift]` | median **7.0e-4 px**, hue max **1.9e-4 rad** | pass (the "hue = 0 gives bit-identical wedges" control test was not written) |
| 5 | Calm zone + tone zone | `box_d`, `calm_mask`, tone box; boxes resolved in-shader against the live aspect | `m` in every case; `test_tone_mask_matches_cpu` | `m`, `m_tone` max **1.5e-4** | pass |
| 6 | Core disc | direct | `[core 0.3]` | median **3.8e-4 px** | pass |
| 7 | AA by pixel footprint | `dFdx/dFdy` Jacobian → 1–4×4 taps over the footprint (+ mip LOD per tap when the input has mips) | `test_aa_against_ground_truth` | see G3; the CPU renderer itself is mean 9.7 / 1.1 from the same reference (it is deliberately softer) | pass |
| 8 | Continuous in every parameter | — | `test_gpu_continuity.py`: every live control swept across its whole knob range, plus time | worst pop ratio **1.75** (`fold.cx`), all others ≤ 1.27; limit 3.0 | pass |

Noise: `simplex3`/`fbm3` vs the CPU over 4096 points at |p| ≤ 20: p99 **8.4e-6**, max **3.5e-3**
(float32 sums at large coordinates; the design's probe used a smaller domain and saw 2.5e-6). A hash
mistake would be O(1). Whole-frame geometry after a σ=2 blur: bars mean **0.8/255**, photo mean
**2.8–4.7/255** (the remainder is the CPU's softer filtering, not geometry). The wrap-mode control:
mirror **19.2** vs clamp **146.4** mean difference — the test discriminates.

## What is approximated or left out (by design)

- `render.unsharp` → use Vimix's own Unsharp filter on the clone. The `flatten` look's global median,
  `ambient` tint and the slide look's auto-gain need the whole image; the per-pixel grade (exposure,
  zone dim, range shoulder, desat, edge vibrance, vignette) is ported.
- On a stock Vimix the shader samples an 8-bit gamma-encoded texture, so filtering happens in gamma
  space: mean 2.1/255 vs the reference instead of 0.8. The patched Vimix (`patches/vimix/`) gives the
  filter a mipmapped sRGB copy of its input and closes that gap.
- Smoothing is not in the shader (it cannot hold state): Chataigne does it (Smooth filter per mapping),
  or kaleido-live does it when driven directly. Vimix's `/uniform` also takes an optional duration.
- `warp.speed`: Vimix computes `iTime * warp_speed`, which jumps when the speed changes late in a
  show. The Chataigne project therefore never sends `warp_speed`; `osc_warp.js` integrates it and sends
  `warp_phase` instead. kaleido-live integrates internally.
