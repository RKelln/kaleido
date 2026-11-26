"""`kaleido explore`: a numbered contact sheet of varied settings for ONE image.

Each cell is a full recipe (saved as NN.params.yaml next to the sheet), so a pick can be rendered
at full quality with:  kaleido still IMAGE --recipe DIR/NN.params.yaml --upscale ... --post
Recipes that already exist in the output folder are reused, so a sheet never changes the settings behind a pick (--fresh redraws them). The ranges lean towards showing MORE of the original (larger src.scale, fewer wedges), since the
default look was too zoomed in. Settings depend only on the cell number and --seed, so a sheet
can be reproduced.
"""

from __future__ import annotations

import random
import sys
import re
import shutil
from pathlib import Path

import cv2
import numpy as np
import yaml

from . import config as kconfig
from . import params as pm
from .grade import save

def compose_sheet(tiles: list, cols: int, pad: int = 0) -> np.ndarray:
    """Grid of equally sized tiles with black padding between them and round the outside."""
    tiles = list(tiles)
    while len(tiles) % cols:
        tiles.append(np.zeros_like(tiles[0]))
    h, w = tiles[0].shape[:2]
    rows = len(tiles) // cols
    sheet = np.zeros((rows * h + (rows + 1) * pad, cols * w + (cols + 1) * pad, 3), np.uint8)
    for i, t in enumerate(tiles):
        r, c = divmod(i, cols)
        y, x = pad + r * (h + pad), pad + c * (w + pad)
        sheet[y:y + h, x:x + w] = t
    return sheet


def cell_size(args, cols: int) -> tuple[int, int]:
    """Cell size: --cell WxH if given, else whatever makes the whole sheet --width wide (16:9 cells)."""
    if args.cell:
        w, h = args.cell.lower().split("x")
        return int(w), int(h)
    w = (args.width - (cols + 1) * args.pad) // cols
    return w, round(w * 9 / 16)


def slug(stem: str) -> str:
    """Short unique file-name stem: 02923-171863666-photograph of ... -> ink_02923_3666."""
    m = re.match(r"(\d{5})-(\d+)-photograph", stem)
    if m:
        return f"ink_{m.group(1)}_{m.group(2)[-4:]}"
    return re.sub(r"[^A-Za-z0-9]+", "_", stem).strip("_")[:40]


PRESETS = ["calm", "frost", "frame", "petals"]


# Cells whose original settings were hardly ever picked (cell 12: 0 of 20 images; 5 and 8: 1 each, both
# the most zoomed-out). They are redrawn from the ranges of the settings that WERE picked.
REPLACED = {5, 8, 12}


def sample_liked(i: int, base_seed: int, area: str | None = None) -> tuple[dict, int, str]:
    """Settings drawn near what got picked: mostly frost, scale about 0.9-1.25, plenty of wedge shift."""
    rng = random.Random(base_seed * 1000 + i + 500)
    preset = rng.choices(["frost", "petals", "calm"], [5, 2, 1])[0]
    p = pm.load_preset(preset)
    p["safe"]["area"] = rng.choice(["left", "right"])
    if area:
        p["safe"]["area"] = area
    p["fold"]["n"] = rng.choice([3, 4, 5, 6, 7, 8])
    p["fold"]["rot"] = round(rng.uniform(0, 360), 1)
    p["src"]["scale"] = round(rng.uniform(0.9, 1.25), 3)
    p["src"]["ox"] = round(rng.uniform(0.08, 0.22), 3)
    p["src"]["oy"] = round(rng.uniform(-0.12, 0.12), 3)
    p["src"]["rot"] = round(rng.uniform(0, 360), 1)
    p["warp"]["amp"] = round(rng.uniform(0.2, 0.4), 3)
    p["warp"]["freq"] = round(rng.uniform(0.8, 1.2), 2)
    p["wedge"]["shift"] = round(rng.uniform(0.07, 0.12), 3)
    p["wedge"]["rot"] = round(rng.uniform(2, 6), 1)
    return p, base_seed * 1000 + i, preset


def sample_art(i: int, base_seed: int, area: str | None = None) -> tuple[dict, int, str]:
    """Settings for art / VJ visuals: no text zone, no frame mode, and the whole range of zoom and
    wedge counts (the slide picks favoured a calm middle and a wide view, which art does not need)."""
    rng = random.Random(base_seed * 1000 + i + 900)
    preset = rng.choice(["frost", "frost", "petals", "calm"])
    p = pm.load_preset(preset)
    p["safe"]["area"] = area or "none"
    p["fold"]["n"] = rng.choice([3, 4, 5, 6, 7, 8, 9, 6.5, 7.5])
    p["fold"]["rot"] = round(rng.uniform(0, 360), 1)
    p["src"]["scale"] = round(rng.uniform(0.35, 1.4), 3)
    p["src"]["ox"] = round(rng.uniform(0.0, 0.35), 3)
    p["src"]["oy"] = round(rng.uniform(-0.15, 0.15), 3)
    p["src"]["rot"] = round(rng.uniform(0, 360), 1)
    p["warp"]["amp"] = round(rng.uniform(0.1, 0.5), 3)
    p["warp"]["freq"] = round(rng.uniform(0.7, 1.4), 2)
    p["wedge"]["shift"] = round(rng.uniform(0.03, 0.12), 3)
    p["wedge"]["rot"] = round(rng.uniform(2, 8), 1)
    return p, base_seed * 1000 + i, preset


def sample(i: int, base_seed: int, wide: bool = True, area: str | None = None) -> tuple[dict, int, str]:
    if i in REPLACED and wide:
        return sample_liked(i, base_seed, area)
    rng = random.Random(base_seed * 1000 + i)
    preset = PRESETS[(i + rng.randrange(4)) % 4]
    if area == "none" and preset == "frame":
        preset = "calm"  # frame mode needs a zone to wrap around
    p = pm.load_preset(preset)
    p["safe"]["area"] = rng.choice(["left", "right"])
    if area:  # chosen after the draw above, so the other settings for cell i stay the same
        p["safe"]["area"] = area
    p["fold"]["n"] = rng.choice([3, 4, 4, 5, 5, 6, 7])
    p["fold"]["rot"] = round(rng.uniform(0, 360), 1)
    p["src"]["scale"] = round(rng.uniform(0.8, 1.4) if wide else rng.uniform(0.4, 0.7), 3)
    p["src"]["ox"] = round(rng.uniform(0.0, 0.3), 3)
    p["src"]["oy"] = round(rng.uniform(-0.15, 0.15), 3)
    p["src"]["rot"] = round(rng.uniform(0, 360), 1)
    p["warp"]["amp"] = round(rng.uniform(0.1, 0.45), 3)
    p["warp"]["freq"] = round(rng.uniform(0.8, 1.3), 2)
    p["wedge"]["shift"] = round(rng.uniform(0.03, 0.12), 3)
    p["wedge"]["rot"] = round(rng.uniform(2, 6), 1)
    if preset == "frame":
        p["calm"]["zoom"] = round(rng.uniform(0.4, 0.75), 2)
    return p, base_seed * 1000 + i, preset


def run(args, pyr, render_one, apply_look) -> None:
    art = args.purpose == "art"
    cfg = kconfig.settings_for(args.image, args.purpose, args.config)
    name = slug(Path(args.image).stem)
    out = Path(args.output or f"out/{'explore_art' if art else 'explore'}/{name}")
    out.mkdir(parents=True, exist_ok=True)
    cols = args.cols or 4
    cw, ch = cell_size(args, cols)
    fs = cw / 640
    base = 1 if args.seed is None else args.seed
    tiles = []
    if any((out / f"{i:02d}.params.yaml").exists() for i in range(1, args.count + 1)) and not args.fresh:
        print("note: saved recipes in this folder are reused as they are, so --seed, --tight and --area do not change them "
              "(use --fresh to redraw; a forced --area only changes this sheet, pass --safe-area to `still` to match it)", file=sys.stderr)
    for i in range(1, args.count + 1):
        recipe_file = out / f"{i:02d}.params.yaml"
        if recipe_file.exists() and not args.fresh:
            # a recipe on disk always wins, so sheets stay stable and picks never change under you
            rec = yaml.safe_load(recipe_file.read_text())
            p, seed = rec["params"], rec["seed"]
            preset = "frame" if p["fold"]["mode"] == "frame" else {0.2: "frost", 0.4: "petals", 0.3: "calm"}.get(p["fold"]["soft"], "calm")
            if args.area:
                p["safe"]["area"] = args.area
        else:
            p, seed, preset = sample_art(i, base, args.area) if art else sample(i, base, not args.tight, args.area)
            kconfig.apply(p, seed, cfg)
        if args.text_zone:
            p["safe"]["tone_area"] = args.text_zone
        apply_look(p, args.look)
        img, report, _ = render_one(pyr, p, seed, cw, ch, args.t, args.target_contrast, args.text, args)
        if not recipe_file.exists() or args.fresh:
            recipe = {"source": str(args.image), "seed": seed, "params": p}
            recipe_file.write_text(yaml.safe_dump(recipe, sort_keys=False))
        img = np.ascontiguousarray(img)
        label = f"{i:02d} {preset} n={p['fold']['n']} scale={p['src']['scale']}"
        cv2.rectangle(img, (0, ch - round(28 * fs)), (cw, ch), (32, 32, 32), -1)  # dark grey, so the cell edge shows against black padding
        cv2.putText(img, label, (round(8 * fs), ch - round(9 * fs)), cv2.FONT_HERSHEY_SIMPLEX, 0.55 * fs, (255, 255, 255), max(1, round(fs)), cv2.LINE_AA)
        tiles.append(img)
        print(f"[{i}/{args.count}] {label}", flush=True)
    suffix = "_art" if art else ""
    suffix += f"_{args.area.replace(':', '').replace(',', '-')}" if args.area else ""  # a forced zone gets its own file name
    sheet = out / f"{name}{suffix}_contact.png"  # the image name is in the file name, so sheets from different images never clash
    save(str(sheet), compose_sheet(tiles, cols, args.pad))
    all_dir = Path("out/explore_art/_sheets" if art else "out/explore/_sheets")
    all_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(sheet, all_dir / sheet.name)
    print(f"{sheet}  (copy in {all_dir}/)")
    print(f"pick one, then: kaleido still {args.image!r} --recipe {out}/NN.params.yaml --upscale 4x-UltraSharpV2 --post")
