# live kaleido: real-time, Vimix-hosted, controller-driven

Internal design note for Ryan Kelln. Status: proposal, partially measured on the box below.
Read the marks first: **✓** = I read it at source in the repo (file:line given); **~** = inferred or
reasoned, not read/measured; **?** = could not verify. Every number in the performance and parity
sections is from a probe I ran on this machine; the probe commands and their raw output are in the
appendix. Nothing here was measured on Vimix (not installed, per instruction) — Vimix claims are ✓
from its repo/wiki or ~ where I am reasoning about its behaviour.

Machine: Ryzen 7 8745HS, Radeon 780M iGPU (RADV Phoenix, Mesa 25.2.8, Vulkan 1.4.318, no ROCm),
16 threads, 23 GB RAM, Wayland session, OpenGL 4.6 core via EGL surfaceless and via a hidden GLFW
window. ffmpeg 6.1.1, Python 3.11 via uv, moderngl 5.13.0.

---

## 1. Recommendation, in three sentences

Build kaleido as **one single-pass ShaderToy-style fragment shader that Vimix hosts as a Custom
filter on a Clone**, with every live parameter a declared uniform addressed over OSC by name, so the
instrument is a `.glsl` file plus a `params.py`-generated uniform table and nothing else to run
live. Keep a **thin headless host** (moderngl + the same shader text) for stills, prints, batch
renders, the CPU/GPU parity test and development, because the local GL stack is fine
(GL 4.6, shader compiles, 1080p full-quality fold in 7.1 ms measured) and because a two-host design
is the only way to have both "plays in Vimix tonight" and "provably matches the CPU reference".
A standalone multi-pass renderer (map texture + resample + grade, 0.16 ms/frame when the map is
cached) stays on the shelf as the fallback for the two properties that a single pass cannot fully
hold — footprint-adaptive anti-aliasing and a genuinely prefiltered source — and is demoted from
"the plan" to "the escape hatch".

---

## 2. Substrate: options, what breaks, verdict

### 2.1 What kaleido actually needs from its host

| need | why | where it comes from |
|---|---|---|
| a live video or still texture | the source being folded | ✓ `render_cpu.load_source` / `Pyramid` |
| 46 floats of state per frame | `params.NAMES` — the flat uniform array the kernel reads "like shader uniforms" | ✓ `params.py:82-93`, `resolve()` at `:188` |
| one full-screen fragment pass | the map + sample + hue, then the grade | ✓ `mapping.build_maps`, `render_cpu._sample`, `grade.grade` |
| per-pixel derivatives of the map | `render.sharp` LOD from the Jacobian | ✓ `render_cpu._footprint_lod:157-169` |
| OSC in | knobs, at 60-120 Hz | the instrument requirement |
| a window/projector out, and recording | a VJ set | Vimix supplies ✓ |
| float linear light + a source pyramid | the CPU path's quality | ✓ `render_cpu.py:5-7` docstring, `Pyramid:60-73` |

Three of those (float linear light, the pyramid, MRT-ish extra channels) are *not* free in any
single-pass 8-bit host. That tension drives every decision below.

### 2.2 The candidates

**(a) kaleido as a Vimix Custom shader on a Clone.** ✓ Vimix custom shaders are ShaderToy-shaped:
`void mainImage(out vec4 fragColor, in vec2 fragCoord)` with `iResolution` — verified by reading
Vimix's own bundled filter shader `rsc/shaders/filters/HSV.glsl` (master branch), and
`src/Shader.cpp` (beta branch) binds `iChannel0` → texture unit 0, `iChannel1` → unit 1, and sets
`iResolution` from `Rendering::manager().currentAttrib().viewport`. ✓ User-declared uniforms are
OSC-addressable by name (`/vimix/<target>/uniform sf <name> <value>`), the shader can be swapped by
path over OSC (`filter s custom '<file>'`), sources include Clone (41), Shader (50), Custom
GStreamer pipeline (20), SRT receiver (24); output can be recorded or streamed (SRT, shared
memory). What breaks: **one pass only** — no MRT, so the map cannot be cached as a texture there;
the source arrives as the Clone's rendered texture (8-bit, ~unknown internal format, ~not linear);
no explicit LOD control over that texture (~no mip chain exposed); and every frame recomputes the
whole noise field. Verdict: **primary host**. It costs the least code, it is what Ryan already
performs with, and the properties kaleido exists for all survive except footprint AA (see §4.7).

**(b) standalone GPU app, output into Vimix via a Custom GStreamer pipeline (shmsrc) or SRT.**
This is the design I measured: map pass to two float textures, resample pass, grade, 0.16 ms/frame
at 1080p with the map cached, 7.1 ms/frame with the map recomputed. What breaks: it is a second
program to build, ship and keep working; frames cross a process boundary (shared memory is one
copy + a sync, ~1-3 ms at 1080p ~; SRT costs an encode and a few hundred ms of latency ~); OSC
parametrisation then has to be plumbed twice (Vimix's control graph and ours, or ours alone with
Vimix only mixing). It also *adds* value: float linear light, cached map, real mip pyramids, and a
place to put the AI deblur if it ever becomes fast — but none of that is needed to fold a video.
Verdict: **not the instrument**; keep as the fallback host for properties a single pass cannot hold.

**(c) standalone Rust/C++ GL app.** Same as (b) plus a language and build system that Ryan does
not otherwise use, and it still ends at the same shared-memory handoff. It buys nothing that
moderngl doesn't already give (context creation measured working in two ways), and it loses
`params.py` as the single source of truth unless we generate the C++ table from it. Verdict: no.

**(d) openFrameworks / Cinder.** More dependency weight than (c) for the same result; ofxOsc exists
but the shader plumbing is the same GLSL we are already writing. Nothing here is worth ~1 GB of
framework. Verdict: no.

**(e) TouchDesigner.** ✓ Derivative's own requirements page lists Windows 10/11 and macOS 13+ only —
**there is no Linux build**, so it cannot run on this box at all. It would also replace the whole
Vimix setup Ryan already performs with. Verdict: disqualified for this environment.

**(f) stay pure Python, `moderngl` + PyAV, no Vimix.** This is the headless host of the two-host
design, not a separate option: same shader text, different driver. It is the right *second* host.

### 2.3 The decision

```
instrument (live)      : Vimix, Clone source + Custom shader filter, OSC uniforms
                        -> one .glsl file, parameters as declared uniforms
quality/reference host : headless moderngl harness, same .glsl text, same uniform table
                        -> stills, prints, batch, CPU/GPU parity, the continuity sweeps
fallback (only if a property will not fit in one pass):
                         standalone two-pass renderer (map texture + resample), 0.16 ms/frame @1080p
```

Everything below is written to make that split real: one shader text, one generated uniform table,
one parity test.

---

## 3. The properties kaleido exists to provide (the acceptance criteria)

Read out of the code, in the order the pipeline applies them. These are the acceptance criteria for
the port; anything that cannot hold gets a named fallback, not a quiet deletion.

### 3.1 Fractional `fold.n` with no ghosting — ✓ `mapping.py:37-57`

`wedge_x(theta, seam, n)` turns a real wedge count `n = k + f` into a monotone phase that gains
exactly `k+1` half-periods round the circle: `k` full wedges of width `2π/n`, plus one squeezed into
a sector of width `f·2π/n` starting at the seam, where the pattern runs `f⁻¹` times denser. One map,
no crossfade, no double image. At `f=0` the sector has zero width (plain k-fold); at `f=1` the
squeeze is gone (plain k+1-fold).

- **GLSL technique:** transliterate verbatim. `floor()`, one `mod()`, one `smoothstep`-alike, one
  divide. No blending machinery needed — this is *cheaper* than the naive two-fold blend it
  replaces.
- **Checked:** numerically. The phase is monotone and gains `k+1` periods over `[0,2π)`; I
  transliterated it and my CPU/GPU map comparison reproduces the CPU map to 1.6e-2 px median
  (0.4 px worst) *including* the squeezed sector (test case "polar left (defaults)", Appendix A3).

### 3.2 Soft creases — ✓ `mapping.py:60-72`

`fold_angle` maps the phase through `asin(clamp(c·sin(½πx)))/asin(c)` with `c = 1-soft²`, then
rounds the tip with `k = soft/3`, `a = (√(s²+k²)-k)/(√(1+k²)-k)`, returning `alpha·a` in `[0, π/n]`.
The `soft²` and the `√(s²+k²)` are there so the response stays linear in `soft`.

- **GLSL technique:** verbatim. `asin` and `sqrt` exist; `clamp` guards the domain.
- **Warning, measured:** `asin` is the single least accurate transcendental on this GPU — max error
  **3.9e-4** absolute vs double, against 3.6e-7 for `sin`/`cos` and 2.9e-6 for `atan2` (Appendix A4).
  That error is *smooth*, so it cannot pop, but it is the dominant term in CPU/GPU map difference:
  substituting `asin(y) = atan(y, √(1-y²))` in the shader drops the map error from 1.6e-2 px median
  to **2.4e-4 px** median (Appendix A5). Both are invisible in a picture; use the `atan` form if you
  ever want a tight parity test.
- **Checked:** numeric parity (§6), plus the existing sweep `fold.soft 0→0.6`
  (`tests/test_continuity.py:60`).

### 3.3 Curl-noise domain warp, amp and freq independent — ✓ `mapping.py:76-81, 142, 163-165`

`curl_fbm` takes 4 fBm differences at ±0.02 to make a divergence-free field; the displacement is
`warp.amp * 0.01 / max(warp.freq,1e-3)` so that changing `freq` changes the *size* of the bends, not
their size-and-depth (`mapping.py:140-142`, comment says exactly this). `warp.speed` multiplies the
time coordinate only (`z = time*warp.speed + 3.7`).

- **GLSL technique:** verbatim, 4 × `fbm3(p ± e)`; `warp.oct` is fractional and the last octave
  fades in (`noise.py:73-87`), so a knob on `oct` is continuous.
- **Cost:** this is the expensive part. 4 fBm × `warp.oct` octaves; at oct=3 that is 12 simplex
  evaluations per pixel (Appendix A6 measures the whole map pass at 5.5 / 7.1 / 8.0 ms for oct
  1 / 3 / 4 at 1080p).
- **Checked:** numeric parity; and `warp.amp 0→3`, `warp.freq 1→4`, `warp.oct 1→4` sweeps
  (`tests/test_continuity.py:62-64`).

### 3.4 Per-wedge drift on a circle of the unfolded angle — ✓ `mapping.py:172-187`

Five separate fBm fields (`g1..g5`, seeds `+211..+233`) are sampled at
`(cos θ, sin θ) · max(n/2π · wedge.freq, 1e-3)` — a circle in `θ`, so the drift is exactly periodic
with no seam — and become rotation, log-scale, hue, and a 2D source shift, each damped inside the
calm zone by `wk = 1 - calm.wedge·m`. Identical wedges are the naive-fold defect; five independent
fBm give five independent differences.

- **GLSL technique:** verbatim; 5 × fbm3 at 2 octaves = 10 simplex evaluations/pixel. The circle
  sampling is what makes it seam-free — do not "optimise" it to per-wedge scalars.
- **Checked:** numeric parity (hue channel agrees to 5e-7 rad, Appendix A3); plus the
  `wedge.rot 0→12` sweep.

### 3.5 Calm zone, and a separate tone zone — ✓ `mapping.py:84-102, 126-131`, `params.py:188-218`

`box_d` is a noisy superellipse (exponent `safe.power`), the noise is 2 octaves of fBm at
`safe.wobfreq`, and `calm_mask` feathers it over `±safe.feather`. When `safe.tone_area` is set, a
*second* `box_d` produces `m_tone` for the slide look, independent of the pattern mask.

- **GLSL technique:** verbatim; `dbox` is already needed for the polar radius and the frame mode, so
  the pattern mask is nearly free. The tone mask costs one more `box_d` (1 fBm, 2 octaves) and is
  only needed when `safe.tone_area != safe.area` — branch on `m_tone == m` by skipping the second
  evaluation when `safe.ton < 0.5` (the CPU does the same, `mapping.py:127`).
- **Checked:** parity of `m` and `m_tone` to **5e-7** (Appendix A3), plus
  `tests/test_continuity.py:96-113` which asserts the tone zone moves tone and not the pattern.

### 3.6 Core disc — ✓ `mapping.py:189-211`

An irregular disc whose radius wobbles with one more 2-octave fBm on a circle in `θ`, feathering by
`core.feather`; inside it the coordinates blend toward the *unfolded* view (`plx, ply`) so wedges
never pinch to a point, and the map stays continuous.

- **GLSL technique:** verbatim; needs one extra `to_source()` call (cheap — no noise).
- **Checked:** `core.radius 0→0.3`, `core.wobble 0→0.6` sweeps.

### 3.7 Anti-aliasing by pixel footprint — ✓ `render_cpu.py:157-169, 116-129` — **highest risk**

The CPU path does not sample one texel. It builds a Gaussian pyramid (`Pyramid`, `pyrDown` while
`min(shape) > 4`), computes the Jacobian of the map at every pixel, reduces it to a major/minor
axis pair, takes `lod = (1-sharp)·log2(major) + sharp·log2(minor)` (clamped at ≥1), adds
`calm.soften·m` as a bias inside the calm zone, and samples with **Catmull-Rom bicubic** at two
pyramid levels, blended. Then it adds an unsharp mask (`render.unsharp`, Gaussian σ = 1.1·H/1080).

A one-sample-per-pixel shader that fetches a plain bilinear texel shimmers and moirés — very likely
the defect that killed the earlier Vimix attempt (the fold is a *compressive* map: near the hub and
along soft creases, one output pixel covers many source pixels).

What is actually available in the Vimix host:

- `dFdx`/`dFdy` are core GLSL in any fragment shader from GLSL 1.30 on, so computing the map's
  Jacobian in-shader is legal. ~ I could not read Vimix's preamble/`#version` (the file that builds
  the custom shader is not at the paths I tried; `src/Shader.cpp` builds programs by concatenation
  and sets `iChannel0..1`, `iResolution`, `iTime` etc.), so treat "derivatives are available" as
  very likely but unverified on Vimix specifically.
- Explicit-LOD sampling (`textureLod`) and gradient sampling (`textureGrad`) both exist in desktop
  GLSL, but they only *help* if `iChannel0` is a mipmapped texture. ~ Whether the Clone's rendered
  texture has a mip chain is unknown; if it does not, `textureLod` with lod>0 is a no-op and the
  only lever left is multi-tap.
- Vimix already ships the source-side prefilters this needs: ✓ **Resample** Double (Catmull-rom) /
  Half (lowpass 2× downsample) / Quarter (two-pass), ✓ **Blur** Gaussian / Fast 5×5, ✓ **Unsharp
  mask** — all documented in the Filters wiki page, and they compose as filters on a Clone, and
  clones of clones stack. So the *prefiltering* can be pushed onto Vimix's own filter chain and the
  custom shader can assume a source that is already box/Gaussian-prefiltered for the mip level the
  fold needs — at the cost of one constant blur level rather than a per-pixel footprint.

**Three viable strategies, in order of preference:**

1. **Analytic footprint inside the shader (no derivatives needed).** Evaluate the *cheap* part of
   the map at `p`, `p + (1/W,0)`, `p + (0,1/H)` — the map is a pure function of `fragCoord`, so
   these are exact finite differences, not GPU approximations — and take the Jacobian from them.
   To keep it affordable, do the three evaluations with a reduced-octave map (1 octave instead of
   `warp.oct`), because LOD only needs ~2 significant bits. Cost: ~3× the cheap map instead of 1×
   the full map; then pick a 4-tap bilinear-vs-2-level blend or a 5-tap tent, or feed the LOD into
   `textureLod` if the input turns out to be mipmapped.
2. **Derivatives, if legal on Vimix**: `dFdx(uv)` on the *map value*, exactly like my pass-2 shader
   does (measured working with `texelFetch` on Mesa/RADV, so fetched values are differentiable
   there). Nearly free: three extra instructions.
3. **Push it onto Vimix**: put a Half-resolution resample + Gaussian on the Clone so the source is
   prefiltered, and accept a constant softness instead of a footprint-adaptive one. Cheapest, and
   arguably matched to how the piece is shown (a projector at 1080p does not resolve the source's
   finest detail inside the hub anyway).

What is lost either way, stated plainly: **the CPU path's `sharp` control becomes an approximation**
— you can have "safe but soft" (strategy 3) or "crisp but aliasing at the pinch points" (naive
single sample), and a 3-tap footprint gets you most of the way back. If a show needs the exact
CPU look, that is what the headless multi-pass host is for.

- **Checked:** numeric, and it is the honest weak spot. Comparing a full CPU render to my
  single-pass-style GPU render of the same decoded video frame at the same parameters (§6.4): inside
  the source, mean difference **2.0/255**, but p99 **28/255** on a synthetic colour-bar frame with
  hard edges — that tail *is* the filtering difference, not the geometry.

### 3.8 Unsharp mask — ✓ `render_cpu.py:180-182`

Applied to the finished linear image, σ = `1.1·height/1080`, amount `render.unsharp` (default 0.35).

- **GLSL technique:** a second pass in a multi-pass host; in a single pass it needs a small
  neighbourhood (4-12 taps) inside the shader, which roughly doubles the sampling cost. **Better:
  delete it from the shader and use Vimix's `Unsharp mask` filter on the Clone that carries the
  custom shader** — that is the same operation, two-pass, done by the host, knobbable over OSC like
  any other Vimix filter parameter. This is the one place where "let Vimix do it" is strictly
  better than reimplementing.

### 3.9 Everything continuous in every parameter — ✓ `params.py`, `noise.py`, `tests/test_continuity.py`

`tests/test_continuity.py` sweeps 13 parameters and asserts no frame-to-frame pop (ratio < 3). The
property is load-bearing and survives the port as long as three things hold: the noise hash is
*identical* (same integer cells both sides), the parameters arrive as fp32 (OSC floats are 32-bit ~,
so no extra loss vs the shader), and no stage introduces a discrete branch on a parameter.

- **Measured:** the hash port is exact. 4096 random points, 1/2/3 octaves: `fbm3` max |GPU−CPU| =
  **2.5e-6**, zero points differing by more than 1e-3, simplex identical (Appendix A2). The reason
  it works: `noise.py:23` masks with `0xFFFFFFFF` after an int64 sum, and GLSL `uint` wraps mod 2^32
  at every step — the same ring — so `hash12` in `uint` reproduces it exactly, and `% 12` on a
  `uint` matches.
- **Checked:** re-run the existing sweep against the shader through the headless host
  (`pop_ratio` on GPU frames) — same numbers, same threshold. That is the repo test; see §6.5.

---

## 4. The mapping.py → one-pass GLSL plan

### 4.1 What one pass must do that the CPU does in three stages

CPU: `build_maps` (8-channel map, `mapping.py:117-220`) → `_footprint_lod`
(`render_cpu.py:157-169`) → `_sample` (trilinear bicubic + hue, `:144-154`) → `grade` (tone, `grade.py:74-140`)
→ `encode` (sRGB + dither, `:143-148`). A single ShaderToy pass must inline all of it per pixel.
Nothing in it is a *reduction* (no median, no percentile) as long as we avoid two grade features —
see §4.5.

Concretely, per pixel inside `mainImage`:

```
fragCoord -> px, py            // (col+0.5-0.5W)/H, (row+0.5-0.5H)/H, y down  [mapping.py:120-122]
dbox, m, m_tone                // box_d + calm_mask         [mapping.py:124-131]
zk, wamp, z                    // calm zoom, warp scale, time [mapping.py:133-142]
theta, core_r, plx, ply        // frame vs polar branch       [mapping.py:144-170]
g1..g5 -> rot_d, scl_d, hue, shx, shy                         [mapping.py:172-187]
rc, cm                         // core disc                   [mapping.py:189-195]
x = wedge_x(theta, seam, n) + phi*n/pi;  a_f = fold_angle(x)   [mapping.py:197-198]
uv = to_source(frame ? (qx, s_out+shy) : (rr*cos(a_f+rot_d)+shx, ...))  [mapping.py:200-206]
uv += cm*(to_source(pl*scale) - uv)                            [mapping.py:208-211]
c  = sample(iChannel0 or iChannel1, uv)                        [render_cpu._sample]
c  = hue_rotate(c, hue)                                        [render_cpu._hue:132-141]
c  = grade(c, m, m_tone, uniforms)                             [grade.py:74-140]
c  = mix(source_colour, c, mix_amount)                         // §9, new
fragColor = vec4(c, 1.0)
```

That is one pass, no MRT, no intermediate textures. The six "meaningful channels" the CPU carries
(`u, v, m, hue, m_tone`) exist only because the CPU splits the work across three numpy arrays; in a
single pass they are just local variables. **No packing, no MRT needed** — this is the key
simplification the port gains, and it means the whole map-cache design (§7) is an *optimisation for a
different host*, not a requirement.

### 4.2 Uniform declarations generated from `params.py`

The uniform list must not be hand-maintained. `params.NAMES` (`params.py:82-93`) already fixes the
order and the module already derives `I_*` index constants from it (`:94-95`). Generate, from the
same list:

- GLSL: one `uniform float p_fold_n; ...` per name (46 of them), or a single `uniform float P[46];`
  plus `#define P_FOLD_N 0` — I did exactly this and it compiles and runs (Appendix A3). Note the
  array is **46** entries, not 45: `NAMES` has 46 (I miscounted first, the compiler caught it).
- The OSC name table: `fold.n` → `/vimix/<target>/uniform sf fold_n <value>`. ~ Vimix's declared-uniform
  mechanism is name-based over OSC (docs), so the names must be GLSL-legal identifiers —
  `p_fold_n` or, if Vimix tolerates it, `fold_n`. A generated table also carries the *range* and
  *curve* per parameter (§10) and the "must be derived, do not expose" flags.
- The headless host reads the same generated table and writes the same uniform array from a YAML
  recipe — which is how `presets/*.yaml` and saved recipes keep working (`params.load_preset`,
  `flatten`, `resolve` stay on the CPU side, unchanged; the shader only ever sees the resolved
  float array, exactly as `build_maps` does today).

`resolve()` stays in Python for the headless host (`params.py:188-245`: zone box, hub position, seam
angle, defaults for `calm.zoom` / `core.radius` / `fold.seam`). For the Vimix host, either (i) run
`resolve()` in a small OSC-side helper that sends the *resolved* values and the derived ones as
uniforms, or (ii) transliterate the resolve logic into the shader and send only the semantic
parameters. I recommend (i) — it keeps one implementation of `resolve()` and keeps `params.py` the
single source of truth; the derived values (`safe.cx/cy/hw/hh`, `fold.seam`, `calm.zoom`,
`core.radius`) change only when their parents change, so sending 12 extra floats per change costs
nothing.

### 4.3 Noise

Transliterate `noise.py` verbatim: `uint` hash, 12-vector gradient table as a `const vec3 G[12]`,
3D simplex, then `fbm3` with the fractional-octave fade. Measured exact to 2.5e-6 (§3.9, A2). Two
details that will bite:

- `int i = int(floor(x + s))` — GLSL `int()` truncates toward zero, so **keep the `floor`**; without
  it the noise differs for negative coordinates only, which is the worst kind of bug.
- `fbm3`'s loop bound is `int(ceil(octaves))` with a per-octave weight `min(1, octaves-o)`. In GLSL
  write it as a loop to a compile-time max (e.g. 6) with an early `if (o >= n) break;` — dynamic loop
  bounds are legal in GLSL 4.x but some drivers unroll badly (~); a constant bound plus a break is
  safer on iGPUs.

Cost per pixel, in simplex evaluations, from the code:

| stage | fBm calls × octaves | simplex evals |
|---|---|---|
| calm zone `dbox` | 1 × 2 | 2 |
| tone zone `dbox` (only if `safe.tone_area` set) | 1 × 2 | 2 |
| curl warp | 4 × `warp.oct` | 12 at oct=3 |
| per-wedge drift | 5 × 2 | 10 |
| core wobble | 1 × 2 | 2 |
| **total, one zone** | | **26** |
| **total, separate tone zone** | | **28** |

Each simplex evaluation is 4 corners ≈ 4 hashes + 4 dot products, so ~26 simplex ≈ **~104 hash
evaluations per pixel**. At 1080p that is **215 million hash evaluations per frame**; measured
cost 7.1 ms (§5.2). For reference, that is ~30 G corner-ops/s on a 12-CU iGPU.

### 4.4 The source sample

- CPU convention: `to_source` returns **source pixel coordinates with texel centres at integers**
  (`render_cpu._bicubic` does `floor(u)` and weights from `u - floor(u)`, so `u=0` is texel 0's
  centre). GL wants `tc = (i + 0.5)/N`. **So the conversion is `tc = (uv + 0.5)/src_size`** — not
  `uv/src_size`. I got this wrong first and the parity test caught a half-texel shift (0.0104 source
  px at 1080p — small, but it is exactly the kind of thing that shows as a one-pixel seam).
- **No v flip.** The first row of the uploaded array is texel row 0, which is both GL's `v=0` and
  `mapping.py`'s top row. I "helpfully" added a flip and it broke the image outright; recorded here
  so it isn't rediscovered.
- **Mirror addressing.** `render_cpu._wrap:77-82` mirrors: `m = i % 2n; if m>=n: m = 2n-1-m`. GL's
  `GL_MIRRORED_REPEAT` is the same function — **but moderngl cannot set it** (it switches between
  `GL_REPEAT` and `GL_CLAMP_TO_EDGE` only; no `MIRRORED_REPEAT` in the Python API). Fix: wrap the
  coordinate yourself with `tc = 1.0 - abs(mod(tc, 2.0) - 1.0)` and sample with `CLAMP_TO_EDGE`; one
  texel of error at each seam. In a raw-GL host or Vimix you may be able to set
  `GL_MIRRORED_REPEAT` directly (~ Vimix's sampler state unknown).
  Measured effect of getting this wrong: mean |Δ| over the frame **0.379** in linear light vs
  **0.0149** with it right — i.e. the wrap mode matters enormously because ~42% of the map's output
  coordinates fall outside the source on a default `safe.area=left` fold (Appendix A7).
- sRGB: the CPU works in **linear light** (`render_cpu.load_source` → `srgb_to_linear`) and only
  encodes at the end (`grade.encode`). A Vimix Clone's texture is almost certainly sRGB-encoded
  8-bit ~, so the shader must `srgb→linear` on fetch and `linear→srgb` on write, and the grade's
  calm-zone roll-off (`grade.py:90-100`) will band in 8 bit without dither — Vimix's `Add grain` /
  `Add noise` filters are the dither (~0.5-1/255 is enough).

### 4.5 The grade, and the two things that do not fit

`grade.grade` is per-pixel except for two *global statistics*:

- `mid = np.median(luminance)` — used only by `calm_mode == "flatten"` (`grade.py:78-85`).
- The auto-darkening gain from the 95th percentile of zone luminance (`grade.py:133-138`), used only
  for the `slide` look with a contrast target.

Both are reductions, and a single fragment pass cannot do a reduction. Three options, in order:
1. **Drop `flatten`** (README says it exists only to reproduce old renders, `README.md:54`) and for
   the live instrument use `calm_mode = none` (the `art` look) or `range` (the `slide` look without
   auto-gain). Nothing is lost that the live instrument needs.
2. If the gain is wanted: compute it on the host from a 64×64 readback every N frames (a GPU
   reduction or a CPU pass over a small render), send it as one uniform. At 10 Hz that is invisible.
3. Keep `flatten`/auto-gain in the headless host only.

Everything else in `grade` is per-pixel and transliterates directly: exposure in EV, the `range`
shoulder (`y_s = knee + (ceil-knee)(1-exp(-over/(ceil-knee)))`), desat toward luminance, edge
vibrance with the dull-colour weight, and the vignette (`rr` from the frame centre).
`ambient_tint` (`grade.py:43-71`) is a **spatial blur**, not per-pixel: it is a quarter-resolution
Gaussian of chromaticity weighted by saturation. In a single pass it becomes a small separable
blur — but it is exactly the kind of soft field that a 4-8 tap tent at 1/8 resolution approximates
well (~), or push it to a Vimix Gaussian+blend chain. It is `art`-look default-off (`params.py:60`)
and `slide`-look 0.8, so decide whether the live instrument needs the slide look at all.

### 4.6 Where the px/py convention comes from in a ShaderToy shader

`fragCoord` is in viewport pixels with a bottom-left origin; `mapping.py:120-122` wants
`(col + 0.5 - 0.5W)/H` with row 0 at the top. Since every quantity downstream is a *continuous*
function of `py`, the flip is just a sign: use `py = (fragCoord.y - 0.5*H)/H` and let the pattern be
mirrored vertically, or `py = (0.5*H - fragCoord.y)/H` to match the CPU exactly. Prefer the latter —
it keeps the CPU/GPU comparison a straight diff, and the calm zone's `safe.cy` and the hub `fold.cy`
are signed.

`iResolution` in Vimix is the **viewport**, not the source (`src/Shader.cpp` sets it from
`currentAttrib().viewport`), so use `iResolution.xy` for the output size and
`iChannelResolution[0].xy` for the source size — that combination is what makes the same shader text
work in both hosts without per-host constants (~ `iChannelResolution` availability per the wiki's
ShaderToy list).

### 4.7 Frame mode

`fold.mode = frame` (`mapping.py:144-156`) uses polar coordinates in *box-normalised* space and a
perimeter-based unwrap. It is more expensive (an extra `atan`, `sqrt`, and the `r_edge` term) but
fully single-pass. Keep it; it is the mode that makes the calm zone large and solid for centred text
(`README.md:78-79`).

---

## 5. Performance budget

### 5.1 Method

Everything below is **measured** with moderngl 5.13.0 on the Radeon 780M through EGL surfaceless:
warm up once, then time N=60 iterations with `ctx.finish()` at the end (so the number includes
submit + execution, not just submission). "GPU ms" from `GL_TIME_ELAPSED` queries came back in units
I could not reconcile with wall clock, so I dropped them — these are wall-clock-around-finish
numbers, which is the conservative choice. Probes in Appendix A6.

### 5.2 The map pass (all the noise), full quality

| output | `warp.oct`=1 | 2 | 3 (default) | 4 | @60 fps you get |
|---|---|---|---|---|---|
| 1920×1080 | 5.46 ms | 6.38 ms | **7.13 ms** | 8.04 ms | 140 fps at default |
| 3840×2160 | 18.29 ms | 21.84 ms | **25.45 ms** | 31.15 ms | 39 fps at default |

Reading: **1080p is comfortable** (7 ms of a 16.7 ms budget; ~120-140 fps), **4K is not** (25 ms =
39 fps) on this iGPU. That is the whole argument for the cached-map optimisation at 4K and for
1080p as the live resolution.

### 5.3 The resample pass (map already in a texture)

| output | resample only | implied |
|---|---|---|
| 1920×1080 | **0.16 ms** | 6354 fps |
| 3840×2160 | **0.50 ms** | 2020 fps |

So the *sampling* is free and the *noise* is the entire cost: **44× cheaper** to resample through a
cached map than to re-fold at 1080p, **51×** at 4K.

### 5.4 Video in

| step | measured | notes |
|---|---|---|
| ffmpeg pipe, `rgb24` | **2.83 ms/frame** (353 fps) | 6.2 MB/frame |
| ffmpeg pipe, `rgba` | 3.51 ms | 8.3 MB, aligned |
| ffmpeg pipe, `bgr0` | 3.25 ms | 8.3 MB |
| ffmpeg pipe, `yuv420p` | **1.43 ms** (698 fps) | 3.1 MB, convert in shader |
| PyAV → `rgb24` ndarray | 3.73 ms (268 fps) | includes the ndarray build |
| `glTexSubImage2D` RGB8 | 2.04 ms | **unaligned 3-byte rows are 4× slower** |
| `glTexSubImage2D` RGBA8 | **0.48 ms** | |
| `glTexSubImage2D` Y (R8) + CbCr (RG8) | **0.24 ms** total | yuv420p planes |
| full-frame blit 1080p, 1 fetch/px | 0.33 ms | the floor for any per-pixel pass |

The pipeline in numbers, 1080p60: decode 2.83 + upload 0.48 + map 7.13 + resample 0.16 ≈ **10.6 ms**
(≈94 fps) with the map recomputed every frame; ≈ **3.6 ms** (≈280 fps) with the map cached. At 4K:
25.45 + 0.50 + ~11 ms decode/upload ≈ 37 ms ≈ 27 fps live, or 12 ms ≈ 83 fps with a cached map.
Decode is 4× the pixel count at 4K (~11 ms extrapolated from 1080p, ~ not measured).

### 5.5 What 4K costs, and whether to do it

4K is 4× the pixels for the same shader, and the iGPU's bandwidth scales the map pass a little worse
than linearly (18.3→ x4 would be 21.9; measured 18.3 at oct=1 vs 25.5 at oct=3 — the memory traffic
of two RGBA32F map targets at 4K is 265 MB/frame, §7.3). Recommendation: **play at 1080p60, render
prints at 4K+ offline through the headless host** where a 25 ms frame for a still costs nothing.

### 5.6 What is not in the budget

The AI stages. ✓ `--upscale` is a per-source pass cached on disk (`.cache/upscale`, `README.md:124-128`);
✓ `--post` deblur is ~7 min/1080p frame on CPU and ~80 s on this iGPU through Vulkan
(`README.md:131-137`); the user's log shows 405 s for one post-deblurred 1080p final. Against a
16.7 ms frame budget, 80 s is **4,800×** over, and even a hypothetical 1000× speedup would still be
5× over. The deblur cannot be in the live path by any amount of engineering. See §8.

---

## 6. Precision and parity

### 6.1 Where fp64 → fp32 actually matters

| quantity | range (measured) | fp32 resolution | verdict |
|---|---|---|---|
| map output `u, v` (source px) | 567…2192 at 1024² source | 1.3e-4 px at 2192 | fine — sub-pixel by 4 orders |
| `hue` (rad) | ±0.045 default, up to ±0.35 at `wedge.hue=20` | 3e-8 | fine |
| `m`, `m_tone` | 0…1 | 6e-8 | fine |
| noise domain coords | −8…8 (measured range in probes) | 1e-6 | fine |
| hash cell indices | small integers | exact | **exact, measured** |
| `sin/cos/atan/exp/log/sqrt` | — | 1e-7…3e-6 | fine |
| **`asin`** (in `fold_angle`) | −1…1 | **3.9e-4** | the one real error source |
| **`pow`** (in `box_d`) | — | 1.3e-4 | shows in `m` at ~5e-7 after the feather's slope |

The precision question is not "fp64 vs fp32" — it is **which transcendental**. The noise hash is
exact because it is integer arithmetic mod 2^32 on both sides. The fold angle is the only place
where a libm-vs-GPU difference leaks into the geometry, and the fix (if you want it) is to replace
`asin` with `atan`.

### 6.2 Measured parity, stage by stage

Three probes, all on fixed parameter sets, CPU = the repo's own `build_maps` (numba), GPU = my
transliteration:

1. **Noise only** (4096 random points in [−8,8]³, 1/2/3 octaves): `fbm3` max |Δ| **2.5e-6**, zero
   points above 1e-3; `simplex3` identical. The `noise.py` portability claim **holds** (Appendix A2).
2. **Map only**, 320×180 output, 1024² source, three parameter sets ("polar left" defaults, "frame"
   preset, "frost" with `safe.area=none`):
   - `hue`: median 4.1e-8, max 1.2e-5 rad
   - `m`, `m_tone`: median 0, max 7.2e-7
   - `u, v`: median **1.56e-2 px**, p99 0.12 px, max **0.37 px** (of a 1024-px source)
   With the `asin→atan` substitution: `u,v` median **2.4e-4 px**, p99 1.6e-3, max 0.084 px.
3. **Whole image**, 640×360 output from a **decoded video frame** (clip frame 90, 1920×1080 h264),
   at time t=0.0 and t=2.5, `warp.speed=1`, default look:
   - linear RGB inside the source: mean **0.008**, p99 0.108
   - whole frame after correct mirror wrap: mean **0.0149**, p99 0.218
   - 8-bit sRGB through the same grade: **mean 1.96/255** inside, **3.33/255** whole frame,
     p99 28/255.

The 8-bit tail is filtering (bilinear+mip vs bicubic+Gaussian-pyramid), not geometry: on a synthetic
colour-bar clip with hard edges, a 3× minification is where the two samplers disagree most. On real
footage it will be smaller; that is a claim I could not test (no footage on the box, only a
generated `testsrc2` clip — say so plainly).

### 6.3 Tolerances I would set in the repo test

| quantity | tolerance | rationale |
|---|---|---|
| `fbm3` / `simplex3` at fixed points | abs **1e-5** | measured 2.5e-6, allows driver variation |
| `u, v` | median **< 0.01 px**, p99.9 **< 0.5 px**, max **< 2 px** | sub-pixel; catches half-texel and flip bugs (both of which I hit) |
| `hue` | abs **< 1e-4 rad** | measured 1.2e-5 |
| `m`, `m_tone` | abs **< 1e-4** | measured 7e-7 |
| 8-bit sRGB, inside source | mean **≤ 3/255**, ≤ 0.5% of pixels off by **> 32/255** | allows the sampler difference, catches geometry/filtering errors |
| continuity sweeps | same `pop_ratio < 3.0` as `tests/test_continuity.py:78` | the property is the same |

The max-2-px bound on `u,v` is deliberately generous because a *single* pixel can differ by 1 hash
cell if a noise coordinate lands within an ulp of an integer boundary — the hash then returns a
different gradient and the value jumps by O(1) while the *field* is continuous. I did not observe
one in 4096 noise samples (0/4096 above 1e-3) or in 57,600 pixels × 3 maps, so it is rare, but a
hard max tolerance on a per-pixel quantity is the wrong shape for this: use median + p99.9 + a count
of outliers rather than a max.

### 6.4 The test, as a repo test

```
tests/test_gpu_parity.py
  fixtures:
    - a tiny generated source (the same blurred-noise image the continuity test uses, 384×256)
    - a 3-frame fixture clip decoded via the same ffmpeg pipe the live path uses
      (so the video path is exercised, not just stills)
    - parameter sets: a default-style polar fold, the `frame` preset, `frost` with safe.area=none,
      and one with safe.tone_area set (to cover m ≠ m_tone)
  cases:
    1. test_noise_matches      : 4096 fixed points, fbm 1/2/3 octaves       [tol 1e-5]
    2. test_map_matches        : build_maps vs shader map, per channel       [tol table above]
    3. test_frame_matches      : full CPU render_linear+grade+encode vs shader, two time values,
                                 one of them on a decoded video frame        [8-bit tolerances]
    4. test_continuity_gpu     : the SWEEPS list from test_continuity.py, pop_ratio on GPU frames
    5. test_no_pop_at_seam     : the integer-N branch-cut check at
                                 test_continuity.py:81-93, evaluated on the shader
  skipif: no GL context (CI without a GPU) -> skip, not fail
```

It is a repo test because it compares against the **repo's own functions** (`build_maps`,
`render_linear`, `grade`, `encode`) — there is no second implementation of the truth to drift. The
shader is a file in the repo; the harness is ~150 lines of moderngl. The same command runs in CI on
llvmpipe (slow, but the tolerances are numeric, not performance) — ~ llvmpipe's transcendentals may
differ more than RADV's; set the tolerance from a mesa/llvmpipe run, not from the Radeon run, if CI
matters.

Why this design is not a one-off: it is the *same* test that keeps a Vimix-hosted shader honest, because
the shader text and uniform table are shared. Vimix itself is then just another host — unverified by
test (~ it would need a screenshot comparison, which I would not automate).

### 6.5 Two bugs the parity test already caught (evidence it earns its keep)

1. A **half-pixel** error in `px`: `(gl_FragCoord.x - 0.5 - 0.5W)/H` instead of
   `(gl_FragCoord.x - 0.5W)/H` — 0.5 px of screen = 2.2 source px on the default fold. Caught by
   the `u,v` diff immediately.
2. A **v flip** at the source fetch that produced an entirely wrong image (mean 0.38 linear). Caught
   by the whole-image test; the map diff alone would not have caught it, because the *map* was right
   and only the *sampling* was wrong. That is the argument for having both level-1 (map) and level-3
   (image) cases.

Both bugs are the kind that a "looks fine to me" review passes and a VJ set discovers at 3 a.m.

---

## 7. The map-baking question

### 7.1 Does the map depend on the source? No — verified

`build_maps(width, height, P, seed, src_w, src_h, out)` (`mapping.py:117-118`) takes **no source
image**: only the parameter array, the seed, the output size and the source *dimensions*. So with
static parameters the map is a pure function of (params, time, output size, source size) and can be
computed once into a texture. This is the premise of the optimisation, and it holds — including for
fractional `fold.n` (one map, `wedge_x`), the calm-zone mask (screen-space only), the per-wedge hue
(travels in a second channel), and the core disc (a coordinate blend inside the map).

Two caveats that do break it:

- **`src_w, src_h` are inputs.** `to_source` scales by `src_h` (`mapping.py:114`), so the map is only
  valid for one source size. A video whose resolution changes mid-set (or a Clone whose render size
  changes with the window) invalidates the bake. Fix: bake in *normalised* coordinates (divide by
  src_h at the end, multiply in the resample pass) and the bake survives any source size — a small
  change to `to_source`, and worth doing if the bake ships.
- **Any parameter moving invalidates the whole map**, because the noise fields are sampled in screen
  space and every parameter changes them globally. There is no partial invalidation.

### 7.2 What it costs when the map is recomputed every frame

Measured, §5.2: **7.13 ms** at 1080p60 (oct=3), 144 fps ceiling; **25.45 ms** at 4K (39 fps).
Add the resample (0.16 / 0.50 ms) and the rest of the frame (§5.4). So:

- **1080p, Vimix-hosted single pass, map recomputed every frame: 7.3 ms of shader = 137 fps
  ceiling.** With 60 fps target and ~4 ms of decode/upload/compositing, that is ~66% of the budget
  used by the fold. Tight but *fine* — it leaves room for Vimix's own filters and blending on top.
- **4K single pass, recomputed: 25.5 ms = 39 fps.** Cannot hold 60. At 4K the options are 30 fps,
  or the cached map in a multi-pass host, or fewer octaves.

### 7.3 Does the bake stay worthwhile?

| design | 1080p map cost | 4K map cost | extra state | where it works |
|---|---|---|---|---|
| single pass, recompute (Vimix) | 7.13 ms | 25.45 ms | none | Vimix, headless |
| two pass, map cached (headless / standalone) | 0.16 ms | 0.50 ms | 2×RGBA32F textures = 66 MB @1080p, **265 MB @4K** | headless, standalone |
| map cached but regenerated on change | 0.16 ms steady, 7.13 ms on the change frame | 0.50 ms steady, 25.45 ms on change | same | headless, standalone |

265 MB of map texture at 4K is real money on a shared-memory iGPU (16 GB reserved for the GPU ~), and
the map has to be regenerated on *every knob move* — which is exactly when you are performing. So the
bake does **not** pay for itself as an instrument feature on this hardware: it converts a steady 7 ms
into a steady 0.16 ms plus a 7 ms spike on every parameter change, and a moving knob moves a
parameter every frame. Verdict:

- **Vimix single-pass: do not bake.** Recompute. It fits at 1080p.
- **Headless host: bake when rendering stills/prints** (a still is one frame; the bake is irrelevant)
  and bake in the *offline video* case where parameters are keyframed at a low rate.
- **4K live: neither fits.** Drop to 30 fps or reduce quality.

### 7.4 The better trade: adaptive quality, not baking

Since the cost is dominated by two things that are cheap to reduce — `warp.oct` (12 of the 26 simplex
evaluations at oct=3) and the fifth decimal place of `wedge.*` — the right knob is a **quality level
that follows motion**:

| situation | what to do | measured cost @1080p |
|---|---|---|
| nothing moving (a still look, video flowing through it) | full quality, oct=3-4 | 7.1-8.0 ms |
| a knob is being turned | oct=2 while moving, back to 3-4 after ~200 ms of quiet | 6.4 ms |
| 4K | oct=2 + skip the separate tone zone + no core wobble | ~21.8 ms (still 46 fps) |

That is a 15-25% saving, not an order of magnitude — the honest read is that the fold is affordable
at 1080p with full quality and the adaptive trick is a small cushion, not a strategy. The big lever
would be a *cheap* noise (fewer fields: drop `g5`, use 1 fBm for the per-wedge drift with 5 sampled
offsets — 5 evaluations instead of 10, saving ~19%), which costs the "no two wedges identical"
property in a subtler way. I would not do it before measuring whether 7 ms is actually a problem in
Vimix, where the fold shares the GPU with Vimix's own compositing.

---

## 8. Video in the live path

### 8.1 Decode path: recommendation and why

**For the Vimix host: nothing to do.** Vimix already has a player (`File`/`Movie` sources with
ffmpeg/GPU-accelerated decode ✓ docs), a Clone source (41) that copies any source, SRT/network
receivers (24), capture (21) and screen capture (22) sources, and a Custom GStreamer pipeline source
(20). The shader sits on a Clone and never sees a decoder. This is the single largest reason the
Vimix route wins: the decode path is somebody else's solved problem, and it is the part with the
most failure modes (pacing, underrun, seek, timebase).

**For the headless host**, measured on this box (Appendix A8):

| option | throughput | verdict |
|---|---|---|
| `ffmpeg` subprocess, `-pix_fmt yuv420p` | **1.43 ms/frame**, 698 fps | lowest bytes; needs YUV→RGB in the shader (a 6-line BT.709 matrix) |
| `ffmpeg` subprocess, `-pix_fmt rgb24` | 2.83 ms, 353 fps | simplest; **but** RGB8 uploads at 2.04 ms because of 3-byte alignment |
| `ffmpeg` subprocess, `-pix_fmt rgba`/`bgr0` | 3.3-3.5 ms | 8.3 MB but uploads at 0.48 ms |
| PyAV `to_ndarray(rgb24)` | 3.73 ms, 268 fps | a Python dependency; slower than a pipe here |

Recommend **`ffmpeg -f rawvideo -pix_fmt yuv420p` on stdout + three plane uploads (R8 + RG8)** =
1.43 + 0.24 = **1.67 ms/frame**, with BT.709 YUV→RGB in the fragment shader. Second choice:
`-pix_fmt rgba` if shader simplicity beats 1 ms. Avoid `rgb24` (the upload penalty eats the decode
saving). Avoid PyAV here: it is 2.6× slower than the pipe on this machine and adds a dependency that
`params.py` does not need.

Colour handling to state explicitly: assume **8-bit YUV420 limited range, BT.709** for HD and
BT.601 for SD (~ ffmpeg will tell you; `ffprobe -show_entries stream=color_space,color_range`).
kaleido's CPU path converts to linear float via `srgb_to_linear` (`render_cpu.py:22-23`), so the
shader path should do YUV→RGB (BT.709 matrix, 16-235 → 0-255) → sRGB→linear → fold → grade →
linear→sRGB. Every one of those steps is a place to lose a stop, so it wants a one-frame golden test
(§6.4 case 3 covers it, since the reference video frame goes through the same conversion on the CPU
side).

### 8.2 Pacing, underrun, timebase

- **Free-running display clock, not the video timebase.** The map's time coordinate is
  `time * warp.speed` (`mapping.py:138`) and the source's time is irrelevant to it: the map is a
  pure function of (params, time) and the video flows *through* it. So run the noise clock on the
  display clock (monotonic wall clock since start). This is the correct choice and it is what makes
  video nearly free: with the default `warp.speed = 0.0` (`params.py:30`) the map is **completely
  static** and the whole picture is the video moving through a fixed fold — which is exactly the
  VJ-useful default.
- **Frame selection: newest available, drop the rest.** At 2.83 ms decode against a 16.7 ms budget
  there is 6× headroom, so underrun only happens on seek, disk stall or a 4K source. Policy:
  non-blocking read, use the newest complete frame, hold the previous texture on underrun (never
  show a black frame mid-set), and expose a counter of dropped frames. A hold is invisible on a
  fold; a black flash is not.
- **Never block the render thread on decode.** Decode on a worker thread, publish with a
  double-buffered texture (or a 3-deep ring), and let the render loop take "latest".
- **`time` must be sent to the shader as a float, accumulated in float64 on the host** (frame-count
  × a float dt drifts; accumulate `perf_counter()` deltas in double and send fp32 each frame).
  `iTime` from Vimix is that clock, already (~).
- **Clamp the per-frame time step.** If a stall drops 250 ms, the next frame's `Δtime` would be 15×
  a 60 fps step; clamp `Δtime ≤ 1/30 s` in the host so the noise never jumps. Measured context:
  `warp.speed=1` at 60 fps moves the map by 1.2 px median; at 24 fps, 2.9 px; a 250 ms jump would be
  ~7 px median — a visible jolt rather than a strobe (§8.3 for the numbers).

### 8.3 What will visibly strobe (measured), and the mitigations

Determinism first: the render path is **pure** — I grepped `mapping.py`, `noise.py`, `render_cpu.py`,
`grade.py` and the only RNG in the whole path is the dither in `encode()` (`grade.py:145`, seeded);
two identical builds of the map are **bit-identical** (Appendix A9). So nothing re-seeds, nothing
flickers by itself. What strobes is *motion per frame*. Measured displacement of the source
coordinate between two frames, 960×540 output, 4096-wide source (Appendix A9):

| what is moving | frame-to-frame displacement | verdict |
|---|---|---|
| `warp.speed=0.25` at 60 fps | d50 0.24 px, p99 0.98 | smooth |
| `warp.speed=0.5` at 60 fps | d50 0.48 px, p99 1.9, 15.8% of pixels > 1 px | smooth |
| `warp.speed=1` at 60 fps | d50 1.21 px, p99 4.6, 3.2% > 4 px | **at the edge**; image Δ 2.1/255 mean |
| `warp.speed=1` at 30 fps | d50 2.36 px, p99 9.1, 29% > 4 px | judder |
| `warp.speed=1` at 24 fps | d50 2.92 px, p99 11.4, **39% > 4 px** | judder |
| `warp.speed=2` at 60 fps | d50 1.84 px, 13% > 4 px | visible stepping |
| `warp.speed=4` at 60 fps | d50 3.23 px, 43% > 4 px | strobe; image Δ 5.6/255 |
| `warp.speed=8` at 60 fps | — | image Δ **9.1/255 mean** — reads as noise |
| `wedge.rot` +0.083°/frame (10° in 2 s) | d50 0.08 px | smooth |
| `wedge.rot` +0.33°/frame (10° in 0.5 s) | d50 0.31 px, p99 2.7 | smooth |
| **`fold.n` +0.0167/frame** (5→9 over 4 s) | **d50 7.4 px, 70% > 4 px** | **gross strobe** |
| `fold.n` +0.0333/frame (2 s) | d50 14.7 px | unusable |

Conclusions, with numbers:

1. **`warp.speed` is the strobe knob**: keep it ≤ ~1.0 at 60 fps, ≤0.5 at 30 fps, ≤0.25 at 24 fps.
   These are *rates*, so express them against the frame rate if the piece might play at 30.
2. **`fold.n` is continuous but not temporally smooth.** The map is continuous in `n` (that is what
   `wedge_x` buys), yet the derivative of the map with respect to `n` is huge everywhere, so any
   per-frame change re-folds the whole image: 0.017/frame already moves the source coordinate 7 px
   median. **Do not put `fold.n` on a continuous knob and drag it live** — step it (integer snap) or
   ramp it over ≥4 s, or only change it while the source is paused. If a smooth morph between fold
   counts is wanted, that is a different trick: crossfade two *renders* (two Clones in Vimix, with
   alpha), which is exactly the ghosting kaleido was built to avoid *within* a fold — so it should be
   an explicit effect, not the default.
3. The per-wedge drift (`wedge.*`) and `fold.soft`, `warp.amp`, `warp.freq` are all temporally
   gentle — the imperfection cluster is safe to perform with. Good, because it is the identity.
4. **Smoothing**: put the smoothing in the host, not the shader. A one-pole filter per parameter
   (`v += (target-v) * (1 - exp(-dt/tau))`) with τ ≈ 60-120 ms turns a 7-bit MIDI step into a glide
   and costs nothing. `README.md:170` already anticipates this ("spring smoothing for live control").
   For `warp.speed`, smooth the *speed*, not the time, and integrate time on the host (that is the
   "speed-integrated phases" note in the same sentence).

### 8.4 The AI stages with video

- **`--upscale` (`README.md:124-128`)**: it is a per-source pass, cached on disk, and the README says
  the caching-on-the-source is what keeps it from flickering ("Because it runs on the source, not per
  frame, it cannot flicker in video"). For video that means exactly one thing: **pre-process the
  clip once, offline** — decode → upscale per frame → encode → a new, larger clip that Vimix plays as
  a normal source. Cost is the still cost times the frame count: the README's ~5-6 min for a 1024 px
  still on this CPU means a 2-minute 30 fps clip (3,600 frames) is **150-360 hours** on this box ~.
  That is the honest number, and it says: for video, **do not upscale** — or upscale a few hero
  clips, once, on a borrowed GPU, and keep the folded source at its native resolution. At 1080p out,
  a 1080p source is already 1:1 in the calm zone, which is where sharpness is judged.
- **`--post` deblur (`README.md:129-137`)**: 1x full-resolution model. CPU ~7 min/1080p frame, Vulkan
  on this iGPU ~80 s, user's log 405 s for one final. Live it would need to run in ≤7 ms: that is a
  **~11,000×** gap from the Vulkan number. Not viable per frame, not close, and no plausible
  optimisation closes it (the model itself is a full-resolution RRDBNet stack).
  What it *could* be: an offline finishing pass on the recorded output (record 3 minutes → 3,600
  frames × 80 s = 80 hours ~; so: not even that, except for short loops or a few stills).
  **Conclusion: the live path is fold + grade on an already-good source. Full stop.**

### 8.5 Output side

- **Live display**: Vimix's own output to a projector/window, at whatever the output resolution is
  (Vimix does video mapping to all connected monitors ✓ docs). Recommend **1080p output** on this
  iGPU; 4K is 39 fps single-pass with the map recomputed (§5.2).
- **Recording**: Vimix records its output ✓ docs — no work needed. The headless host would use
  PyAV or an ffmpeg pipe (`-f rawvideo` in, `libx264`/`libx265` out, with `-pix_fmt yuv420p` and an
  explicit colour matrix so the recording matches the screen).
- **Into a bigger Vimix session**: if kaleido runs headless, its frames can enter Vimix as a Custom
  GStreamer pipeline source (20) over shared memory (`shmsrc`) — that is the low-latency path ~ — or
  as an SRT stream (Vimix has an SRT receiver, 24 ✓), which costs an encode and a few hundred ms ~.
  But if kaleido is *itself* a Vimix shader, none of this applies: it is already in the session,
  mixable with everything else. That is the practical argument for the Vimix route in one line.

---

## 9. The mix parameter

Ryan wants the original-vs-folded mix back, and Vimix can do it with two sources and alpha. I would
expose **both**, because they are different instruments:

**(a) Host-level mix (Vimix alpha on two Clones).** Free, already there, and it lets each side have
its *own* filter chain (the original with its own shader effects, exactly the thing Ryan did
before). Cost: one extra source rendered per frame (~full-screen pass), and the mixing curve is
Vimix's alpha (`/vimix/<t>/alpha f 0.5`, optional animation duration in ms ✓ OSC docs).

**(b) A `mix` uniform inside the shader.** Costs almost nothing — the shader already has the
unfolded source coordinate lying around (`plx, ply` in polar mode, `mapping.py:169-170`), so
`source_colour = sample(to_source(pl * core.scale))` is one extra fetch (0.16 ms-class at 1080p,
i.e. ~2% of the frame). What it buys is that the mix can be **shaped by the fold's own geometry**
rather than being a flat crossfade:

- fold inside the calm zone, original outside: `mix = m` (or `mix = smoothstep(0.3,0.7,m)` for a
  soft edge) — the calm zone becomes a *window* onto the un-folded picture. This is the composition
  the tool is built for (a quiet area for text) made literal: the text zone shows the real photo.
- a shaped wipe following the noisy superellipse: `mix = calm_mask(box_d(p; safe.cx+δ))` — an
  organic, wobbling reveal that no linear crossfade can do, and it is one more `box_d` (2 simplex
  evaluations, ~0.5 ms at 1080p).
- a wipe following the hub: `mix = smoothstep(r0, r1, core_r)` — the fold grows out from the centre.

**Recommendation: (b) is the better instrument parameter**, because it multiplies the tool's
expressive space by the geometry it already has instead of adding a second render; and (a) stays
available for the case where the two sides need different *effects* (not just different geometry).
Implement `mix` as `float mix` plus `float mix_shape` (0 = flat, 1 = by calm mask, 2 = by radius,
3 = by superellipse wipe) — four curves, one uniform each, and the shape parameter is
integer-stepped, so 7-bit is plenty. Note the interaction with `core.*`: the core disc already blends
toward the unfolded source (`mapping.py:208-211`), so a `mix_shape=2` wipe and the core disc are the
same idea at different radii — expose them as one idea to the performer.

---

## 10. Parameter grouping for hardware control

From `DEFAULTS` (`params.py:24-78`) and `NAMES` (`:82-93`). The identity is the **imperfection
cluster**, not zoom: `warp.amp/freq` and `wedge.rot/scale/hue/shift`, plus the fold's own character
(`fold.n`, `fold.soft`) and the calm zone's shape. Zoom (`view.logzoom`, `src.scale`) is a framing
move, not the idea.

### 10.1 The 14 that deserve hardware, in four groups

**Group A — the fold itself (identity)**
| param | range | type | notes |
|---|---|---|---|
| `fold.n` | 3-12 | **must be stepped/smoothed** | continuous in the map but strobing per frame (§8.3); snap to integers or ramp ≥4 s. This is the single most important control and the one that needs the most care. |
| `fold.rot` | ±180° | continuous, 7-bit is coarse | 1 MIDI step (2.83°) moves the source coordinate **66 px median** (measured, A10) — needs 14-bit, or a smooth filter (τ≈100 ms) that turns steps into a glide |
| `fold.soft` | 0-0.9 | continuous | 1 step = 0.64 px median: fine |

**Group B — the warp (the seams wander)**
| param | range | type | notes |
|---|---|---|---|
| `warp.amp` | 0-3 | continuous | 1 step = 0.76 px median: **7-bit is genuinely fine here** |
| `warp.freq` | 0.5-4 | continuous, log-scaled knob | 1 step = 1.24 px median: fine, but the knob should be logarithmic (it is a *size*) |
| `warp.speed` | 0-1 (clamped) | continuous, **clamp by frame rate** | ≤1.0 at 60 fps, ≤0.5 at 30 (§8.3); smooth the speed, integrate time on the host |
| `warp.oct` | 1-4 | **stepped is fine** | it is a detail-resolution control; the map is continuous in it (fractional octaves fade in) so a continuous knob works, but 1 step = 0.09 px median → invisible. Put it on a knob, not a fader. |

**Group C — the per-wedge drift (no two wedges alike)**
| param | range | type | notes |
|---|---|---|---|
| `wedge.rot` | 0-12° | continuous | 1 step = 0.18 px: fine at 7-bit |
| `wedge.scale` | 0-0.2 | continuous | 1 step = 0.23 px: fine |
| `wedge.hue` | 0-20° | continuous | moves no geometry, only hue: 7-bit fine |
| `wedge.shift` | 0-0.3 | continuous | 1 step = 0.96 px: fine but at the edge — prefer 14-bit or smoothing |
| `wedge.freq` | 0-3 | continuous, log knob | a *size* (how many drift lobes round the circle) |

**Group D — the calm zone (composition)**
| param | range | type | notes |
|---|---|---|---|
| `safe.wobble` | 0-0.4 | continuous | organic edge wobble: the character of the zone |
| `safe.feather` | 0.1-0.8 | continuous | 1 step = 0.04 px: fine |
| `safe.power` | 2-8 | continuous, **log/stepped** | 2 = ellipse, high = rectangle; strongly non-linear, so map it logarithmically |
| `core.radius` | 0-0.3 | continuous | 1 step moves only the disc edge (12.6 px p99, measured) — fine, it is an edge not a texture |

That is 18; if the controller has fewer, drop in this order: `safe.power` → `wedge.freq` →
`core.radius` → `warp.oct` → `safe.feather`. Keep A and B: they are the instrument.

### 10.2 What must not be exposed

- **Derived / resolved values**: `fold.cx`, `fold.cy` (auto-placed away from the zone, `params.py:220-224`),
  `fold.seam` (computed from the hub-to-zone direction, `:235-242`), `safe.cx/cy/hw/hh`,
  `safe.tcx/tcy/thw/thh`, `safe.on`, `safe.ton`, `calm.zoom` and `core.radius` **defaults** (`:231-234`).
  These come out of `resolve()`; a performer touching them breaks the relationship that makes the
  zone and hub agree. (`core.radius` is the one exception: exposing an *override* is useful — see
  group D — but then it stops following `fold.mode`.)
- **Modes as floats**: `fold.mode` (0/1) and `grade.calm_mode` are enum switches, not knobs. Put them
  on buttons.
- **`grade.*` exposure**: `exposure`, `vignette`, `desat` are *post* controls that belong on Vimix's
  own colour/blend chain if it has one (~ it has blend modes and filters) or on four extra faders at
  most. `calm_dim`, `calm_knee`, `calm_ceiling` are for the `slide` look and belong to *setup*, not
  performance.
- **`time`**: driven by the host clock, never sent by a controller. `warp.speed` is the performance
  parameter.

### 10.3 Resolution notes (measured, A10)

Displacement per **one 7-bit MIDI step** (1/127 of a plausible full range), 1080p-class fold on a
4096-wide source, in source pixels:

| param | step | d50 | p99 | verdict |
|---|---|---|---|---|
| `src.ox` / `src.oy` | 0.0047 | 10.2 px | 10.2 px | **7-bit visibly steps** — use 14-bit or a pan gesture |
| `src.rot` | 1.42° | 36.9 px | 82 px | **steps badly** |
| `src.scale` | 0.0079 | 11.8 px | 26 px | steps badly |
| `view.logzoom` | 0.0079 | 11.7 px | 26 px | steps badly |
| `fold.rot` | 2.83° | 66.9 px | 199 px | **steps badly** |
| `fold.n` | 0.024 | 20.9 px | 352 px | must be stepped deliberately |
| `warp.freq` | 0.024 | 1.24 px | 12.4 px | fine |
| `warp.amp` | 0.024 | 0.76 px | 2.9 px | fine |
| `wedge.shift` | 0.0024 | 0.96 px | 3.9 px | fine (at the edge) |
| `wedge.rot` | 0.094° | 0.18 px | 1.5 px | fine |
| `fold.soft` | 0.0079 | 0.64 px | 3.5 px | fine |

The pattern is clear and useful: **the imperfection controls are 7-bit-safe; the framing controls are
not.** That is a happy accident of the tool's design (small displacements are what imperfection *is*)
and it means a cheap 7-bit controller can perform the identity of the tool; the framing moves
(pan/zoom/rotate/hub) want 14-bit or a smoothing filter.

---

## 11. Player, layers: what Vimix supplies, what needs the standalone

**Supplied by Vimix (do not build):** file/movie playback and decode ✓; still images; screen
capture (22), capture cards (21), SRT/network sources (24), Custom GStreamer pipelines (20) ✓;
Clone sources (41) so one source can carry many different folds ✓; Shader sources (50) ✓; groups and
the mixing circle; geometry/video mapping to all monitors ✓; sessions (`.mix`) ✓; recording and
streaming (SRT, shared memory) ✓; OSC in with per-attribute animation durations ✓; TouchOSC
compatibility ✓ docs.

**Genuinely requires the standalone/headless path:**

1. **Stills and prints at full quality** — 4K/8K, unsharp in the exact CPU sense, dither, no
   realtime constraint. A print is not a frame.
2. **The parity/continuity test suite** — it needs a deterministic offscreen renderer that can be
   driven from pytest, which Vimix is not.
3. **Anything needing more than one pass on the *kaleido* output** — footprint-exact sampling,
   a real source pyramid, a proper `ambient_tint` blur, and (if it ever matters) the AI deblur.
4. **Batch renders** (`batch.py`'s job today): contact sheets, `explore`, recipe sweeps. Those stay
   CPU/still-side and can keep using the existing code unchanged.

**Nothing else.** Playback, mixing, layering, output, recording and OSC are Vimix's.

---

## 12. Risks, and what would falsify this plan

**Ranked risks:**

1. **Vimix's custom shader may not allow what the fold needs.** Specifically: (a) `dFdx`/`dFdy`
   legality — I could not read its `#version` preamble; (b) whether a Clone's texture is mipmapped
   (needed for `textureLod`); (c) whether 46 declared uniforms is acceptable (Vimix has "user defined
   uniforms" ✓ but the practical limit and the OSC round-trip cost per uniform are unknown ~);
   (d) whether the input is 8-bit sRGB (banding in the calm roll-off) or float. **Falsifier:** if
   (a) and (b) are both no, the AA strategy falls back to strategy 1 (3-tap analytic footprint, no
   derivatives) which costs ~3× the cheap map — still fits at 1080p, and the plan survives. If (c) is
   no, split the parameters: send the 14 performance ones as uniforms and bake the other 32 into the
   shader text (regenerating the file on change is one OSC string, per Vimix's `code`/`filter`
   targets — ~ which makes "recompile on a scene change" viable).
2. **The 7-bit controller steps visibly on the framing moves** — measured, §10.3. **Falsifier:** if
   `fold.rot` on the actual controller steps audibly/visibly (66 px/step), the mitigation is a host
   smoothing filter, which is 5 lines; the instrument survives either way.
3. **`fold.n` strobes when dragged** — measured, §8.3. Not a risk so much as a design constraint;
   put it on a stepped encoder or a slow ramp.
4. **4K is out of reach at 60 fps** on this iGPU (25.5 ms measured). If a show needs 4K60, that needs
   a discrete GPU, not more shader work.
5. **`ambient_tint` and the `slide` look's auto-gain do not fit a single pass** (§4.5). If Ryan wants
   the slide look live, that is a second pass or a host-side reduction.
6. **8-bit intermediate banding** in the calm-zone shoulder if Vimix's chain is 8-bit. Mitigation:
   dither (Vimix grain) or accept it (the shoulder is dark, which is where 8-bit is worst).

**What would falsify the recommendation outright:**

- If Vimix's custom-shader path turns out to be **single-pass with no shader-to-shader chaining on a
  single Clone** (i.e. one filter only, no stacking), then the AA prefilter strategy (stage the
  source through Half-resolution + Gaussian filters before the shader) is unavailable and the
  footprint must be computed in-shader. That is still fine at 1080p — it changes the plan from "cheap"
  to "works", not from "works" to "doesn't".
- If the OSC uniform path has **per-message latency or a low rate limit** (unknown ~), a 60 Hz knob
  stream would lag or coalesce. Measured context: the shader tolerates 46 floats per frame trivially;
  the risk is entirely on Vimix's OSC thread. Falsifier: send 46 uniforms at 120 Hz for a minute and
  watch Vimix's frame time.
- If a *single* 1080p pass with the full noise in Vimix's own compositing comes in **above 16.7 ms**
  (my 7.1 ms is the shader alone, on a bare context — Vimix adds its own render targets, blending and
  whatever else is on screen), then the live instrument needs the cheaper noise (§7.4) or 720p.

**What I could not verify at all** (and would check first, in this order): the GLSL preamble/version
Vimix compiles custom shaders with; whether `iChannel0` on a Clone is mipmapped; Vimix's internal
texture format for a Clone; the cost of `uniform` OSC messages at 120 Hz; whether
`iChannelResolution[]` is populated.

---

## 13. First three steps, smallest first

**Step 1 (an afternoon): prove the single-pass fold in Vimix with only the identity uniforms.**
Write `kaleido.glsl` with `mainImage`, the noise port, `wedge_x`, `fold_angle`, curl warp, per-wedge
drift and the calm zone — no grade, no core, no mix, no AA — with **8 uniforms** (`fold.n`,
`fold.soft`, `fold.rot`, `warp.amp`, `warp.freq`, `wedge.rot`, `wedge.hue`, `safe.wobble`) declared
from a generated table. Put it on a Clone in Vimix, drive the 8 by OSC from the controller. Success
criterion: the fold looks like kaleido's fold, the seams wander, no two wedges are identical, and the
frame rate holds 60 at 1080p. This also answers the four unknowns in §12 (preamble, mipmaps,
format, OSC rate) — read them off the working shader.

**Step 2 (a day): the headless harness and the parity test, before adding features.**
~150 lines of moderngl: load the *same* `.glsl`, generate the uniform array from `params.NAMES`,
supply `iChannel0` from a decoded video frame, write a PNG. Then `tests/test_gpu_parity.py` with the
five cases in §6.4 and the tolerances in §6.3. This must exist before the shader grows, because every
later feature (core disc, grade, mix) is checked by it for free, and because the two bugs I already
hit (half-pixel, v-flip) were both caught this way and neither would have been caught by eye.

**Step 3 (a day): finish the port in the shader — core, grade, mix — and push unsharp to Vimix.**
Add `core.*`, the per-pixel parts of `grade` (exposure, `range` shoulder, desat, edge vibrance,
vignette), and the `mix`/`mix_shape` uniforms (§9). Put Vimix's `Unsharp mask` filter on the Clone
for `render.unsharp`, and a Half-resolution resample before the shader if the footprint strategy
needs prefiltering. Then run the continuity sweeps against the shader (`test_continuity_gpu`) and
walk the acceptance checklist (§3) item by item, writing down pass/fail per property with the numbers
from the harness.

After those three, the remaining work is *performance tuning in Vimix's real context* and the
parameter mapping (§10) — not architecture. The standalone multi-pass renderer gets built only if a
property in §3 fails and the fallback column is not acceptable.

---

## Appendix A — probes and their output

All probes are in `/home/experimance/.hermes/cache/scratch/rtprobe/` (throwaway, not in the repo).
`kalref/` is a copy of the repo's `kaleido/*.py` so that nothing inside the repo was touched
(no `__pycache__`, no numba cache written there); `presets/` likewise copied. Every command was run
with `TMPDIR=/home/experimance/.hermes/cache/scratch` and `uv run --quiet --with moderngl --with
numba --with numpy --with pyyaml --with opencv-python-headless [--with av]`.

### A1. GL context, both ways

```
$ uv run --with moderngl --with numpy python probe_ctx.py
moderngl 5.13.0
backend=None OK  version=460  renderer=AMD Radeon 780M Graphics (radeonsi, phoenix, LLVM 20.1.2, DRM 3.64, 7.0.0-43-generic)
   vendor: AMD | GL: 4.6 (Core Profile) Mesa 25.2.8-0ubuntu0.24.04.5
   max_tex: 16384 | samples: 8
   max_frag_uniform_components: 16384
backend='egl' OK  version=460  renderer=AMD Radeon 780M Graphics (...)
backend='glx' FAILED: ValueError: Cannot find supported backend: 'glx'

$ uv run --with moderngl --with glfw python probe_win.py
glfw.init: 1 []
window: <glfw.LP__GLFWwindow object at 0x...> []
ctx: AMD Radeon 780M Graphics (radeonsi, phoenix, LLVM 20.1.2, DRM 3.64, 7.0.0-43-generic) 460
```

(Either host works: EGL surfaceless for headless/CI, GLFW for a window. `glx` is not available
through moderngl on this box.)

### A2. Noise port parity (the hash claim, verified)

```
$ python probe_noise.py
oct=1.0: fbm  max|d|=2.526e-06 mean=2.734e-07 >1e-3: 0/4096 | simplex max|d|=2.526e-06 >1e-3: 0/4096
oct=2.0: fbm  max|d|=2.144e-06 mean=2.656e-07 >1e-3: 0/4096 | simplex max|d|=2.526e-06 >1e-3: 0/4096
oct=3.0: fbm  max|d|=1.889e-06 mean=2.773e-07 >1e-3: 0/4096 | simplex max|d|=2.526e-06 >1e-3: 0/4096
   worst: p= [6.5109 5.9164 2.5759] cpu= 0.094872 gpu= 0.094874
```

4096 random points in [-8,8]² × [0,6], seed 1. **The `noise.py` docstring's GLSL-portability claim
holds**, at float32 rounding. This is what makes the parity test a real test rather than a tolerance
exercise.

### A3. Map parity, three parameter sets

```
$ python probe_map.py     # 320x180 output, 1024x1024 source, seed 1
--- polar left (defaults) ---
  u       median=1.562e-02 p99=1.226e-01 p99.9=1.322e-01 max=1.367e-01  pixels>0.01: 33355/57600 (57.9%)
  v       median=4.663e-02 p99=3.336e-01 p99.9=3.583e-01 max=3.693e-01  pixels>0.01: 42077/57600 (73.1%)
  hue     median=4.098e-08 p99=4.834e-07 p99.9=1.319e-06 max=1.194e-05  pixels>0.01: 0
  m       median=0.000e+00 p99=3.725e-07 p99.9=5.364e-07 max=7.153e-07  pixels>0.01: 0
--- frame centre (preset frame) ---
  u       median=1.752e-02 p99=1.081e-01 max=1.113e-01
  v       median=6.104e-05 p99=5.493e-04 max=1.160e-03
  hue     median=7.660e-08 max=9.425e-07 ;  m median=5.960e-08 max=9.239e-07
--- frost, safe none ---
  u       median=2.563e-03 p99=2.039e-02 max=2.563e-02
  v       median=1.215e-02 p99=1.048e-01 max=1.195e-01
  hue     median=1.447e-07 max=1.488e-05 ;  m identical (0)
```

u, v in source pixels of a 1024-px source. `hue` and the masks agree to float32 noise; the geometry
agrees to ~1e-2 px with the libm `asin` (§A4) — 1/100,000 of the source width.

### A4. Transcendental accuracy on this GPU (the actual precision story)

```
$ python probe_trans.py     # 4096 samples, x in [-4,4]
  sin            max|err|=3.598e-07  p99=2.970e-07
  cos            max|err|=2.478e-07  p99=1.919e-07
  atan2(x,1)     max|err|=2.942e-06  p99=1.950e-06
  asin           max|err|=3.904e-04  p99=3.774e-04     <-- the outlier
  exp(0.1x)      max|err|=1.178e-07  p99=8.114e-08
  pow(x,3.7)     max|err|=1.344e-04  p99=7.995e-05
  log            max|err|=2.521e-07  p99=1.824e-07
  inversesqrt    max|err|=1.710e-07  p99=9.646e-08
```

### A5. Attributing the map error to `asin`, and the fix

```
$ python probe_map2.py     # same three cases; map.frag vs map_atan.frag
--- plain asin ---
  u       median=1.562e-02 p99=1.226e-01 p99.9=1.322e-01 max=1.367e-01
  v       median=4.663e-02 p99=3.336e-01 p99.9=3.583e-01 max=3.693e-01
--- asin via atan ---
  u       median=2.441e-04 p99=1.587e-03 p99.9=1.115e-02 max=8.386e-02
  v       median=5.493e-04 p99=4.028e-03 p99.9=1.400e-02 max=1.183e-01
```

`asin(y) = atan(y, sqrt(1-y²))` in `fold_angle`: **65× smaller median error**, 4× smaller worst case.
Not needed for a picture, useful for a tight test.

### A6. Frame times (map pass vs resample pass)

```
$ python probe_perf.py     # wall clock around glFinish, 60 iterations, 2048x2048 source
size                         pass  ms/frame     fps
1920x 1080         map only, warp.oct=1      5.46    183.2
             resample only (map cached)      0.16   6354.3
1920x 1080         map only, warp.oct=2      6.38    156.7
             resample only (map cached)      0.16   6151.5
1920x 1080         map only, warp.oct=3      7.13    140.2
             resample only (map cached)      0.15   6579.4
1920x 1080         map only, warp.oct=4      8.04    124.3
             resample only (map cached)      0.16   6173.2
3840x 2160         map only, warp.oct=1     18.29     54.7
             resample only (map cached)      0.53   1886.4
3840x 2160         map only, warp.oct=3     25.45     39.3
             resample only (map cached)      0.49   2030.4
3840x 2160         map only, warp.oct=4     31.15     32.1
             resample only (map cached)      0.50   2017.9
```

### A7. Whole-image parity on a decoded video frame (and the wrap-mode lesson)

```
$ python probe_parity2.py  # 640x360 out, decoded frame 90 of a 1920x1080 h264 clip, t=0.0 and t=2.5
t=0.0: inside 57.7% of frame
   inside: mean|d|=0.0081 p99=0.1077 max=0.2673  (linear light, 0..1)
   all:    mean|d|=0.0149 p99=0.2183 max=0.6156
   8-bit inside: mean=1.96/255 p99=28 >2: 17.24%   | whole frame mean=3.33/255
t=2.5:
   inside: mean|d|=0.0090 p99=0.1112 max=0.2393
   all:    mean|d|=0.0143 p99=0.2043 max=0.5956
   8-bit inside: mean=2.17/255 p99=29 >2: 19.28%   | whole frame mean=3.22/255
```

The same comparison with `GL_REPEAT` instead of mirrored addressing (i.e. what you get if you do not
port `_wrap`): whole-frame mean |Δ| **0.3794** linear, 8-bit mean **94.9/255** — an unrelated image.
42% of the map's output coordinates fall outside the source on a default `safe.area=left` fold, so
the wrap mode is not a corner case.

### A8. Decode and upload

```
$ python probe_video.py   /  probe_video2.py      # 1080p h264, 240 frames
ffmpeg pipe rgb24      6.2 MB/frame :   2.83 ms/frame ( 353.1 fps)
ffmpeg pipe rgba       8.3 MB/frame :   3.51 ms/frame ( 285.2 fps)
ffmpeg pipe yuv420p    3.1 MB/frame :   1.43 ms/frame ( 698.5 fps)
ffmpeg pipe bgr0       8.3 MB/frame :   3.25 ms/frame ( 307.7 fps)
PyAV decode->rgb24                  :   3.73 ms/frame ( 267.8 fps) over 240 frames

upload Y plane R8 (yuv420p)       2.1 MB :   0.16 ms
upload CbCr plane RG8 (yuv420p)   1.0 MB :   0.08 ms
upload RGBA8                      8.3 MB :   0.48 ms
upload RGB8                       6.2 MB :   2.04 ms
full-frame blit 1080p (1 fetch/px)       :   0.33 ms
```

### A9. Temporal behaviour and determinism

```
$ python probe_temporal.py     # 960x540 out, 1920x1080 source
determinism: two identical builds bit-identical: True
             two identical P arrays identical  : True

A. time advancing (warp.speed), 1/60 s apart:
  warp.speed=0.25   fps= 60  d50= 0.235px p99= 0.978px p99.9= 1.347px  >1px:  0.87%  >4px:  0.00%
  warp.speed=1.0    fps= 60  d50= 1.209px p99= 4.585px p99.9= 6.255px  >1px: 55.56%  >4px:  3.18%
  warp.speed=4.0    fps= 60  d50= 3.227px p99=16.448px p99.9=21.537px  >1px: 86.32%  >4px: 42.50%
B. warp.speed=1 at other frame rates:
  dt=1/24  d50= 2.916px p99=11.369px  >4px: 38.63%
  dt=1/30  d50= 2.362px p99= 9.098px  >4px: 29.07%
  dt=1/60  d50= 1.209px p99= 4.585px  >4px:  3.18%
C. wedge.rot 0->10 over N s, at 60 fps:
  4.0s  d50= 0.039px p99=0.338px  >1px: 0.00%
  1.0s  d50= 0.154px p99=1.352px  >1px: 3.60%
D. fold.n 5->9 over N s, at 60 fps:
  4.0s  d50= 7.376px p99=24.512px  >1px: 92.02%  >4px: 70.53%
  2.0s  d50=14.720px p99=49.072px  >1px: 96.20%  >4px: 84.61%
E. encoded image difference (8-bit mean |d| /255):
  warp.speed=1 dt=1/60       mean=  2.07/255  p99=  12/255  >8:  3.29%
  warp.speed=4 dt=1/60       mean=  5.55/255  p99=  31/255  >8: 21.46%
  warp.speed=8 dt=1/60       mean=  9.08/255  p99=  43/255  >8: 38.24%
  wedge.rot +0.083 deg       mean=  0.17/255  p99=   1/255  >8:  0.00%
  wedge.rot +0.5 deg         mean=  1.04/255  p99=   8/255  >8:  0.93%
```

### A10. Displacement per 1/127 of a plausible knob range

```
$ python probe_res.py      # 960x540 out, 4096x2160 source (an AI-upscaled 4096-wide still)
param           range  step(1/127)   d50 px   p99 px   max px
fold.rot       360.00       2.8346   66.903  199.226  217.804
fold.n           3.00       0.0236   20.892   69.517  352.376
fold.soft        1.00       0.0079    0.640    3.548    3.765
view.logzoom     1.00       0.0079   11.720   25.967   27.043
warp.amp         3.00       0.0236    0.755    2.883    7.155
warp.freq        3.00       0.0236    1.238   12.420   17.456
warp.oct         3.00       0.0236    0.091    0.414    1.335
wedge.rot       12.00       0.0945    0.175    1.533    1.833
wedge.scale      0.20       0.0016    0.230    1.122    1.308
wedge.hue       20.00       0.1575    0.000    0.000    0.000
wedge.shift      0.30       0.0024    0.962    3.904    4.027
src.scale        1.00       0.0079   11.753   26.246   27.413
src.ox           0.60       0.0047   10.205   10.205   10.205
src.rot        180.00       1.4173   36.923   82.453   86.119
core.radius      0.30       0.0024    0.000   12.556   22.592
safe.feather     1.00       0.0079    0.039    0.450    0.564
```

### A11. Repo hygiene

Read-only on the repo: every probe imported a **copy** of `kaleido/{params,mapping,noise,render_cpu,grade}.py`
plus `presets/` into the scratch dir (`kalref/`), so no numba cache or `__pycache__` was created
inside `/home/experimance/Documents/work/tpl/applied_ai_2026/tools/kaleido/`. Nothing was committed;
no system packages were installed; all `uv run` dependency sets were ephemeral.

---

## Appendix B — Closing two of this doc's unknowns (verified 2026-11-25, after writing)

Two of the items marked `?` or `~` above were resolved by reading Vimix's source directly after this
document was written. Both change a recommendation, so read them before acting on §3 and §6.

**B1. The custom-filter preamble is GLSL 330 core, with iChannel0 *and* iChannel1 declared.** ✓
`src/Filter/ImageFilter.cpp` (~lines 40–66) prepends:

```
#version 330 core
out vec4 FragColor;
in vec4 vertexColor;
in vec2 vertexUV;
vec3 iChannelResolution[2];
uniform mat4      iTransform;
uniform vec3      iResolution;
uniform sampler2D iChannel0;
uniform sampler2D iChannel1;
uniform float     iTime;
uniform float     iTimeDelta;
uniform int       iFrame;
uniform vec4      iDate;
uniform vec4      iMouse;
```

then the user's code, then a footer defining `void main()` that fills `iChannelResolution[0..1]` via
`textureSize(...)`, transforms `vertexUV` by `iTransform`, and calls
`mainImage(FragColor, texcoord.xy * iResolution.xy)`.

Consequences: `dFdx`/`dFdy`/`fwidth`, `textureLod`, `textureGrad` and `textureSize` are all **legal**
in a custom filter (GLSL 330 core), so the derivative-based analytic footprint is available and the
"derivative-free fallback only" conclusion is too pessimistic. `iResolution` is a `vec3` and the entry
point is `mainImage`, as assumed. Note the header declares `iChannelResolution` as a **plain global
vec3 array**, not a uniform — do not redeclare it.

**B2. Mipmaps are an engine-level render-target flag, not a missing feature.** ✓
`src/FrameBuffer.cpp` has a `FrameBuffer_mipmap` flag (lines ~101, 207–215, 424–426): when set, the
min filter is `GL_LINEAR_MIPMAP_LINEAR` and `glGenerateMipmap` is called; when not set, the min filter
is `GL_LINEAR` and no levels exist. Wrap is `CLAMP_TO_EDGE` in both cases (lines 220–222). So
`textureGrad` becomes usable iff a Clone's input buffer is created with that flag — **still to
check** (trace `CloneSource` → `FrameBuffer` construction and the image source's flags). If it is
not, the upstream ask to Bruno Herbelin is a one-line change that benefits every custom filter, and
is a smaller ask than any multi-pass work.

Also ✓: `ImageFilteringShader::update` binds user-declared extra `sampler2D` uniforms to texture units
starting at **2** (`src/Filter/ImageFilter.cpp` ~289–303), on top of `iChannel0→0`, `iChannel1→1`
(`src/Shader.cpp` ~146–147). The program therefore accepts more texture inputs than the UI offers;
binding a second *source* into unit 1 is the only real engine gap the baked-map optimisation faces.

And ✓: **clone chaining is Vimix's multi-pass** — a clone of a clone applies another filter, no limit,
each with its own FrameBuffer; built-in Delay (120 frames), Resample (Double/Catmull-rom, Half,
Quarter), Blur, Sharpen (incl. Unsharp mask), Edge and Alpha filters can run upstream in that chain.
So `render.unsharp` should be deleted from the shader and delegated to Vimix's Unsharp filter, and
source prefiltering to Resample/Blur — which removes two of the three things that appeared to want
multiple passes. The remaining one (caching the map as a texture) is not needed at 1080p: measured
recompute is 7.13 ms.

**B3. Ryan's earlier Vimix kaleidoscope is the host contract plus the defect list.** ✓
`/home/experimance/Documents/work/tpl/applied_ai_2026/tools/kaleido/old_kaleidoscope.glsl` (36 lines,
2025-04-24, read-only) is the naive fold he is replacing. It confirms the host shape (`mainImage`, `iChannel0`,
top-level `uniform float` declarations that become OSC-addressable) and enumerates exactly what must
not be reintroduced: an **integer** wedge count (`int(floor(mix(1.,20.,factor)+0.5))` — the count pops
and cannot be fractional without a crossfade), a **hard** triangle-wave fold with no `fold.soft`
crease, **no domain warp**, **every wedge an identical reflection**, a **single `texture()` sample with
`clamp`** (aliases where the fold compresses hardest near the hub, and smears at the edges — the
comment on line 34, "optional: clamp sampleUv if you see tiny edge artifacts", is his own note of it),
**no core disc**, and only two uniforms. It handles aspect by scaling x by the aspect ratio before the
fold and dividing it back after, which is also where the sampling pinch comes from.

**Effect on the recommendation above:** none of the three changes the verdict, but B1 removes the
weakest link in §6 (derivative AA is available), B2 makes the mip path a one-line upstream question
rather than a design risk, and B3 replaces "port the mapping" with "port the mapping and pass these
eight checks", which is the acceptance test in §3 stated by the person the old version annoyed.

