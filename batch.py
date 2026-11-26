#!/usr/bin/env python3
"""Batch workflow for slide backgrounds: explore every image, then render the picks at full quality.

    # 1. a numbered contact sheet of 12 recipes for each image (seconds each, no AI models)
    uv run --extra models python batch.py explore                    # every image in the source folder
    uv run --extra models python batch.py explore --skip ink_03889_2259 --look slide

    # 2. write down the picks (picks.yaml: image name -> recipe numbers), then render them
    uv run --extra models python batch.py finals picks.yaml          # upscale + deblur, ~7 min each on CPU
    uv run --extra models python batch.py finals picks.yaml --no-post --size 4k

picks.yaml:
    experimance_cross_1: [7]
    ink_03889_2259: [1, 2, 3, 6, 7]

Names are the folders under out/explore/ (the short image names in the contact sheets' file names, see
kaleido.explore.slug); each recipe records its source photo, so a demo folder such as
experimance_cross_1_centre_demo works too.
Outputs: out/explore/<name>/ (recipes NN.params.yaml and the sheet), out/explore/_sheets/ (every
sheet in one folder), out/final/<name>_NN.png (+ its recipe). Existing finals are skipped unless
--force. All paths are relative to this folder.
"""

from __future__ import annotations

import argparse
import os
import sys
from fnmatch import fnmatch
from pathlib import Path

import yaml

from kaleido import cli
from kaleido.explore import slug

HERE = Path(__file__).resolve().parent
DEFAULT_SRC = HERE.parent.parent / "decks" / "_media" / "ryan"
EXTS = (".jpg", ".jpeg", ".png", ".webp")


def images(src: Path) -> dict[str, Path]:
    return {slug(p.stem): p for p in sorted(src.iterdir()) if p.suffix.lower() in EXTS}


def cmd_explore(a) -> None:
    imgs = images(Path(a.src))
    skip = set(a.skip or [])
    for name, path in imgs.items():
        if name in skip or (a.only and not any(fnmatch(name, pat) for pat in a.only)):
            continue
        print(f"== {name}", flush=True)
        extra = ["--area", a.area] if a.area else []
        cli.main(["explore", str(path), "--look", "art" if a.purpose == "art" else a.look, "--for", a.purpose, *(["--text-zone", a.text_zone] if a.purpose == "slide" else []), "--count", str(a.count), *extra, *(["--fresh"] if a.fresh else [])])


def cmd_finals(a) -> None:
    imgs = images(Path(a.src))
    picks = yaml.safe_load(Path(a.picks).read_text()) or {}
    jobs = [(name, n) for name, nums in picks.items() for n in (nums if isinstance(nums, list) else [nums])]
    for i, (name, n) in enumerate(jobs, 1):
        recipe = HERE / "out" / "explore" / name / f"{int(n):02d}.params.yaml"
        if not recipe.exists():
            raise SystemExit(f"no recipe {recipe}: run `explore` for {name} first")
        # the name is an explore folder; its recipe records which photo it was made from
        src = Path(yaml.safe_load(recipe.read_text()).get("source", ""))
        src = src if src.is_absolute() else (HERE / src).resolve()
        img = src if src.exists() else imgs.get(name)
        if img is None:
            raise SystemExit(f"cannot find the source photo for {name!r} (recipe says {src})")
        dest = HERE / "out" / "final" / f"{name}_{int(n):02d}.png"
        if dest.exists() and not a.force:
            print(f"[{i}/{len(jobs)}] {dest.name}: exists, skipping (use --force)", flush=True)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"[{i}/{len(jobs)}] {dest.name}", flush=True)
        args = ["still", str(img), "--recipe", str(recipe), "--size", a.size, "--look", a.look,
                "--upscale", a.upscale, "-o", str(dest)]
        if a.text_zone != "same":
            args += ["--text-zone", a.text_zone]
        if not a.no_post:
            args += ["--post", "--post-backend", a.post_backend] + (["--fp32"] if a.fp32 else [])
        cli.main(args)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default=str(DEFAULT_SRC), help="folder of source images (default: decks/_media/ryan)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    e = sub.add_parser("explore", help="contact sheet of recipes for every image")
    e.add_argument("--skip", nargs="*", metavar="NAME", help="image names to leave out")
    e.add_argument("--look", default="slide", choices=["art", "slide", "flatten"], help="tone treatment in the sheets (default slide)")
    e.add_argument("--for", dest="purpose", default="slide", choices=["slide", "art"], help="slide (default) or art: different settings, see kaleido explore --help")
    e.add_argument("--text-zone", default="centre", help="quiet area for text in the sheets (default centre); the pattern is unchanged")
    e.add_argument("--area", help="force the calm zone: left | right | centre | box:x,y,w,h")
    e.add_argument("--count", type=int, default=12)
    e.add_argument("--only", nargs="*", metavar="PATTERN", help="only images whose name matches (e.g. 'experimance_*')")
    e.add_argument("--fresh", action="store_true", help="redraw recipes even where they exist (never do this for images with picks)")
    e.set_defaults(fn=cmd_explore)

    f = sub.add_parser("finals", help="render picked recipes at full quality")
    f.add_argument("picks", help="YAML: image name -> recipe number(s)")
    f.add_argument("--look", default="slide", choices=["art", "slide", "flatten"])
    f.add_argument("--size", default="1080p")
    f.add_argument("--text-zone", default="centre", help="quiet area for text (default centre); the pattern is unchanged. 'same' = the recipe's own zone")
    f.add_argument("--upscale", default="4x-UltraSharpV2", help="source upscale model (default 4x-UltraSharpV2)")
    f.add_argument("--post-backend", default="torch", choices=["torch", "vulkan"], help="vulkan: deblur on the GPU (much faster)")
    f.add_argument("--fp32", action="store_true", help="vulkan: full precision (default fp16)")
    f.add_argument("--no-post", action="store_true", help="skip the slow deblur pass")
    f.add_argument("--force", action="store_true", help="re-render finals that already exist")
    f.set_defaults(fn=cmd_finals)

    a = ap.parse_args()
    os.chdir(HERE)  # explore writes to out/ in the current folder and finals read it from here
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
