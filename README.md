# kaleido

A natural, imperfect kaleidoscope. It folds a picture into repeating wedges whose seams wander and whose
copies differ slightly, so it looks like frost or a flower instead of a mirror trick. It works in two ways:

- **Stills, on the CPU.** One photo in, one finished picture out, at any size, with optional AI upscaling.
  Made for slide backgrounds with a quiet area for text, and for prints.
- **Live, on the GPU.** The same fold as one GLSL shader, at 60 fps on a laptop iGPU (6.9 ms per 1080p
  frame). It plays images, video or a camera in its own window, or runs inside [Vimix](https://github.com/brunoherbelin/vimix)
  as a custom filter. A MIDI controller drives it through [Chataigne](https://benjamin.kuperberg.fr/chataigne/).

![The test card, folded](docs/live/img/overview.jpg)

## What makes it different

- **Turn any knob and nothing pops.** In most shaders, changing a parameter live makes the picture jump.
  Here every control is continuous by design, and a test sweeps each one across its whole range looking
  for jumps (`tests/test_gpu_continuity.py`):
  - The wedge count can be fractional: 5.5 is five wedges plus one squeezed wedge, so sweeping it changes
    density smoothly instead of snapping or crossfading two images.
  - Warp speed is integrated into a position. With the usual `time * speed`, changing the speed late in
    a show jumps the image by `time × Δspeed`; here it only bends the motion.
  - Each control is smoothed with its own time constant (in Chataigne, or in kaleido-live), so a coarse
    7-bit MIDI knob glides.
  - A dropped frame can't jolt the noise: the time step is capped.
  - Faders pick up: after a preset moves a control, its fader does nothing until it reaches the current
    value, and knobs with LED rings are sent the value, so nothing jumps on the first touch.
- **No shimmer.** A kaleidoscope squeezes large parts of the source into a few pixels near the centre,
  which makes most kaleidoscope shaders sparkle and crawl. This one measures each pixel's footprint in the
  source and averages over it. It is checked against an 8× supersampled reference.
- **Imperfect on purpose.** Curl-noise warps bend the seams, and each wedge drifts slightly in angle,
  scale, hue and position. How far the seams bend and how big the bends are set separately.
- **A quiet area for text.** A ragged calm zone, where the pattern thins out, and a core at the centre
  that shows the source unfolded, so the wedges never pinch to a point.
- **Mixes that follow the fold.** Crossfading to the original can be flat, or the calm zone can keep the
  photo longest, the fold can bloom out from the centre, or a wobbling wipe can sweep from the zone edge.
- **Stills and live give the same picture.** The shader is a port of the CPU renderer, and tests check
  that they agree: the coordinate maps match to a median of 4e-4 px. The noise uses an integer hash, so
  GLSL and Python produce the same field, and the same seed always gives the same picture.
- **Fits a real rig.** It runs in stock Vimix as a custom filter, with its controls appearing as
  sliders, at 60 fps with 23 controls changing 50 times a second each. The Chataigne project is generated
  from one control list (`gpu/spec.py`) and needs no MIDI learn: it has a layout for the AKAI APC40
  mkII and a generic one on CC 21–46. Edit the shader while kaleido-live runs and it reloads.

## Install

Developed and tested on Linux (Ubuntu, AMD Radeon 780M, Mesa). It needs Python 3.11+ and
[uv](https://docs.astral.sh/uv/).

    git clone https://github.com/RKelln/kaleido && cd kaleido
    uv sync --extra gpu                 # add --extra models for the AI upscaler (large: torch)

Name every extra you want on each `uv sync`: a bare `uv sync` removes the ones you leave out.

## Live in a minute

    uv run kaleido-live path/to/video.mp4      # or an image, or --camera 0

Drag with the mouse to move the kaleidoscope's centre and scroll to zoom. **[ ]** change the number of
wedges, **M** switches between the fold and the original, **F** goes fullscreen. Every control can also be
set over OSC on port 9000 (`/kaleido/fold_n 7`).

- [**Running it live**](docs/live/RUNNING.md): kaleido-live, Vimix, the Chataigne project, MIDI and OSC.
- [**Every control, illustrated**](docs/live/CONTROLS.md): each of the 26 controls at four values, on a
  test card that shows where every piece of the picture came from.
- [Measurements](gpu/ACCEPTANCE.md): frame times, Vimix under load, anti-aliasing against a
  supersampled reference.
- [The design](docs/live/live-kaleido.md): why it is built this way, and the evidence for it.

## Stills in a minute

    uv run kaleido explore IMAGE                        # 12 numbered options on one contact sheet
    uv run kaleido still IMAGE --recipe out/explore/NAME/07.params.yaml -o picture.png

[**The still renderer**](docs/stills.md): the workflow, the looks, every parameter, AI upscaling and
deblurring.

## Layout

    kaleido/                the CPU renderer: parameters, the map (numba), noise, sampling, grading, CLI
    gpu/                    the live version: the shader, kaleido-live, the Vimix session writer, test card, guide
    tools/, chataigne/      the Chataigne control project (built over Chataigne's MCP server) and its settings
    skills/chataigne/       a reusable agent skill (any harness): Chataigne over MCP, headless, gotchas
    patches/vimix/          an optional Vimix patch: mipmapped, linear-light input for custom filters
    presets/, kaleido.yaml  parameter presets; per-image-group settings
    batch.py                explore many images / render the picks
    tests/                  `uv run python -m pytest tests/`, including CPU/GPU parity

## Next

- A video version of the still renderer: video in, video out, with the parameters keyframed. The shader
  can render it now that it matches the CPU.
- Testing with more MIDI controllers, and offering the Vimix patch upstream.

## License

MIT, see [LICENSE](LICENSE). The exceptions are two files derived from Vimix, which stay under Vimix's
GPL-3.0: the patch in `patches/vimix/` and `gpu/vimix_preamble.glsl`.

The code was written by Claude (Anthropic) and directed by Ryan Kelln.
