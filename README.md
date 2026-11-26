# kaleido

Turns a photo into a natural, imperfect kaleidoscope: repeated patterns whose seams wander and whose
wedges differ slightly, like frost or a flower. Made for slide backgrounds with a quiet area for text,
and works as VJ-style visuals too. Stills run on the CPU (numpy, numba, OpenCV). Optional AI
upscale and deblur. A real-time GPU version runs live (below).

Developed and tested on Linux only. Not tested on the NYCL MacBooks.

**Live / GPU version:** the real-time version runs: the fold as one GLSL shader (parity-tested against
this CPU renderer), in its own window (`uv run kaleido-live VIDEO`), as a Vimix custom filter, and driven
from a MIDI surface through Chataigne. How to run it: [`docs/live/RUNNING.md`](docs/live/RUNNING.md). Every control,
illustrated: [`docs/live/CONTROLS.md`](docs/live/CONTROLS.md). Measurements: [`gpu/ACCEPTANCE.md`](gpu/ACCEPTANCE.md).
The design and its evidence: [`docs/live/live-kaleido.md`](docs/live/live-kaleido.md).

## Quick start

    uv run kaleido explore IMAGE                        # 12 numbered options on one contact sheet
    uv run kaleido still IMAGE --recipe out/explore/NAME/07.params.yaml --look slide -o bg.png

First run compiles the numba kernels (a few seconds); later runs are cached. `uv run python -m pytest tests/`
runs the tests (smoothness sweeps, workflow pieces, CPU/GPU parity). Install with
`uv sync --extra gpu --extra models`: a bare `uv sync` removes the AI-model packages. Everything under `out/`, `models/` and `.cache/` is git-ignored.

## The workflow for slide backgrounds

1. **Explore.** `uv run kaleido explore IMAGE --look slide` makes `out/explore/NAME/NAME_contact.png`
   (3840 px wide, black padding, each cell numbered and labelled) plus `01.params.yaml` ... `12.params.yaml`,
   the full recipe for each cell. A copy of every sheet goes to `out/explore/_sheets/`.
   `--area centre` (or `left`, `right`, `box:x,y,w,h`) forces where the quiet zone goes; by default each
   cell gets a random left or right zone. `--width 7680` makes a bigger sheet, `--pad 0` removes the padding.
   A recipe that already exists in `out/explore/NAME/` is reused, so rerunning `explore` never changes the settings behind
   a pick; `--fresh` redraws all 12. Cells 5, 8 and 12 were redrawn after the first round of picks (nobody picked their
   original zoomed-out settings), from the ranges of the settings that were picked.
   **Art / VJ instead of slides:** `explore --for art` (or `batch.py explore --for art`) uses different settings: no
   text zone, hub in the middle, no frame mode, and the whole range of zoom and wedge counts, saved under `out/explore_art/`.
   The slide settings were tuned by picks made while imagining centred text, so they are not the right ones for art.
2. **Pick** a number per image.
3. **Render it at full quality:**

       uv run --extra models kaleido still IMAGE --recipe out/explore/NAME/07.params.yaml \
           --look slide --size 1080p --upscale 4x-UltraSharpV2 --post

Across many images, `batch.py` does steps 1 and 3 (see its docstring; `--text-zone centre` is its default):

    uv run --extra models python batch.py explore            # sheets for every image in decks/_media/ryan
    uv run --extra models python batch.py finals picks.yaml  # renders what picks.yaml lists

`picks.yaml` maps an image name (the short name in the sheet's file name) to recipe numbers. Finals land in
`out/final/NAME_NN.png` beside their recipe. `--size 4k` for 4K, `--no-post` to skip the slow deblur.

**Test at 1080p first.** That is the size slides need, and it is a quarter of the cost of 4K.

## Looks (`--look`)

| Look | What the calm zone does to tone | Use for |
|------|--------------------------------|---------|
| `art` (default) | Nothing: the zone only simplifies the pattern. No auto-darkening, no global dimming (exposure 0, vignette 0.1). | VJing, prints, anything without text |
| `slide` | Highlights roll off towards a ceiling set by 4.5:1 contrast against white text, the zone is dimmed 0.5 EV, colour is kept. Also turns on edge vibrance and ambient tint (below). | Slide backgrounds with white text |
| `flatten` | The first version: flattens contrast in the zone, with its old global tone (-0.7 EV, 0.15 desat, 0.25 vignette). | Reproducing old renders only |

**Where the quiet area is, separately from the pattern:** the pattern's calm zone (`--safe-area`, and where the hub goes) and the zone where `slide` dims and rolls off highlights for text (`--text-zone`) are independent. `--text-zone centre` (or `title`, a narrower centred band, `left`, `right`, `box:x,y,w,h`) puts the quiet area where centred text will go without moving the pattern you picked. Default for a single `still`: the same as the pattern zone. `batch.py` uses `centre`.

`slide` prints the zone's contrast ratio for white and black text and auto-darkens the zone (only the zone, not the whole picture) if needed.
Settings it applies (all overridable with `--set`): `grade.calm_dim=-0.5`, `grade.calm_knee=0.3`,
`grade.calm_desat=0`, `grade.exposure=0`, `grade.desat=0`, `grade.vignette=0.1`, `grade.edge_sat=3`, `grade.edge_start=0.15`, `grade.ambient=0.8`, `grade.ambient_sigma=0.08`.
`--text dark` checks black text instead (reports only; the roll-off is for light text).

- **Edge vibrance** (`edge_sat`): saturation grows smoothly towards the frame edges, more for dull colours
  than vivid ones. It can only strengthen tint that exists, so neutral grey stays grey. 3 is good, 6 is garish.
- **Ambient tint** (`ambient`): neutral grey/white areas take the colour of their surroundings, spread from
  nearby saturated pixels. Brightness is unchanged, so contrast against text does not move; only the tint does.
  `ambient_sigma` is the spread as a fraction of frame height.

## What it does to the picture

- **Fold.** The picture is folded into `fold.n` wedges with rounded creases (`fold.soft`). `fold.n` can be a
  fractional number: it becomes that many full wedges plus one squeezed into a thin sector, so lines stay crisp and
  only the density changes (no crossfade, no ghosting). `fold.seam` moves the squeezed wedge.
- **Imperfection.** A curl-noise warp bends the seams (`warp.amp` = how bent the lines get, `warp.freq` = size of
  the bends; independent of each other), and each wedge drifts slightly in rotation, scale, hue and which patch of
  the source it shows (`wedge.*`).
- **Calm zone** (`safe.area`): a noisy rounded rectangle where the pattern thins out, with the hub placed away from it.
- **Frame mode** (`--mode frame`, or `-p frame`): the symmetry wraps around the zone, like frost growing in from the
  window edge, and the zone itself becomes large, nearly solid shapes. Best for centred text.
- **Core** (`core.*`): an irregular disc at the hub or zone centre showing the source unfolded, so wedges never pinch to a point.
- **How much of the original shows:** `src.scale` (bigger shows more; about 0.8-1.4 reads as "less zoomed in",
  the default is 1.0), fewer wedges also show more.
- Black letterbox bars on the source are cropped automatically.

All parameters, with defaults and comments, are in `kaleido/params.py`. Set any with `--set group.name=value`.
Presets in `presets/` (`calm`, `frost`, `petals`, `frame`) are partial parameter files; `-p NAME` or `-p path.yaml`.
Every `still` writes `NAME.params.yaml` beside the image, the exact recipe; `--recipe FILE` starts from one
(with `--seed` or `--set` applied on top).

## Settings per image group (`kaleido.yaml`)

Different kinds of image want different settings (the experimance photos have straight roads that a strong warp makes
wobbly; the ink images are fine). `kaleido.yaml` in the tool's folder (global) and/or in an image's folder (added on top)
lists groups matched by file name, each with settings for `art`, `slide` or `all`:

    groups:
      - match: ["experimance_*"]
        art:
          sample: {warp.amp: [0.03, 0.12]}   # narrow the random draw of a setting to (low, high)
          params: {warp.freq: 0.8}           # or fix a setting outright

`explore` applies it when it draws settings. Recipes already saved, `--recipe` and `--set` always win, so a config never
changes the settings behind a pick; to apply a new rule to an image with no picks, redraw it with `explore --fresh`
(`batch.py explore --for art --only 'experimance_*' --fresh`). `--config FILE` uses one specific file. The shipped
`kaleido.yaml` has one rule: warp.amp 0.03-0.12 for `experimance_*` in art sheets. The other aerial photos (river,
seaside, green_roofs, road_roots, mvargo) are not covered.

## Commands

| Command | Does |
|---------|------|
| `explore IMAGE` | Numbered contact sheet of 12 recipes (the ranges lean towards showing more of the original) |
| `still IMAGE` | Render one image: `--size preview/1080p/4k/WxH`, `-p`, `--recipe`, `--set`, `--look`, `--safe-area`, `--seed` |
| `sheet IMAGE` | Contact sheet over chosen settings: `--vary key=a,b,c` (repeatable; all combinations) or `--count N` seeds |

Contact-sheet options for `explore` and `sheet`: `--width`, `--cell WxH`, `--cols`, `--pad`.

## AI source upscale and deblur (optional)

Needs the extra install: `uv run --extra models kaleido ...` (CPU-only torch, spandrel and ncnn on Linux). Model files go in
`models/` (not committed; names match with `-` or `_` interchangeably). Downloaded so far: `4x-UltraSharpV2.safetensors`
(Hugging Face), the ArtClarity and Focus `.pth` files (OpenModelDB links go to OneDrive and Mega, so by hand).

- **`--upscale MODEL`** (recommended for every source photo): sharpens and enlarges the source before it is folded.
  Cached in `.cache/upscale/`, so each source is processed once per model. About 5-6 minutes for a 1024 px source on this
  CPU (DAT model, 4 s per 128 px tile). The biggest sharpness gain we measured: road markings become real lines.
  It can leave faint dark halos on very sharp edges. Because it runs on the source, not per frame, it cannot flicker in video.
  `--upscale-from PX` (default 1024) shrinks big sources first to save time; `--source-max PX` caps the result (4096).
- **`--post [MODEL]`**: a 1x deblur model on the finished picture. Bare `--post` uses `1x_ArtClarity_strong`, picked by
  eye over ArtClarity, Focus and Focus_Moderate (full Focus left colour fringes at sharp corners). Slow: about 7 minutes
  per 1080p frame and 20 per 4K on CPU, because a 1x model works at full resolution (a GPU would take seconds).
  **`--post-backend vulkan`** runs it on the GPU instead (Radeon iGPU here, any Vulkan device through ncnn, no ROCm): about
  80 s per 1080p frame with a busy CPU, against ~7 minutes. fp16 by default (differs from fp32 by at most 2/255 after rounding to
  8-bit; `--fp32` is about 2.5x slower). Only plain 1x RRDBNet models convert (ArtClarity does; the DAT upscaler does not, so
  `--upscale` stays on torch). The first run converts the model into `.cache/ncnn/` and checks it against torch. Needs a hardware
  Vulkan device (`vulkaninfo --summary` should list one besides llvmpipe). `batch.py finals ... --post-backend vulkan` passes it on.
  Vulkan and torch deblurs are cached separately and differ slightly (mean 0.2/255).
  The deblurred picture is cached in `.cache/post/` (the grade is applied after it), so changing the look, text zone or contrast target re-renders in seconds. `--post-strength 0.5` blends it with the unprocessed picture (not tried yet). Final renders only.

Licences, from OpenModelDB (not legal advice): 4x-UltraSharpV2 and 1x-Focus are CC-BY-NC-SA-4.0 (non-commercial,
share-alike); 1x-ArtClarity is WTFPL. Check before using output in TPL material.

## Layout

    kaleido/params.py       all parameters, defaults, keyframe evaluation (a number or a [{t, v, ease}] track)
    kaleido/mapping.py      the coordinate map, one pixel at a time, in "shader style" (numba)
    kaleido/noise.py        hand-written simplex noise and fBm (integer hash, so a GLSL port gives the same field)
    kaleido/render_cpu.py   source pyramid, bicubic/trilinear sampling, unsharp
    kaleido/grade.py        looks, tone, edge vibrance, ambient tint, contrast report, dither and encode
    kaleido/explore.py      recipe sampler and contact sheets
    kaleido/models.py       optional AI models (spandrel), tiling, caching
    kaleido/vk.py           Vulkan backend for 1x models (ncnn): conversion, check against torch, inference
    kaleido/cli.py          the command line
    batch.py, picks.yaml    explore many images / render the picks
    presets/, tests/
    gpu/                    the live version: shader, kaleido-live, Vimix session, guide (docs/live/RUNNING.md)
    tools/, chataigne/      the Chataigne control project, built over MCP, and its settings drop-in
    patches/vimix/          the Vimix patch (mipmapped sRGB filter input)

## Known issues

- Not yet checked on many sources: the `slide` look's edge vibrance and ambient tint were tuned by eye on two ink images.
- The upscaler can add dark halos at very sharp edges; the deblur adds grain in flat areas.
- A squeezed wedge (fractional `fold.n`) shows as a thin, dense streak sector at small fractions.
- In polar mode with a centred zone the middle is not visibly calmer (only darker); use frame mode for centred text.
- Colour is whatever the source has: a nearly colourless source gives a colourless result.

## Next

Done since this section was written: the GLSL port with CPU/GPU parity tests, the real-time runner,
Vimix and Chataigne (see the top). Still open for the still renderer: a video version (video in, video
out, with parameters interpolated smoothly) through a PyAV or ffmpeg frame pipe; the shader could
render it, now that it matches the CPU.
