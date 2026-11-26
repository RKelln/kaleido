"""Render the illustrated controls guide: every live control at four values, on the test card.

    uv run python -m gpu.guide              # writes docs/live/img/*.jpg and docs/live/CONTROLS.md

Uses the same shader text Vimix runs (gen_shader.shader, target vimix, AA 2) on the headless host, so
the pictures are what a performer sees. Each strip changes one control from a baseline; the other
controls stay at the baseline's values (named above each strip).
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np

from . import gen_shader, spec
from .harness import Host
from .testcard import card

ROOT = Path(__file__).resolve().parent.parent
DOC = ROOT / "docs" / "live" / "CONTROLS.md"
IMG = ROOT / "docs" / "live" / "img"
TILE = (480, 270)
RENDER = (960, 540)  # rendered at 2x, then downsized: the guide shows the shader, not its aliasing
CC = {c.glsl: 21 + i for i, c in enumerate(spec.CONTROLS)}
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from chataigne_setup import apc40_place  # noqa: E402

# Baselines. "clean": one centred fold with nothing else, so each control's effect is alone on screen.
CLEAN_SETS = ["safe.area=none", "fold.cx=0", "fold.cy=0", "src.ox=0", "warp.amp=0", "wedge.rot=0",
              "wedge.scale=0", "wedge.hue=0", "wedge.shift=0", "core.radius=0"]
BASELINES = {
    "clean": ("one centred 5-fold, no warp, no drift, no calm zone", CLEAN_SETS, {}),
    "warped": ("clean, plus warp_amp 0.6", CLEAN_SETS, {"warp_amp": 0.6}),
    "drift": ("clean, plus some of every per-wedge drift", CLEAN_SETS,
              {"wedge_rot": 8.0, "wedge_scale": 0.1, "wedge_hue": 15.0, "wedge_shift": 0.15}),
    "default": ("the default live settings: calm zone on the left, hub right of centre, warp and drift on", [], {}),
    "zone": ("the default live settings, with fold_mix 0.4 and mix_shape 6 so the calm zone shows as the area "
             "where the original card comes through", [], {"fold_mix": 0.4, "mix_shape": 6.0}),
}


@dataclass
class Strip:
    glsl: str
    values: list[float]
    base: str
    text: str
    extra: dict = field(default_factory=dict)
    time: float = 0.0


STRIPS = [
    # A fold
    Strip("fold_n", [2, 3, 5.5, 12], "clean",
          "How many wedges. Fractional values add one squeezed wedge (5.5 = five full wedges and a thin one), so "
          "sweeping it changes density without ghosting. It is smoothed hard (1.5 s): fast sweeps strobe."),
    Strip("fold_rot", [0, 15, 45, 90], "clean", "Turns the whole fold about the hub, in degrees."),
    Strip("fold_soft", [0, 0.3, 0.6, 0.9], "clean",
          "Rounds the creases. 0 is a hard mirror line; higher values bend the image smoothly across the seam."),
    # B warp
    Strip("warp_amp", [0, 0.3, 1, 3], "clean",
          "How far the curl-noise warp bends everything (watch the diagonals and the grid lines)."),
    Strip("warp_freq", [0.3, 0.8, 1.6, 4], "warped", "Size of the bends: low = broad sweeps, high = fine ripples."),
    Strip("warp_speed", [0, 0.25, 0.5, 1], "warped",
          "How fast the warp moves, in noise units per second; here, the frame after 4 s. Chataigne never sends it "
          "directly: it integrates it into warp_phase, so changing speed never makes the image jump.", time=4.0),
    Strip("warp_oct", [1, 2, 3, 4], "warped", "Detail layers in the warp: 1 is smooth, 4 adds small wiggles. Costs GPU time."),
    # C drift
    Strip("wedge_rot", [0, 3, 6, 12], "clean",
          "Each wedge turns a little differently (degrees), so the copies stop matching exactly."),
    Strip("wedge_scale", [0, 0.05, 0.1, 0.2], "clean", "Each wedge is zoomed slightly differently."),
    Strip("wedge_hue", [0, 8, 15, 30], "clean", "Each wedge is tinted slightly differently (degrees of hue)."),
    Strip("wedge_shift", [0, 0.1, 0.2, 0.3], "clean", "Each wedge shows a slightly different patch of the source."),
    Strip("wedge_freq", [0.1, 0.5, 1.5, 3], "drift",
          "How quickly the drift changes from wedge to wedge: low = neighbours alike, high = every wedge different."),
    # D calm
    Strip("safe_wobble", [0, 0.14, 0.25, 0.4], "zone",
          "The calm zone (a quiet area for text; here the left half) is a noisy rounded rectangle. This is how "
          "ragged its edge is. In the art look the zone only simplifies the pattern, which is hard to see on a "
          "test card, so these strips show the zone through mix_shape 6."),
    Strip("safe_feather", [0.05, 0.2, 0.4, 0.8], "zone", "How gradually the pattern thins out into the calm zone."),
    Strip("safe_power", [2, 3, 4.5, 8], "zone", "The zone's shape: 2 is an ellipse, 8 is nearly a rectangle."),
    Strip("core_radius", [0, 0.1, 0.2, 0.3], "clean",
          "A disc at the hub showing the source unfolded, so the wedges never pinch to a point."),
    # E mix
    Strip("fold_mix", [0, 0.33, 0.66, 1], "clean", "Fold against the untouched input: 0 = the input, 1 = all fold."),
    Strip("mix_shape", [0, 1, 2, 3], "default",
          "How fold_mix blends, shown at fold_mix 0.5: 0 flat crossfade, 1 screen (both images at full strength, "
          "adding like overlapping projectors), 2 the fold blooms out of the hub, 3 a wobbling wipe from the zone "
          "edge. Not shown: 4 luma key (below), 5 lighten (each colour channel takes the brighter image, as Vimix's Lighten only), 6 the calm "
          "zone keeps the input longest (as in the zone strips above).", extra={"fold_mix": 0.5}),
    Strip("mix_key", [0.05, 0.13, 0.25, 0.4], "default",
          "mix_shape 4, the luma key: the input lies on top and its parts darker than mix_key are see-through to "
          "the fold. Raise it to let the fold through more of the input.", extra={"mix_shape": 4.0}),
    # F frame
    Strip("view_logzoom", [-1, 0, 1, 2], "clean", "Zooms the view (log scale): negative zooms out, positive zooms in."),
    Strip("src_scale", [0.25, 0.5, 1, 3], "clean", "How much of the source each wedge shows: bigger shows more of it."),
    Strip("src_ox", [-1, -0.3, 0.3, 1], "clean", "Slides which part of the source is folded, left/right."),
    Strip("src_oy", [-1, -0.3, 0.3, 1], "clean", "Slides which part of the source is folded, up/down."),
    Strip("src_rot", [0, 30, 90, 180], "clean", "Rotates the source before it is folded (unlike fold_rot, the wedges stay put)."),
    Strip("fold_cx", [-0.6, 0, 0.3, 0.7], "clean",
          "Moves the hub (the kaleidoscope's centre) left/right, in frame heights from the middle. "
          "Mouse-drag in kaleido-live; CC 44."),
    Strip("fold_cy", [-0.4, 0, 0.2, 0.5], "clean", "Moves the hub up/down (positive = down). CC 45."),
]


def _label(tile: np.ndarray, text: str) -> np.ndarray:
    bar = np.full((34, tile.shape[1], 3), 24, np.uint8)
    cv2.putText(bar, text, (10, 24), cv2.FONT_HERSHEY_DUPLEX, 0.7, (235, 235, 235), 1, cv2.LINE_AA)
    return np.vstack([bar, tile])


def _fmt(v: float) -> str:
    return f"{v:g}"


class Renderer:
    def __init__(self):
        self.host = Host()
        self.src = card(1920, 1080)
        self._cache: dict[str, tuple[str, dict]] = {}

    def baseline(self, name: str) -> tuple[str, dict]:
        if name not in self._cache:
            _, sets, extra = BASELINES[name]
            p = gen_shader.build_params(sets=sets)
            text = gen_shader.shader(p, target="vimix", aa=2)
            u = gen_shader.control_defaults(p) | {"time_scale": 1.0, "warp_phase": 0.0} | extra
            self._cache[name] = (text, u)
        return self._cache[name]

    def tile(self, base: str, over: dict, time: float = 0.0, src: np.ndarray | None = None) -> np.ndarray:
        text, u = self.baseline(base)
        img = self.host.render(text, self.src if src is None else src, *RENDER, u | over, time=time, mipmaps=False)
        return cv2.resize(img, TILE, interpolation=cv2.INTER_AREA)


def save(path: Path, rgb: np.ndarray) -> None:
    cv2.imwrite(str(path), cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), [cv2.IMWRITE_JPEG_QUALITY, 88])


def build(photo: str | None = None) -> None:
    IMG.mkdir(parents=True, exist_ok=True)
    r = Renderer()
    # overview: the card, the clean fold, the default
    tiles = [_label(cv2.resize(r.src, TILE, interpolation=cv2.INTER_AREA), "the test card (input)"),
             _label(r.tile("clean", {}), "clean baseline"),
             _label(r.tile("default", {}), "default live settings")]
    if photo:
        cap = cv2.VideoCapture(photo)
        ok, frame = cap.read()
        if ok:
            ph = cv2.cvtColor(cv2.resize(frame, (1920, 1080)), cv2.COLOR_BGR2RGB)
            tiles.append(_label(r.tile("default", {}, src=ph), "default, on a photo"))
    save(IMG / "overview.jpg", np.hstack(tiles))

    md = [HEAD]
    group_of = {c.glsl: g for g, cs in spec.GROUPS.items() for c in cs}
    current = None
    for s in STRIPS:
        g = group_of[s.glsl]
        if g != current:
            current = g
            md.append(f"\n## {GROUP_TITLES[g]}\n")
        ctl = spec.BY_GLSL[s.glsl]
        tiles = [_label(r.tile(s.base, s.extra | {s.glsl: float(v)}, s.time), f"{s.glsl} = {_fmt(v)}") for v in s.values]
        save(IMG / f"ctl_{s.glsl}.jpg", np.hstack(tiles))
        base_note = BASELINES[s.base][0] + (", " + ", ".join(f"{k} {_fmt(v)}" for k, v in s.extra.items()) if s.extra else "")
        md.append(f"### `{s.glsl}`  ·  CC {CC[s.glsl]}  ·  APC40 {apc40_place(s.glsl)}  ·  {_fmt(ctl.lo)} to {_fmt(ctl.hi)}"
                  f"{' (log knob)' if ctl.curve == 'log' else ' (whole steps)' if ctl.curve == 'step' else ''}\n\n"
                  f"{s.text}\n\n![{s.glsl}](img/ctl_{s.glsl}.jpg)\n<sub>Baseline: {base_note}.</sub>\n")
    md.append(still_vs_live(r))
    DOC.write_text("\n".join(md))
    print(f"wrote {DOC.relative_to(ROOT)} and {len(STRIPS) + 1} images in {IMG.relative_to(ROOT)}")


def still_vs_live(r: Renderer) -> str:
    """The still renderer (the real `kaleido still` command) against the shader, on the test card."""
    card_png = IMG / "testcard.png"
    cv2.imwrite(str(card_png), cv2.cvtColor(r.src, cv2.COLOR_RGB2BGR))
    W, H = RENDER
    rows, stats = [], []
    for base in ("clean", "default"):
        _, sets, extra = BASELINES[base]
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "still.png"
            cmd = [str(Path(sys.executable).parent / "kaleido"), "still", str(card_png), "--size", f"{W}x{H}",
                   "--look", "art", "--seed", "1", "-o", str(out)] + [x for s_ in sets for x in ("--set", s_)]
            subprocess.run(cmd, check=True, capture_output=True)
            still = cv2.cvtColor(cv2.imread(str(out)), cv2.COLOR_BGR2RGB)
        text, u = r.baseline(base)
        live = r.host.render(gen_shader.shader(gen_shader.build_params(sets=sets), target="vimix", aa=2,
                                               srgb_texture=True), r.src, W, H, u, mipmaps=False, srgb=True)
        d = np.abs(still.astype(np.float32) - live.astype(np.float32)).max(axis=2)
        db = np.abs(cv2.GaussianBlur(still.astype(np.float32), (0, 0), 2)
                    - cv2.GaussianBlur(live.astype(np.float32), (0, 0), 2)).max(axis=2)
        stats.append((base, d.mean(), np.percentile(d, 99), db.mean()))
        diff = np.clip(d * 4, 0, 255).astype(np.uint8)
        diff = np.repeat(diff[..., None], 3, axis=2)
        sm = lambda a: cv2.resize(a, TILE, interpolation=cv2.INTER_AREA)  # noqa: E731
        rows.append(np.hstack([_label(sm(still), f"kaleido still ({base})"), _label(sm(live), f"live shader ({base})"),
                               _label(sm(diff), "difference x4 (black = same)")]))
    save(IMG / "still_vs_live.jpg", np.vstack(rows))
    table = "\n".join(f"| {b} | {m:.1f} | {p:.0f} | {mb:.1f} |" for b, m, p, mb in stats)
    return f"""
## Still vs live: the same picture

The still renderer (`uv run kaleido still testcard.png --size {W}x{H} --look art`, numba on the CPU) and the
live shader, given the same parameters and the same test card. Phase correlation finds no shift between
them (under 0.15 px). What differs is filtering, at the edges of the labels and grid lines: the still
renderer samples a pre-blurred pyramid, then applies an unsharp mask (`render.unsharp` 0.35), which
the shader leaves to Vimix's own Unsharp filter. The geometry is checked much more tightly by
`tests/test_gpu_parity.py`: the coordinate map agrees to a median of 4e-4 px.

(This comparison found that `kaleido still` trimmed 3 px off every edge of every source, bars or not,
which rescaled the picture by about 0.3 % against the live version. Fixed in `crop_borders`: the trim is
now applied only on a side that has a bar.)

![still vs live](img/still_vs_live.jpg)

| baseline | mean difference /255 | p99 /255 | mean after a 2 px blur /255 |
|---|---|---|---|
{table}
"""


GROUP_TITLES = {"A_fold": "Fold", "B_warp": "Warp (the imperfection)", "C_drift": "Per-wedge drift",
                "D_calm": "Calm zone and core", "E_mix": "Mix with the original", "F_frame": "Framing and the hub"}

HEAD = """# Live controls, illustrated

<!-- GENERATED by `uv run python -m gpu.guide`; edit gpu/guide.py, not this file. -->

Every live control (`gpu/spec.py`) at four values, rendered by the same shader Vimix runs, on a test card
made so you can see where every piece of the picture came from (`uv run python -m gpu.testcard`):

- **cells** A1 (top left) to P9 (bottom right): hue goes round the colour wheel left to right, lightness
  goes dark to light top to bottom. A reversed label means that wedge is a mirror image.
- **the centre**: the bullseye with a red C, and the white crosshair through the whole frame
- **the corners**: white TL / TR / BL / BR boxes with red brackets
- **the middle of each edge**: yellow arrows T / B / L / R pointing outwards
- **the diagonals**: thin white lines, which show how much the warp bends straight lines

![overview](img/overview.jpg)

How to drive them: over OSC, `/vimix/kaleido/uniform sf <name> <value>` to Vimix (port 7000) or
kaleido-live (9000), or `/kaleido/<name> <value>` to kaleido-live alone; from MIDI through Chataigne, on
the CC numbers below, or the AKAI APC40 mkII positions (see [RUNNING.md](RUNNING.md)). In kaleido-live the mouse moves the hub (drag),
right-click recentres it, the scroll wheel zooms, and C makes the hub follow the cursor.
"""


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--photo", help="a photo or video you have the rights to, for a last overview tile")
    a = ap.parse_args()
    build(a.photo)


if __name__ == "__main__":
    main()
