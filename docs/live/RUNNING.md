# Live kaleido — how to run it

Three ways to play the fold live, from quickest to the full rig. All of them run the same shader
(`gpu/kaleido.glsl` behind a generated declaration block). What every control does, with pictures:
[CONTROLS.md](CONTROLS.md). The shader is measured against the CPU renderer in
`tests/test_gpu_*.py` and recorded in [`gpu/ACCEPTANCE.md`](../../gpu/ACCEPTANCE.md).

```
MIDI surface ──▶ Chataigne (chataigne/kaleido.noisette) ──OSC /vimix/kaleido/uniform sf──▶ Vimix :7000
                                                                                     └──▶ kaleido-live :9000
```

Setup once: `uv sync --extra gpu --extra models` (always name both extras: a bare `uv sync` removes
the AI-model packages).

## 1. kaleido-live: the shader in a window

```bash
uv run kaleido-live path/to/video.mp4            # or an image, or --camera 0
uv run kaleido-live clip.mp4 --fullscreen -p frost --look art
```

Keys: **Esc/Q** quit, **F** fullscreen, **Space** pause, **M** fold ↔ original, **0–3** mix shape,
**[ ]** fold count −/+1, **R** reset, **S** save a PNG (into the current folder), **H** print the current
values, **C** the hub follows the mouse (toggle).

Mouse: **drag** with the left button to move the kaleidoscope's centre (the hub), **right-click** to put
it back in the middle, **scroll** to zoom. The hub is the `fold_cx` / `fold_cy` controls (frame heights
from the centre, y down), so anything can drive it: CC 44/45, an XY pad in TouchOSC or Open Stage
Control sending `/kaleido/fold_cx` and `/kaleido/fold_cy`, or Chataigne. In Vimix the mouse does not
reach the shader; drive the hub over OSC (`/vimix/kaleido/uniform sf fold_cx 0.3`).

It listens for OSC on UDP 9000: `/kaleido/<name> f` (e.g. `/kaleido/fold_n 7.2`), Vimix's own form
`/vimix/<anything>/uniform sf <name> <value>`, `/kaleido/reset`, `/kaleido/snap [path]`,
`/kaleido/fullscreen` (toggle). It smooths every
control itself (time constants in `gpu/spec.py`); when Chataigne drives it, add `--smooth 0`, since
Chataigne already smooths. Edit `gpu/kaleido.glsl` while it runs and it reloads.

Try it without hardware: `uv run python -m gpu.osc_drive --port 9000` sweeps every control.

## 2. Vimix

Vimix is built from source at `~/src/vimix-build/src/vimix` (0.9.3-36), branch `kaleido-live` in
`~/src/vimix` (the patch is also in `patches/vimix/`).

```bash
uv run python -m gpu.vimix_session path/to/video.mp4 --patched     # writes out/live/kaleido.mix + .glsl
~/src/vimix-build/src/vimix out/live/kaleido.mix
```

The session holds two sources: `original` (the media) and `kaleido`, a Clone of it whose Custom shader
filter loads `out/live/kaleido.glsl` from disk. Regenerate the session to change preset/look
(`-p frost --look slide --set fold.n=7`), then reopen it. Without `--patched` you get the shader for a
stock Vimix (any 0.9 install); the patched one needs this build (it looks dark on a stock Vimix).

Address the clone by **name** over OSC (UDP 7000):

```
/vimix/kaleido/uniform sf fold_n 7.0          # any control in gpu/spec.py, by its GLSL name
/vimix/kaleido/uniform sff fold_n 7.0 2000    # optional third arg: glide there over 2000 ms
/vimix/kaleido/alpha f 0.5                     # the host mix: crossfade fold against the original
/vimix/output/capture s /tmp/frame.png         # (patched) save the output
/vimix/output/stats                            # (patched) log the frame rate (run vimix --verbose)
```

The shader also has its own mix, shaped by the fold's geometry: `fold_mix` (1 = all fold, 0 = the
input) and `mix_shape`: 0 flat crossfade / 1 screen (both at full strength at fold_mix 0.5, like overlapping
projectors) / 2 the fold blooms out of the hub / 3 a wobbling wipe from the zone edge / 4 luma key (the input
on top, its parts darker than `mix_key` show the fold) / 5 lighten (each colour channel takes the brighter
image, like Vimix's "Lighten only"; both at full strength at fold_mix 0.5) / 6 the calm zone keeps the input
longest.

The generic shaders (default preset, no session) are in `gpu/generated/`:
`kaleido_vimix.glsl` (stock Vimix) and `kaleido_vimix_patched.glsl`. In Vimix: select a source →
Clone → filter **Custom** → paste the file → Build. The uniforms show as sliders.

### What the Vimix patch does (`patches/vimix/0001-…patch`, 91 lines)

- A custom shader that contains `#define VIMIX_INPUT_MIPMAP` and/or `#define VIMIX_INPUT_SRGB` gets a
  mipmapped and/or sRGB copy of its input (a blit and `glGenerateMipmap` per frame, the same pattern
  as Vimix's Blur filter). Filtering then happens in linear light and `textureLod` works. Filters that
  ask for neither are untouched. Measured effect on this shader: mean error vs the supersampled
  reference 2.1 → 0.8 /255, p99 19 → 7.
- OSC `/vimix/output/capture [s path]` and `/vimix/output/stats`, for automated checks.

It is small and opt-in, so it could go upstream (the design suggested a mipmapped-clone PR to Bruno
Herbelin). Nothing is pushed.

## 3. Chataigne: the control surface

```bash
chataigne    # ~/Applications/Chataigne-1.10.5b14, then File → Open → chataigne/kaleido.noisette
```

The project is generated from `gpu/spec.py` by `uv run python tools/chataigne_setup.py` (over MCP; it
replaces the open project and saves `chataigne/kaleido.noisette`). It contains:

- **kaleido OSC** — outputs to Vimix (127.0.0.1:7000) and kaleido-live (127.0.0.1:9000). Disable
  either output in the module if only one host is running.
- **Custom Variables → kaleido** — one ranged float per control. This is the on-screen surface: drag
  them in the inspector (or put them on a dashboard).
- **States → Live** — one mapping per control: variable → Smooth (time constant from the spec,
  e.g. 1.5 s on `fold_n`, so it glides instead of strobing) → `/vimix/kaleido/uniform s <name> f <value>`.
- **controller** (MIDI) — the saved project selects an APC40 mkII by name; for another controller, pick it in the module's Devices. Its script `midi_map.js` maps the
  controller with no MIDI learn, using log curves for sizes and integer steps for `mix_shape`. Pick the
  layout in the script's parameters: **AKAI APC40 mkII** (the default, below) or **Generic**, which
  maps CC 21, 22, … on any channel to the controls in spec order (second table). To change a layout,
  edit `layouts()` in `tools/chataigne_setup.py` and re-run it.
- **Pickup**, on by default in the script's parameters. When a preset or the on-screen surface moves a
  variable, its fader does nothing until you bring it to the current value, so the picture never jumps
  on the first touch. Knobs with LED rings (the APC40's) are sent the value instead, so they already
  hold it.
- `osc_warp.js` integrates `warp_speed` into `warp_phase` at 50 Hz, so changing the speed bends the
  motion instead of jumping it (the shader alone cannot integrate).

**AKAI APC40 mkII**, in its power-on generic mode. All 26 controls are on its faders, knobs and buttons;
the other buttons, the crossfader, the cue knob and device-knob banks 2–8 (press a track select button to change bank) stay free
for Vimix or anything else.

| | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 |
|---|---|---|---|---|---|---|---|---|
| **knobs above the grid** | fold_rot | fold_cy | fold_cx | warp_oct | wedge_freq | safe_wobble | safe_power | mix_key |
| **device knobs** (bank 1) | wedge_rot | wedge_hue | wedge_shift | src_scale | src_ox | src_oy | src_rot | warp_freq |
| **track faders** | fold_n | fold_soft | warp_amp | warp_speed | wedge_scale | core_radius | safe_feather | view_logzoom |

**Master fader**: fold_mix (down is the original, up is the fold). The hub is knobs 2 (up and down) and
3 (left and right). **Scene launch buttons 1–5** (the column right of the grid) and **stop all clips** below them pick mix_shape 0–5; the
lit one shows the current style (6, the zone reveal, is keyboard-only). **Knob 8** sets mix_key,
the luma key's level (mix_shape 4). The crossfader is left free: it was going to be the hub's left and right,
but on our unit it sends nothing.

**Generic**, CC numbers on any channel:

| CC | control | range | | CC | control | range |
|---|---|---|---|---|---|---|
| 21 | fold_n | 2–12 | | 34 | safe_feather | 0.05–0.8 |
| 22 | fold_rot | ±180 | | 35 | safe_power | 2–8 (log) |
| 23 | fold_soft | 0–0.9 | | 36 | core_radius | 0–0.3 |
| 24 | warp_amp | 0–3 | | 37 | fold_mix | 0–1 |
| 25 | warp_freq | 0.3–4 (log) | | 38 | mix_shape | 0–6 (step) |
| 26 | warp_speed | 0–1 | | 39 | mix_key | 0–0.5 |
| 27 | warp_oct | 1–4 | | 40 | view_logzoom | −1.5–2 |
| 28 | wedge_rot | 0–12 | | 41 | src_scale | 0.25–3 (log) |
| 29 | wedge_scale | 0–0.2 | | 42 | src_ox | ±1 |
| 30 | wedge_hue | 0–30 | | 43 | src_oy | ±1 |
| 31 | wedge_shift | 0–0.3 | | 44 | src_rot | ±180 |
| 32 | wedge_freq | 0.1–3 (log) | | 45 | fold_cx | ±1 |
| 33 | safe_wobble | 0–0.4 | | 46 | fold_cy | ±0.6 |

Verified end to end on this machine: a CC sent through ALSA's Midi Through → Chataigne → OSC → both
hosts. For a show: open the saved project, turn the MCP listener off (MCP Connections panel).

**Settings drop-in.** `uv run python tools/chataigne_settings.py` (with Chataigne closed) writes a
known-good `~/.Chataigne/Chataigne.settings`, backing up the old one to `.bak`: MCP listener on at
127.0.0.1:42002, reopen `chataigne/kaleido.noisette` on start, no update/help downloads (venue-safe
offline), uncompressed `.noisette` so git diffs are readable. `--no-mcp` for a show. A copy without the
machine-specific project path is `chataigne/Chataigne.settings`: copy it to `~/.Chataigne/` by hand on
another machine. MCP clients and tokens live separately in `~/.config/Chataigne/MCP/clients.json`, which
neither touches. Chataigne rewrites the settings file from memory when it quits cleanly, so install it
while Chataigne is closed.

**Known issue:** Chataigne's GUI is very laggy on this machine (seconds per click) while its engine is
fine — MIDI→OSC runs at full rate. It is not CPU (Chataigne idles near 0%) and `-forceGL` did not help.
Things to try, one restart each: `NO_AT_BRIDGE=1 chataigne` (accessibility bus), then
`GDK_SCALE=1 chataigne`, then a build from `~/src/Chataigne` against the system libraries. It also
crashed once while its project was being rebuilt over MCP; after a crash, reinstall the settings with
the drop-in above.

## Files

| | |
|---|---|
| `gpu/kaleido.glsl` | the shader body (the port of `kaleido/noise.py`, `mapping.py`, per-pixel render + grade) |
| `gpu/spec.py` | which parameters are live controls, their ranges, curves and smoothing |
| `gpu/gen_shader.py` | declarations from `params.py` + spec → `gpu/generated/*.glsl` |
| `gpu/harness.py` | headless host with Vimix's verbatim preamble (`gpu/vimix_preamble.glsl`) |
| `gpu/live.py` | kaleido-live |
| `gpu/vimix_session.py` | writes a `.mix` session |
| `gpu/osc_drive.py` | controller stand-in (sweeps, or `--set fold_n=7`) |
| `gpu/bench.py` | frame times |
| `tools/chataigne_setup.py` | builds the Chataigne project over MCP |
| `skills/chataigne/` | a reusable agent skill for Chataigne over MCP: the client, a headless launcher, the gotchas |
| `tools/chataigne_settings.py`, `chataigne/Chataigne.settings` | the Chataigne settings drop-in |
| `patches/vimix/` | the Vimix patch |
