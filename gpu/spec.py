"""Which parameters are live controls, their ranges, and the live-only extras.

kaleido/params.py stays the single source of truth for names and defaults; this module only says
what gets a knob. gen_shader.py turns it into the GLSL declaration block, gen_chataigne.py into the
controller mapping, and the hosts read it to know what they may set. docs/live/live-kaleido.md §9.
"""

from __future__ import annotations

from dataclasses import dataclass

from kaleido import params as pm


@dataclass(frozen=True)
class Control:
    name: str            # dotted kaleido name ("fold.n") or a live-only name ("live.mix")
    lo: float
    hi: float
    curve: str = "lin"   # lin | log (a size: map the knob exponentially) | step (snap to integers)
    smooth: float = 0.15 # suggested smoothing time constant in seconds (0 = none: buttons, steps)
    note: str = ""

    @property
    def glsl(self) -> str:
        return glsl_name(self.name)


# Groups A-D are the 18 of live-kaleido.md §9 (ranges from E §10.1). E and F are the live extras:
# the original-vs-fold mix, and framing (the 7-bit-unsafe ones, so smoothed hardest).
GROUPS: dict[str, list[Control]] = {
    "A_fold": [
        Control("fold.n", 2.0, 12.0, "lin", 1.5, "strobes when dragged fast: ramp it, or snap to integers"),
        Control("fold.rot", -180.0, 180.0, "lin", 0.25, "1 MIDI step = 66 px: smooth hard or use 14-bit"),
        Control("fold.soft", 0.0, 0.9),
    ],
    "B_warp": [
        Control("warp.amp", 0.0, 3.0),
        Control("warp.freq", 0.3, 4.0, "log"),
        Control("warp.speed", 0.0, 1.0, "lin", 0.5, "in noise units per second"),
        Control("warp.oct", 1.0, 4.0),
    ],
    "C_drift": [
        Control("wedge.rot", 0.0, 12.0),
        Control("wedge.scale", 0.0, 0.2),
        Control("wedge.hue", 0.0, 30.0),
        Control("wedge.shift", 0.0, 0.3),
        Control("wedge.freq", 0.1, 3.0, "log"),
    ],
    "D_calm": [
        Control("safe.wobble", 0.0, 0.4),
        Control("safe.feather", 0.05, 0.8),
        Control("safe.power", 2.0, 8.0, "log"),
        Control("core.radius", 0.0, 0.3),
    ],
    "E_mix": [
        Control("live.mix", 0.0, 1.0, "lin", 0.1, "1 = all fold, 0 = the untouched input"),
        Control("live.mix_shape", 0.0, 6.0, "step", 0.0, "0 flat, 1 screen, 2 bloom from hub, 3 wipe, 4 luma key (the input's dark parts show the fold), 5 lighten (per-channel max, as Vimix), 6 zone keeps the input"),
        Control("live.mix_key", 0.0, 0.5, "lin", 0.1, "mix_shape 4: the input's luma below which it is see-through"),
    ],
    "F_frame": [
        Control("view.logzoom", -1.5, 2.0, "lin", 0.3),
        Control("src.scale", 0.25, 3.0, "log", 0.3),
        Control("src.ox", -1.0, 1.0, "lin", 0.3),
        Control("src.oy", -1.0, 1.0, "lin", 0.3),
        Control("src.rot", -180.0, 180.0, "lin", 0.3),
        Control("fold.cx", -1.0, 1.0, "lin", 0.3, "hub position (frame heights)"),
        Control("fold.cy", -0.6, 0.6, "lin", 0.3),
    ],
}

CONTROLS: list[Control] = [c for g in GROUPS.values() for c in g]
BY_NAME = {c.name: c for c in CONTROLS}

# Live-only parameters: not in params.NAMES, with their neutral values.
LIVE_DEFAULTS = {
    "live.mix": 1.0,        # fold weight
    "live.mix_shape": 0.0,
    "live.mix_key": 0.13,
    "live.time_scale": 1.0, # multiplies the host clock (0 freezes the zone wobble and the warp)
    "warp.phase": 0.0,      # added to time*warp.speed; a host that integrates speed itself drives this
}

# Live names that read better in GLSL than their dotted form
GLSL_ALIASES = {"live.mix": "fold_mix", "live.mix_shape": "mix_shape", "live.mix_key": "mix_key", "live.time_scale": "time_scale"}

# Values resolve() derives from others; never a control (live-kaleido.md §9 "never expose").
DERIVED = {"safe.cx", "safe.cy", "safe.hw", "safe.hh", "safe.tcx", "safe.tcy", "safe.thw", "safe.thh",
           "safe.on", "safe.ton", "fold.seam", "fold.mode", "calm.zoom", "time"}

# Scalar float parameters the shader reads, beyond NAMES: the per-pixel grade and the AA setting.
EXTRA_FLOATS = ["render.sharp", "grade.exposure", "grade.desat", "grade.edge_sat", "grade.vignette"]


def glsl_name(name: str) -> str:
    return GLSL_ALIASES.get(name, name.replace(".", "_"))


BY_GLSL = {c.glsl: c for c in CONTROLS}  # by the shader uniform name, e.g. "fold_cx"


def float_params() -> list[str]:
    """Every scalar the shader declares, uniform or const, in a stable order."""
    names = [n for n in pm.NAMES if n not in DERIVED] + EXTRA_FLOATS + list(LIVE_DEFAULTS)
    return names
