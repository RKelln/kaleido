"""kaleido: natural, imperfect kaleidoscope backgrounds for slides and VJ visuals.

    kaleido explore IMAGE [--look slide] [--area centre]   numbered contact sheet of 12 recipes; pick one
    kaleido still IMAGE --recipe out/explore/NAME/07.params.yaml --upscale 4x-UltraSharpV2 --post
    kaleido still IMAGE -p frost --safe-area left --look slide -o bg.png        # one image, by hand
    kaleido sheet IMAGE --vary fold.n=5,6,7 --vary src.scale=0.8,1.2             # grid over chosen settings

Any parameter can be set with --set group.name=value (kaleido/params.py lists them all). Every `still`
writes its resolved recipe beside the image (NAME.params.yaml) so a result can be reproduced or varied.
`--look` chooses the tone treatment of the calm zone: art (default), slide, or flatten (the old one).
See README.md for the workflow, and batch.py for doing it across many images.
"""

from __future__ import annotations

import argparse
import copy
import itertools
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import yaml

from . import params as pm
from .grade import encode, grade, save
from .render_cpu import Pyramid, load_source, render_linear


DEFAULT_POST = "1x_ArtClarity_strong"  # chosen by eye against ArtClarity, Focus and Focus_Moderate (2026-10-09)
SIZES = {"preview": (960, 540), "1080p": (1920, 1080), "4k": (3840, 2160)}


def parse_size(s: str) -> tuple[int, int]:
    if s in SIZES:
        return SIZES[s]
    try:
        w, h = s.lower().split("x")
        return int(w), int(h)
    except ValueError:
        raise SystemExit(f"--size: {s!r} is not preview/1080p/4k/WxH")


LOOK_KEYS = ("exposure", "desat", "vignette", "calm_mode", "calm_desat", "calm_dim", "calm_knee", "edge_sat", "edge_start", "ambient", "ambient_sigma")


def apply_look(p: dict, look: str) -> None:
    """Tone treatment of the calm zone. art (default): none, the zone only simplifies the pattern.
    slide: highlights roll off towards a ceiling, colour kept, zone dimmed a little (white text
    readable). flatten: the first version, which flattens contrast in the zone (kept so older
    recipes reproduce)."""
    g = p["grade"]
    for k in LOOK_KEYS:  # a look starts from the defaults, so one look's settings never leak into another (e.g. through a saved recipe)
        g[k] = pm.DEFAULTS["grade"][k]
    if look == "art":
        g["calm_mode"] = "none"
    elif look == "slide":
        g.update(calm_mode="range", calm_desat=0.0, calm_dim=-0.5, calm_knee=0.3,
                 exposure=0.0, desat=0.0, vignette=0.1,  # the dimming belongs to the text zone, not the whole frame
                 edge_sat=3.0, edge_start=0.15, ambient=0.8, ambient_sigma=0.08)
    elif look == "flatten":
        g.update(calm_mode="flatten", exposure=-0.7, desat=0.15, vignette=0.25)  # the first version's tone, so old renders reproduce


def build_params(args) -> dict:
    p = pm.load_preset(args.preset)
    if args.recipe:  # a saved NAME.params.yaml: its parameters (and seed, unless --seed is given)
        rec = yaml.safe_load(Path(args.recipe).read_text())
        pm.deep_update(p, rec["params"])
        if args.seed is None:
            args.seed = rec.get("seed", 1)
    if args.safe_area:
        p["safe"]["area"] = args.safe_area
    if args.text_zone:
        p["safe"]["tone_area"] = args.text_zone
    apply_look(p, args.look)
    if args.look == "art":
        args.target_contrast = None  # no auto-darkening either
    elif args.look == "slide" and args.target_contrast is None:
        args.target_contrast = 4.5  # slides: guarantee white-text readability
    if args.mode:
        p["fold"]["mode"] = args.mode
    pm.apply_overrides(p, args.set or [])
    return p


def load_pyramid(args) -> Pyramid:
    return Pyramid(load_source(args.image, args.upscale, args.upscale_from, args.source_max, args.tile, args.device))


def post_cached(lin, p, seed, width, height, t, args):
    """The deblur is the slow step (minutes) and does not depend on the grade, which is applied after it, so
    its result is cached on disk: changing the look, tone zone or contrast target re-grades in seconds."""
    import hashlib
    import json

    import numpy as np

    from .models import CACHE_DIR, find_model, post_process

    q = {k: v for k, v in p.items() if k != "grade"}  # everything that changes the picture before grading
    q["safe"] = {k: v for k, v in q["safe"].items() if k != "tone_area"}
    img = Path(args.image)
    mp = find_model(args.post)
    code = hashlib.sha1(b"".join((Path(__file__).parent / f).read_bytes() for f in ("mapping.py", "render_cpu.py", "noise.py"))).hexdigest()[:8]
    key = hashlib.sha1(json.dumps([code, q, seed, width, height, t, img.name, img.stat().st_size, args.upscale,
                                   args.upscale_from, args.source_max, mp.name, mp.stat().st_size,
                                   args.post_strength, args.post_tile,
                                   *(["vulkan", not args.fp32] if args.post_backend == "vulkan" else [])], sort_keys=True, default=str).encode()).hexdigest()[:16]
    f = CACHE_DIR.parent / "post" / f"{img.stem[:30]}_{key}.npy"
    if f.exists():
        print(f"deblurred picture from cache: {f.name}", file=sys.stderr)
        return np.load(f).astype(np.float32)
    out = post_process(lin, args.post, args.post_strength, args.post_tile, args.device, args.post_backend, not args.fp32)
    f.parent.mkdir(parents=True, exist_ok=True)
    np.save(f, out.astype(np.float16))
    return out


def render_one(pyr, p, seed, width, height, t, target, text, args=None):
    P, flat = pm.resolve(p, width / height, t)
    lin, m = render_linear(pyr, P, seed, width, height, flat["render.sharp"], flat["render.unsharp"])
    if args is not None and args.post:
        lin = post_cached(lin, p, seed, width, height, t, args)
    lin, report = grade(lin, m, p["grade"], target, text)
    return encode(lin, seed), report, flat


def describe(report: dict, text: str, warn: bool = True) -> str:
    z = report["zone"]
    if not z:
        return "no calm zone, so no legibility check"
    s = f"calm zone: white text {z['white_text']:.1f}:1, black text {z['black_text']:.1f}:1"
    if report["gain"] < 1:
        s += f" (auto-darkened x{report['gain']:.2f})"
    ratio = z["white_text"] if text == "light" else z["black_text"]
    if warn and ratio < 4.5:
        s += f"  WARNING: {text} text is under 4.5:1; darken the zone or use --target-contrast 4.5"
    return s


def cmd_still(args) -> None:
    width, height = parse_size(args.size)
    p = build_params(args)
    args.seed = 1 if args.seed is None else args.seed
    pyr = load_pyramid(args)
    t0 = time.time()
    img, report, flat = render_one(pyr, p, args.seed, width, height, args.t, args.target_contrast, args.text, args)
    dt = time.time() - t0
    out = Path(args.output or f"out/{Path(args.image).stem[:40]}_{width}x{height}_s{args.seed}.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    save(str(out), img)
    recipe = {"source": str(args.image), "seed": args.seed, "size": [width, height], "params": p}
    out.with_suffix(".params.yaml").write_text(yaml.safe_dump(recipe, sort_keys=False))
    print(f"{out}  ({width}x{height}, {dt:.1f}s)")
    print(describe(report, args.text, warn=args.look != "art"))


def cmd_sheet(args) -> None:
    base = build_params(args)
    args.seed = 1 if args.seed is None else args.seed
    pyr = load_pyramid(args)
    variants = []  # (label, params, seed)
    if args.vary:
        axes = []
        for v in args.vary:
            k, _, vals = v.partition("=")
            axes.append([(k, yaml.safe_load(x)) for x in vals.split(",")])
        for combo in itertools.product(*axes):
            p = copy.deepcopy(base)
            for k, val in combo:
                pm.set_path(p, k, val)
            variants.append((" ".join(f"{k.split('.')[-1]}={val}" for k, val in combo), p, args.seed))
    else:
        for i in range(args.count):
            variants.append((f"seed {args.seed + i}", base, args.seed + i))

    cols = args.cols or min(len(variants), 4)
    from .explore import cell_size
    cw, ch = cell_size(args, cols)
    fs = cw / 640
    tiles = []
    for i, (label, p, seed) in enumerate(variants):
        img, report, _ = render_one(pyr, p, seed, cw, ch, args.t, args.target_contrast, args.text, args)
        img = np.ascontiguousarray(img)
        cv2.rectangle(img, (0, ch - round(26 * fs)), (cw, ch), (32, 32, 32), -1)
        cv2.putText(img, label, (round(8 * fs), ch - round(8 * fs)), cv2.FONT_HERSHEY_SIMPLEX, 0.5 * fs, (255, 255, 255), max(1, round(fs)), cv2.LINE_AA)
        tiles.append(img)
        print(f"[{i + 1}/{len(variants)}] {label}")
    from .explore import compose_sheet
    out = Path(args.output or "out/sheet.png")
    out.parent.mkdir(parents=True, exist_ok=True)
    save(str(out), compose_sheet(tiles, cols, args.pad))
    print(out)


def cmd_explore(args) -> None:
    from . import explore
    if args.look == "art":
        args.target_contrast = None
    elif args.look == "slide" and args.target_contrast is None:
        args.target_contrast = 4.5
    for flag in ("recipe", "preset", "set", "safe_area", "mode"):
        if getattr(args, flag, None):
            raise SystemExit(f"explore draws its own settings and ignores --{flag.replace('_', '-')}; use `still`/`sheet`, or --area/--text-zone/--fresh")
    args.recipe = args.preset = args.set = args.safe_area = args.mode = None
    pyr = load_pyramid(args)
    explore.run(args, pyr, render_one, apply_look)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="kaleido", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(sp):
        sp.add_argument("image")
        sp.add_argument("-o", "--output")
        sp.add_argument("-p", "--preset", help="preset name (presets/NAME.yaml) or a path; default: built-in defaults")
        sp.add_argument("--set", action="append", metavar="KEY=VALUE", help="override a parameter, e.g. fold.n=7")
        sp.add_argument("--safe-area", metavar="AREA", help="none | left | right | centre | box:x,y,w,h")
        sp.add_argument("--mode", choices=["polar", "frame"], help="fold.mode: polar (point hub) or frame (symmetry around the zone)")
        sp.add_argument("--seed", type=int, default=None, help="noise seed (default 1, or the recipe's)")
        sp.add_argument("--recipe", metavar="FILE", help="start from a saved NAME.params.yaml")
        sp.add_argument("--t", type=float, default=0.0, help="time, for keyframed parameters")
        sp.add_argument("--target-contrast", type=float, metavar="RATIO", help="darken until the zone reaches this ratio vs white text (e.g. 4.5)")
        g = sp.add_argument_group("AI models (need: uv run --extra models ...; files in tools/kaleido/models/)")
        g.add_argument("--upscale", metavar="MODEL", help="upscale/sharpen the source once before folding, e.g. 4x-UltraSharpV2 (cached)")
        g.add_argument("--upscale-from", type=int, default=1024, metavar="PX", help="shrink a larger source to this long edge before upscaling, to save time (default 1024)")
        g.add_argument("--source-max", type=int, default=4096, metavar="PX", help="cap the source's long edge after upscaling (default 4096)")
        g.add_argument("--tile", type=int, default=128, help="tile size for upscaling (default 128; larger is much slower for DAT models)")
        g.add_argument("--post", metavar="MODEL", nargs="?", const=DEFAULT_POST, help=f"1x deblur model run on the finished picture; bare --post uses {DEFAULT_POST}. SLOW: ~7 min per 1080p frame on CPU")
        g.add_argument("--post-backend", choices=["torch", "vulkan"], default="torch", help="vulkan: run --post on the GPU through ncnn (about 5-10x faster than torch on CPU; 1x RRDBNet models only)")
        g.add_argument("--fp32", action="store_true", help="vulkan backend: full precision instead of fp16 (about 2.5x slower; fp16 differs by at most 2/255)")
        g.add_argument("--post-strength", type=float, default=1.0, help="mix of the post-processed picture, 0-1 (default 1)")
        g.add_argument("--post-tile", type=int, default=512)
        g.add_argument("--device", default="auto", choices=["auto", "cpu", "cuda"], help="auto uses a GPU if torch finds one")
        sp.add_argument("--config", metavar="FILE", help="settings by image group (default: kaleido.yaml in the tool's folder and the image's folder)")
        sp.add_argument("--text-zone", metavar="ZONE", help="where the slide look dims and rolls off highlights, as a quiet area for text: centre | title | left | right | box:x,y,w,h. Default: the same as the pattern's calm zone. The pattern does not move.")
        sp.add_argument("--look", choices=["art", "slide", "flatten"], default="art", help="art (default): no tone change in the calm zone; slide: roll highlights off in the zone, keep colour, readable white text (4.5:1), edge vibrance and ambient tint; flatten: the old contrast flattening")
        sp.add_argument("--text", choices=["light", "dark"], default="light", help="which text colour the legibility check is for")

    s = sub.add_parser("still", help="render one image")
    common(s)
    s.add_argument("--size", default="1080p", help="preview | 1080p | 4k | WxH")
    s.set_defaults(fn=cmd_still)

    s = sub.add_parser("sheet", help="contact sheet of variants")
    common(s)
    s.add_argument("--vary", action="append", metavar="KEY=A,B,C", help="axis to vary; several axes make a grid of all combinations")
    s.add_argument("--count", type=int, default=8, help="without --vary: how many seeds")
    s.add_argument("--cell", metavar="WxH", help="cell size; default: sized so the sheet is --width wide")
    s.add_argument("--width", type=int, default=3840, help="sheet width in px (default 3840)")
    s.add_argument("--cols", type=int)
    s.add_argument("--pad", type=int, default=12, metavar="PX", help="black padding between and around the cells (default 12, 0 = none)")
    s.set_defaults(fn=cmd_sheet)

    s = sub.add_parser("explore", help="numbered contact sheet of varied recipes for one image; pick one to render")
    common(s)
    s.add_argument("--count", type=int, default=12)
    s.add_argument("--cell", metavar="WxH", help="cell size; default: sized so the sheet is --width wide")
    s.add_argument("--width", type=int, default=3840, help="sheet width in px (default 3840)")
    s.add_argument("--cols", type=int)
    s.add_argument("--pad", type=int, default=12, metavar="PX", help="black padding between and around the cells (default 12, 0 = none)")
    s.add_argument("--area", metavar="AREA", help="force the calm zone: left | right | centre | box:x,y,w,h (default: a random left or right per cell)")
    s.add_argument("--for", dest="purpose", choices=["slide", "art"], default="slide", help="slide (default): ranges tuned by the slide-background picks; art: no text zone, full range of zoom and wedge counts, saved under out/explore_art/")
    s.add_argument("--fresh", action="store_true", help="redraw all 12 recipes, overwriting any already saved in the output folder")
    s.add_argument("--tight", action="store_true", help="use the old, more zoomed-in ranges")
    s.set_defaults(fn=cmd_explore)

    args = ap.parse_args(argv)
    args.fn(args)


if __name__ == "__main__":
    main()
