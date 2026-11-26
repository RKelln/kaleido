---
title: "Live Kaleido — a Vimix-hosted fold, driven by a MIDI surface through Chataigne"
type: design
description: "Merged design for making kaleido real-time and knobbable: the fold as a single-pass GLSL custom filter on a Vimix Clone, uniforms generated from params.NAMES and addressed over OSC, Chataigne as the setup-time MIDI→OSC authoring hub. Canonical design; supersedes the two evidence reports it merges."
repo: tools/kaleido/docs/live (this file lives with the code it describes)
projects: [yala, peripherous]
tags: [design, kaleido, vimix, glsl, chataigne, osc, midi, live-performance, vj]
created: 2026-11-25
updated: 2026-11-25
timestamp: 2026-11-25T22:15:00Z
---

# Live Kaleido

The instrument: kaleido's fold, running at frame rate, on video, with its parameters on a hardware
surface. This is the merged design, and it lives in the repository with the code it describes. The
research-wiki entry point is `~/Documents/assistant/research/projects/yala/`.

The two reports it folds are kept beside it as the evidence base and are cited by section when a claim
needs its measurements:

- **E** = [`live-kaleido-rt-design.md`](live-kaleido-rt-design.md) — the GLSL port, measured on this box
  (moderngl probes, parity harness, frame times, temporal tables). 1338 lines, Appendix A is the raw
  probe output.
- **C** = [`chataigne-control-layer.md`](chataigne-control-layer.md) — the control layer, read out of
  Chataigne's and Vimix's source and wikis. 540 lines.
- **B** = Appendices in E marked B1–B3: two of E's unknowns closed afterwards by reading Vimix's
  source directly (`#version 330 core`; the `FrameBuffer_mipmap` flag; the old shader as the anti-spec).

How to read the marks: ✓ read at source (file:line or a wiki page), ~ reasoned, **bold numbers** are
measured on this machine (Ryzen 7 8745HS / Radeon 780M, Mesa 25.2.8), not estimated.

---

## The decision

**kaleido becomes a single-pass GLSL custom filter on a Vimix Clone, its uniforms generated from
`params.NAMES` and addressed by OSC source name. Chataigne is the control hub, used at setup only.
A ~150-line headless moderngl host runs the same `.glsl` for stills, prints and the parity test. No
multi-pass engine, no Vimix fork.**

Four consequences worth stating plainly, because each one is a thing not to build:

1. **No renderer.** Vimix already decodes video, plays it, clones it, mixes it, blends it, records it
   and streams it. The fold is a filter over a source — which is exactly Vimix's model. The decode
   path, the player, the layers and the transport are somebody else's solved problem, and that is the
   single largest reason this route wins (E §8.1).
2. **No mapping layer.** Chataigne does MIDI in → filter chain (ranges, curves, time-based smoothing)
   → OSC out, and its edits are authorable over a native MCP server into a JSON project file. (C §1.)
3. **No playhead of our own.** `warp.speed = 0` (the default) makes the map completely static: the
   video flows through a fixed fold. That is the VJ-useful default and it costs one uniform.
4. **No claim on the show-critical path from anything new.** The Mapping/OSC machinery in Chataigne is
   years old; its MCP server is five betas old (b5 → b14). Rehearse with the MCP listener off and the
   client credential revoked (C §10).

The one thing this costs, stated honestly: **a single pass cannot cache the map, and cannot match the
CPU's footprint-adaptive filtering exactly.** Recompute is **7.13 ms** at 1080p, so caching is
unnecessary; the filtering gap is real (whole-image p99 **28/255** on hard edges) and is the honest
weak spot in the design (§5 below).

---

## 1. The eight properties — the acceptance criteria

kaleido exists because a naive fold is wrong in specific ways. Ryan's earlier Vimix kaleidoscope
(`old_kaleidoscope.glsl`, 36 lines) is the anti-spec: integer wedge count, hard triangle fold, no
warp, every wedge identical, one `texture()` sample with `clamp`, no core disc, two uniforms. The port
must not reintroduce any of those (B3). Each property below is checkable; the check column is what
goes into the test suite, not a promise to eyeball it.

| # | Property | Where the CPU does it | In one pass | Checked by |
|---|---|---|---|---|
| 1 | **Fractional `fold.n`, no ghosting** | `wedge_x()` squeezes the extra wedge into a thin sector so there is ONE map — never a crossfade of two folds (`mapping.py:37-57`) | direct transliteration; `smoothstep` inside `wedge_x` is the whole trick | parity + a sweep of `fold.n` 2→12 at 0.05 steps: no frame-to-frame image jump; `fwidth` of the output stays bounded |
| 2 | **Soft creases** | `fold_angle()` — asin-shaped triangle wave, `soft` rounds both creases (`:61-72`) | same maths, but **rewrite `asin` as `atan`** — this GPU's `asin` error is 3.9e-4 vs `atan2`'s 2.9e-6, and it is the entire source of the map error (E A5: 65× better) | parity (that rewrite *is* most of the parity result) |
| 3 | **Curl-noise warp, amp and freq independent** | `curl_fbm()` — divergence-free from two fBm gradient pairs; displacement is `amp/freq` so freq changes the *size* of bends, not how wavy it looks (`:76-81, 142`) | 4 fBm evaluations per pixel at the map stage | parity; `warp.amp` sweep continuity |
| 4 | **Per-wedge drift, no two wedges alike** | 5 fBm samples of noise on a *circle in theta* (periodic, no seam) feeding rot / scale / hue / shift x / shift y (`:172-187`) | 5 fBm at 2 octaves; this is 10 of the ~26 simplex evaluations per pixel | parity; `wedge.hue = 0` must give bit-identical wedges (a control that proves the drift is the drift) |
| 5 | **Calm zone + separate tone zone** | noisy superellipse `box_d()`, `calm_mask()`, optional second box for tone (`:84-102, 126-131`) | 1–2 superellipse + 1 fBm for wobble | parity on `m` and `m_tone` (measured max error 7e-7) |
| 6 | **Core disc** | irregular disc at the hub blending toward the unfolded view (`:189-211`) | direct; `smoothstep` on `core_r` with the same noise | parity at `core.radius` 0 and 0.3 |
| 7 | **Anti-aliasing by pixel footprint** | Gaussian pyramid + Jacobian → major/minor axis → Catmull-Rom bicubic at two LODs (`render_cpu.py:116-129, 157-169`) | **approximation** — see §5 | whole-image parity, p99 ≤ 28/255 accepted (E §6.4) |
| 8 | **Everything continuous in every parameter** | `tests/test_continuity.py` sweeps all of them | same sweeps run against the shader | `test_continuity_gpu`: max frame-to-frame delta per parameter step below a fixed threshold |

Two things do **not** fit one pass and should not be forced: `render.unsharp` (give it to Vimix's own
Unsharp filter on the Clone) and the `slide` look's global auto-gain plus ambient tint (setup-only, or
a second clone layer) (E §3.8, §4.5).

---

## 2. What one pass computes

The CPU splits the work across three arrays because numpy wants to; a fragment shader does all of it
per pixel. The map is a pure function of `(parameters, time)` and **does not depend on the source** (E
§7.1, verified) — which is why the same code can serve a still and a video.

```
p  = (fragCoord + 0.5 - 0.5*R.xy) / R.y            // frame heights, y down (mapping.py:121-122)
m  = calm_mask(box_d(p))                            // :124-125
z  = iTime * warp.speed + 3.7                       // :138  — time is a noise coordinate
w  = curl_fbm(p*warp.freq) * (warp.amp*0.01/warp.freq) * (1 - calm.warp*m)   // :142,163-165
r,theta = polar(p + w)                              // or the frame-mode unwrap, :144-156
drift  = 5 fBm on a circle in theta                 // :173-187
x      = wedge_x(theta - fold.seam, fold.n) + fold.rot*fold.n/pi             // :197
a      = fold_angle(x, fold.n, fold.soft)           // :198
uv     = to_source(r*scale*cos(a+rot) + shift, r*scale*sin(a+rot) + shift)   // :204-206
uv     = mix(uv, to_source(unfolded), core_mask)    // :208-211
c      = sample(iChannel0, uv/R_src)                // host texture
c      = hue_rotate(c, hue)                         // render_cpu.py:132-141
c      = grade(c, m, m_tone)                        // grade.py:74-140 per-pixel parts only
c      = mix(sample_unfolded, c, mix_amount)        // §6 below — one extra fetch
```

Three host facts, verified in Vimix's source, that make this shippable without guessing (B1):

- The preamble is **`#version 330 core`** and declares `iChannel0`, `iChannel1`,
  `iChannelResolution[2]`, `iTransform`, `iResolution` (a **vec3**), `iTime`, `iTimeDelta`, `iFrame`,
  `iDate`, `iMouse`; the entry point is `mainImage(FragColor, fragCoord)`. So `dFdx`/`dFdy`,
  `textureLod`, `textureGrad` are legal.
- `iChannelResolution` is a **plain global array**, not a uniform — do not redeclare it.
- `iResolution` is the **viewport**, so the output size comes from `iResolution.xy` and the source size
  from `iChannelResolution[0].xy`. That one line is what makes the same shader text work in both hosts.

Uniform declarations are **generated** from `params.NAMES` so `params.py` stays the single source of
truth: one script emits the `uniform float` block for the 14–18 exposed parameters plus a name table
that the Chataigne side and the harness both read. Derived values (`fold.cx/cy/seam`, `safe.*` boxes,
`calm.zoom`) are computed in the shader exactly as `resolve()` computes them (`params.py:188-245`).

---

## 3. The control layer

```
MIDI surface ──CC──▶ [Chataigne MIDI Module] ──values──▶ [Mapping: Inputs → Filters → Outputs]
                                                              │
                                            OSC Module "Custom Message"
                                                              ▼
                        UDP → Vimix :7000   /vimix/kaleido/uniform sf <name> <value>
                                            /vimix/kaleido/alpha    f <value>
```

Verified pieces: MIDI CCs become values named `CC<n>`; a Mapping is Inputs/Filters/OutValues/Outputs;
the only OSC command is "Custom Message" (you supply address + typed arguments); a Mapping Output is a
command handler. Vimix's OSC form is `/vimix/<target>/<attribute>` with float args, targets by name,
`#index`, alias or `current`, and `/uniform sf <name> <value>` reaches a GLSL uniform on a Clone (C §2–3).

**The coupling rule** (C §6): *different destination ranges ⇒ separate Mappings on the same input;
identical values ⇒ one Mapping with several Outputs.* A mapping's filters produce one result shared by
all its outputs, so one knob → several differently-scaled destinations cannot live in one mapping
(Multiplex is for N parallel copies, not this). One knob → fold count + seam + rotation speed + alpha
is therefore four Mappings reading the same `CC21`, which costs nothing at runtime.

**Message economy.** There is no throttle and no bundling in Chataigne's OSC send path: one thread,
unbounded queue, one message per command (C §4–5). The only clock is a Mapping's `Update rate` (1–500
Hz, default 50), which runs *only* when a continuous filter is present or Force Continuous Process is
ticked. So the interpolation clock is Chataigne's, not Vimix's — fine, because Vimix holds each
uniform's last value and renders at its own rate.

**Smoothing lives in Chataigne**, because a fragment shader cannot hold state and Vimix's `uniform`
attribute takes no animation duration (unlike `alpha`/`speed`/`position`). Use **One Euro** (dt-based)
or **Damping** (velocity) on every uniform a human turns; `Crop` as a centre dead-zone; keep
`Update rate` at 50 Hz. 14-bit CC pairs are possible natively (`Merge` Sum + `Math` ×128) if the
surface sends them — verify both CC numbers arrive in the MIDI monitor first (C §8).

**Setup-only, enforced by the artifact.** The LLM authors the mapping over MCP with an **Edit** grant
(plus **Advanced** for project open/import and executable commands, **Full** only if
`chataigne_configure` is needed), then `chataigne_save`. The show runs from the saved project with the
MCP listener off and the credential revoked. Address Vimix sources by **name, not index** — indices
shift when sources are added, and an alias dies with the session while a rename persists (C §3.1).

---

## 4. Numbers that matter

All measured (E Appendix A). These are the ones that change a decision:

- **Map cost @1080p**: 5.46 / 6.38 / 7.13 / 8.04 ms for `warp.oct` 1 / 2 / 3 / 4. Full quality fits 60 fps
  with ~9 ms of headroom on this iGPU. **@4K**: 18.3 / 25.5 / 31.2 ms — 4K60 is out of reach, 4K30 is not.
- **Map cached, resample only**: **0.16 ms** @1080p, 0.50 ms @4K (44–51× cheaper). Available only to a
  two-texture host, so it stays the escape hatch (§7).
- **Noise port is exact**: fBm max |GPU−CPU| = **2.5e-6** over 4096 points, 0/4096 above 1e-3. The
  integer-hash design claim in `noise.py` holds.
- **Map parity**: u/v median **1.6e-2 px**, max 0.37 px; `hue` 4e-8; `m`/`m_tone` 7e-7.
- **Whole-image parity** on a decoded video frame: mean **1.96/255**, p99 **28/255** (hard edges). The
  tail is filtering, not geometry — a wrong wrap mode shows up as 94.9/255, so the test discriminates.
- **Video decode** (headless host only): ffmpeg→yuv420p 1.43 ms/frame + 0.24 ms upload = **1.67 ms**;
  `rgb24` is slower end-to-end because of the 3-byte-alignment upload penalty.
- **Strobe**: `fold.n` at 0.0167/frame moves the source coordinate **7.4 px** median — the one parameter
  that strobes when dragged. `warp.speed` at 60 fps moves 1.2 px, at 24 fps 2.9 px.
- **7-bit resolution**: displacement per MIDI step — `fold.rot` **67 px**, `src.rot` 37 px, `fold.n`
  21 px, `src.ox` 10 px, versus `warp.amp` **0.76 px**, `wedge.rot` 0.18 px. **The imperfection controls
  are 7-bit-safe; the framing controls are not.** A cheap controller can perform the identity of the
  tool; pan/zoom/rotate want 14-bit or a smoothing filter.
- Two bugs the parity harness caught before anyone looked at an image: a half-pixel offset (2.2 source
  px) and a v-flip in the source fetch. Both would have passed a visual check.

---

## 5. Anti-aliasing — the honest weak spot

The CPU builds a Gaussian pyramid, takes the map's Jacobian per pixel, reduces it to a major/minor axis
pair, picks a LOD from `sharp`, and samples Catmull-Rom at two levels. A one-sample shader shimmers
where the fold compresses: near the hub and along soft creases, one output pixel covers many source
pixels. This is almost certainly what killed the earlier attempt.

Because the preamble is GLSL 330 core (B1), the derivative route is available, in this order of
preference:

1. **Derivatives on the map value.** `dFdx(uv)`, `dFdy(uv)` → Jacobian → LOD → `textureGrad`/`textureLod`.
   Three instructions. Requires the input texture to have a mip chain (§7).
2. **Analytic 3-tap footprint.** The map is a pure function of `fragCoord`, so evaluate its cheap part at
   `p`, `p+(1/W,0)`, `p+(0,1/H)` and difference — exact, no derivative needed, ~3× the cheap map. This
   is the fallback that keeps the plan alive even if mips are unavailable.
3. **Push it to the host.** A Half-resolution `Resample` + `Gaussian` on the Clone before the shader,
   accepting one constant softness instead of a per-pixel footprint. Cheapest, and arguably matched to a
   projector at 1080p.

What is lost either way: `render.sharp` becomes an approximation. That is the accepted cost of the
single-pass route, and it is the one property for which the two-texture host is the fallback.

---

## 6. The mix, and why it is a shader parameter

Ryan's earlier piece mixed original against folded, and wants that back. Keep **both** mixes, they are
different instruments:

- **Host mix** — two Vimix sources (the original, and a Clone of it carrying the fold) and Vimix alpha
  between them. Free, per-side filter chains, and it is the only way to give each side *different
  effects*. Caveat that matters: use a **Clone of the same source**, not a second media source, or the
  two playheads drift and the mix loses registration — the whole quality of the fold is that it is the
  same frame becoming itself.
- **Shader `mix`** — one extra fetch (the unfolded coordinate is already computed for the core disc).
  It buys a mix **shaped by the fold's own geometry**: fold inside the calm zone and pure photo outside
  (`mix = smoothstep(0.3,0.7,m)`), a wobbling superellipse wipe, or a radial bloom from the hub. Expose
  `mix` plus an integer `mix_shape` (flat / by-calm-mask / by-radius / by-wipe) — the shape is stepped,
  so 7-bit is plenty.

Recommendation: **`mix` in the shader is the better performance parameter** (it multiplies the
expressive space by geometry the tool already has); the host mix stays for the case where the two sides
need different effects. Note the core disc is the same idea at a smaller radius — present them to the
performer as one idea.

---

## 7. Engine asks, ranked (do not fork)

Two of the three things that appeared to need multi-pass have better answers: `render.unsharp` →
Vimix's Unsharp filter; source prefiltering → Resample/Blur upstream in the clone chain. Clone chaining
*is* Vimix's multi-pass (clone of a clone, no limit, own framebuffer each — B2). What remains:

1. **Nothing, for the first version.** 7.13 ms at 1080p with full quality.
2. **Mipmapped clone input** — one line: create a Clone's input/rendered buffer with
   `FrameBuffer_mipmap` (the flag exists, `src/FrameBuffer.cpp`). Unlocks derivative-based AA for every
   custom filter, not just ours. Upstream PR to Bruno Herbelin (GPL-3.0, active, ~23 open issues, and
   #205 "sending shader code over OSC" is already open). **Do not fork** — a fork is a patch tax.
3. **Bind a second source into `iChannel1`** — the program already declares it and binds extra
   `sampler2D` uniforms from unit 2; there is just no UI to feed it. Wanted only if we ever want the
   baked map (0.16 ms) or a source+map composite. Not now.

---

## 8. Video and time

- **Vimix owns decode, pacing and the player.** The shader sees `iChannel0` on a Clone and never a
  decoder.
- **Free-running display clock, not the video timebase.** The map's time coordinate is
  `iTime * warp.speed`; the video's own time never enters the map. `warp.speed = 0` is a static fold
  with the video flowing through it.
- **Accumulate time in double on the host, send fp32**, and **clamp Δtime ≤ 1/30 s** so a disk stall
  cannot jolt the noise (a 250 ms stall would be ~7 px, a visible jump).
- **Frame-rate compensation for `warp.speed`**: cap it at ~1.0 at 60 fps, ~0.5 at 30. It is a speed in
  noise-space per frame, so it must scale, or the piece gets faster on a slower machine.
- **Never block the render thread on decode**; newest frame wins, hold the last frame on underrun, count
  drops. A held frame is invisible on a fold; a black flash is not.
- **The AI stages stay out of the live path.** `--upscale` is per-source and cached → pre-process a video
  once, or not at all. `--post` deblur measured 405 s/frame on CPU and ~80 s at 1080p on Vulkan — it is a
  finishing step, not a frame step. If a live sharpen is wanted, Vimix's Unsharp filter is the answer.

---

## 9. Hardware parameter set

The identity is the **imperfection cluster**, not zoom. From `DEFAULTS`/`NAMES`, in four groups, 18
parameters; if the surface is smaller, drop in this order: `safe.power` → `wedge.freq` → `core.radius`
→ `warp.oct` → `safe.feather`.

- **A — the fold (identity):** `fold.n` (stepped or ramp ≥4 s — the one parameter that strobes when
  dragged), `fold.rot`, `fold.soft`.
- **B — the warp (seams wander):** `warp.amp`, `warp.freq` (log knob: it is a size), `warp.speed`
  (frame-rate clamped), `warp.oct` (a knob, not a fader).
- **C — per-wedge drift (no two wedges alike):** `wedge.rot`, `wedge.scale`, `wedge.hue`,
  `wedge.shift`, `wedge.freq` (log).
- **D — calm zone (composition):** `safe.wobble`, `safe.feather`, `safe.power` (log/stepped: 2 = ellipse,
  high = rectangle), `core.radius`.
- **Never expose** `fold.cx/cy/seam`, `safe.cx/cy/hw/hh` and the tone box, `calm.zoom`, `safe.on/ton` —
  they come out of `resolve()` and touching them breaks the relationship between zone and hub. Modes
  (`fold.mode`, `grade.calm_mode`) go on **buttons**. `grade.*` and `calm_*` belong to setup.
  `time` is the host clock, never a controller.

The 7-bit finding above is the useful part: **assign framing to 14-bit or smoothed controls, and the
imperfection cluster to whatever cheap knobs you have.**

---

## 10. Gates before spend

Each gate has a fixed pass criterion, a result, and three outcomes.

- **G1 — does one pass hold the look and the budget?** (headless host, no Vimix needed)
  Action: port the fold minus grade/core/mix; render 1080p. Pass: ≤ **16.7 ms**/frame at `warp.oct` 3 and
  whole-image p99 ≤ **28/255** vs the CPU reference. Fail → fewer octaves / 720p; insufficient data →
  report the numbers, do not proceed to Vimix.
- **G2 — does Vimix run it at speed?** (needs Ryan's Vimix 0.9.x install)
  Action: shader on a Clone, 18 uniforms pushed by OSC at 50 Hz for 60 s. Pass: steady ≥ 55 fps at
  1080p and no uniform lag visible in the OSC monitor. Fail → Vimix's compositing overhead eats the
  headroom; drop octaves or resolution before touching the architecture.
- **G3 — does the AA strategy survive?** Action: derivative route if mips exist, else the 3-tap
  footprint. Pass: p99 ≤ 28/255 with no visible shimmer on a slow pan. Fail → accept host-side
  prefiltering (strategy 3) and record the deviation; the upstream mipmap PR becomes justified.

The upstream Vimix PR is gated behind G3 failing — it is a favour to the project, not a prerequisite.

---

## 11. What is still unverified

Kept explicit so nobody inherits an assumption as a fact:

- Whether a Clone's texture is mipmapped, and its internal format (8-bit sRGB vs float — the calm
  shoulder is where banding would show).
- Vimix's OSC uniform path cost at 50–120 Hz, and whether many uniforms at once is comfortable.
- Whether `iChannelResolution[]` is populated (assumed from the ShaderToy input list).
- Whether ~46 uniforms is acceptable in one filter (the risk response: send the 18 performance uniforms
  and bake the rest into the shader text, which `filter s custom <path>` / `code s` can swap on a scene
  change).
- Chataigne: whether the value-link of a two-argument `sf` command lands on the float argument by
  default, and whether it can be re-pointed over MCP (mitigation: one GUI check, or export a working
  command and copy its `argManager` JSON with `chataigne_configure`).
- Whether the Flatpak Vimix can receive UDP on `127.0.0.1:7000`, and where its `osc.xml` lives.

The dev plan is [`live-kaleido-dev-plan.md`](live-kaleido-dev-plan.md) — it starts with the headless
harness and the parity test, because those are the gates, and every later feature is checked by them for
free.
