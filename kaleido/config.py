"""Per-folder / per-image-group settings, from a `kaleido.yaml` file.

Looked for in the tool's own folder (global defaults), then in the image's folder (which adds to or
overrides it); `--config FILE` uses just that file. Shape:

    groups:
      - match: ["experimance_*"]          # file-name patterns (case-insensitive); omit for every image
        art:                              # sections: all, art, slide
          sample: {warp.amp: [0.03, 0.12]}  # narrow the random draw of a setting (low, high)
          params: {warp.freq: 0.8}          # or fix a setting outright

`explore` applies this to the settings it draws. A recipe already saved on disk, `--recipe` and `--set`
always win, so a config never changes the settings behind a pick.
"""

from __future__ import annotations

import random
from fnmatch import fnmatch
from pathlib import Path

import yaml

from . import params as pm

NAME = "kaleido.yaml"
HERE = Path(__file__).resolve().parent.parent


def files_for(image: str | Path, explicit: str | None = None) -> list[Path]:
    if explicit:
        return [Path(explicit)]
    found = [HERE / NAME, Path(image).resolve().parent / NAME]
    return [f for i, f in enumerate(found) if f.exists() and f not in found[:i]]


def settings_for(image: str | Path, purpose: str, explicit: str | None = None) -> dict:
    """The merged {'params': {...}, 'sample': {...}} that apply to this image for 'art' or 'slide'."""
    out: dict = {"params": {}, "sample": {}}
    name = Path(image).name.lower()
    for f in files_for(image, explicit):
        for g in (yaml.safe_load(f.read_text()) or {}).get("groups", []):
            if not any(fnmatch(name, str(pat).lower()) for pat in g.get("match", ["*"])):
                continue
            for section in ("all", purpose):
                s = g.get(section) or {}
                out["params"].update(s.get("params") or {})
                out["sample"].update(s.get("sample") or {})
    return out


def apply(p: dict, seed: int, cfg: dict) -> None:
    """Narrow drawn settings to their configured ranges, then fix the configured ones. In place."""
    for key, (lo, hi) in cfg["sample"].items():
        r = random.Random(f"{seed}:{key}").random()  # its own stream, so other draws are undisturbed
        pm.set_path(p, key, round(lo + (hi - lo) * r, 3))
    for key, value in cfg["params"].items():
        pm.set_path(p, key, value)
