"""Build the kaleido Chataigne project over MCP, from gpu/spec.py, and save it.

    uv run python tools/chataigne_setup.py            # replaces the open project (it must be unsaved or saved)
    uv run python tools/chataigne_setup.py --keep     # do not start a new project first

Result: chataigne/kaleido.noisette (+ the two module scripts beside it), containing

  modules/kaleido OSC   two outputs: Vimix 127.0.0.1:7000 and kaleido-live 127.0.0.1:9000, so one
                        surface drives either host (both take /vimix/kaleido/uniform sf <name> <value>).
                        Script osc_warp.js: integrates warp_speed into warp_phase at 50 Hz, so the
                        warp never jumps when the speed changes (a shader cannot integrate; Vimix's
                        time*speed would jump).
  modules/controller    MIDI. Script midi_map.js: CC 21.. -> the variables, with each control's range
                        and curve (lin / log / step). Pick your device in the module; no learning.
  customVariables/kaleido   one Float per control, ranged; the on-screen surface (also in the dashboard)
  states/Live           one Mapping per control: variable -> Smooth (time constant from spec) -> OSC

Per live-kaleido.md §3: smoothing lives here, at Chataigne's 50 Hz mapping clock. Run kaleido-live
with --smooth 0 when Chataigne drives it, or it smooths twice. Rehearse with the MCP listener off.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tools"), str(ROOT / "skills" / "chataigne" / "scripts")]

from chataigne_mcp import Client  # noqa: E402
from gpu import gen_shader, spec  # noqa: E402

OUT_DIR = ROOT / "chataigne"
CC_START = 21
UPDATE_HZ = 50
VIMIX_PORT, LIVE_PORT = 7000, 9000
INTEGRATED = "warp.speed"  # sent as warp_phase by osc_warp.js, never directly


def cc_table() -> list[tuple[int, spec.Control]]:
    return [(CC_START + i, c) for i, c in enumerate(spec.CONTROLS)]


# A layout: (channel 1-16, or 0 for any; CC number; control; ring) for each control. ring True: the device
# shows the value on an LED ring and takes the value back (the APC40's knobs), so the script sends it
# whenever the variable changes from elsewhere and the knob never jumps. ring "rel": an endless encoder
# that sends steps (1-63 up, 65-127 down; the APC40's cue knob), so it never needs pickup.
APC40_FADERS = ["fold.n", "fold.soft", "warp.amp", "warp.speed", "wedge.scale", "core.radius", "safe.feather",
                "view.logzoom"]
APC40_TRACK_KNOBS = ["fold.rot", "fold.cy", "fold.cx", "warp.oct", "wedge.freq", "safe.wobble",
                     "safe.power"]  # knob 3, hub x, sits next to hub y. The crossfader is dead on our unit.
APC40_DEVICE_KNOBS = ["wedge.rot", "wedge.hue", "wedge.shift", "src.scale", "src.ox", "src.oy", "src.rot",
                      "warp.freq"]
APC40_SCENE_BUTTONS = "live.mix_shape"  # one button per mix style 0-5: scene launch 1-5, then stop all clips
APC40_STYLE_NOTES = [82, 83, 84, 85, 86, 81]
APC40_PORT = "APC40 mkII MIDI 1"  # the MIDI port name Chataigne matches on


def layouts() -> dict[str, list[tuple[int, int, spec.Control, bool]]]:
    B = spec.BY_NAME
    apc = [(ch + 1, 7, B[n], False) for ch, n in enumerate(APC40_FADERS)]  # track faders: CC 7, ch 1-8
    apc += [(1, 14, B["live.mix"], False)]  # master fader
    apc += [(1, 47, B["live.mix_key"], "rel")]  # cue level knob: relative (1-63 up, 65-127 down)
    apc += [(1, 48 + i, B[n], True) for i, n in enumerate(APC40_TRACK_KNOBS)]  # knobs above the grid
    apc += [(1, 16 + i, B[n], True) for i, n in enumerate(APC40_DEVICE_KNOBS)]  # device knobs, bank 1
    return {"generic": [(0, cc, c, False) for cc, c in cc_table()], "apc40": apc}


def buttons() -> dict[str, list[tuple[int, int, spec.Control, float]]]:
    """A layout's buttons: (channel 1-16, note, control, value). Pressing the button sets the control to
    the value, and the button is lit while the control holds that value (a radio group)."""
    c = spec.BY_NAME[APC40_SCENE_BUTTONS]
    assert len(APC40_STYLE_NOTES) <= int(c.hi) + 1  # style 6 (the zone) is keyboard-only
    return {"generic": [], "apc40": [(1, n, c, float(i)) for i, n in enumerate(APC40_STYLE_NOTES)]}


def apc40_place(glsl: str) -> str:
    """Where a control sits on the APC40 mkII, in words: "fader 1", "device knob 3", ..."""
    notes = [n for _, n, c, _ in buttons()["apc40"] if c.glsl == glsl]
    if notes:
        return "scene buttons 1–5 and stop all clips (style 6: key 6 only)"
    for ch, cc, c, _ in layouts()["apc40"]:
        if c.glsl == glsl:
            return {7: f"fader {ch}", 14: "master fader", 15: "crossfader", 47: "cue level knob"}.get(cc) or \
                (f"knob {cc - 47}" if cc >= 48 else f"device knob {cc - 15}")
    raise KeyError(glsl)


# Sent once whenever the layout is chosen: (channel, CC, value) for device setup. The APC40's ring style
# (CC 56-63 for the knobs above the grid, 24-31 for the device knobs; 0 off, 1 single, 2 volume, 3 pan)
# may reset at power-up, and with it off the rings stay dark however many values are sent.
SETUP = {"generic": [], "apc40": [(1, 56 + i, 2) for i in range(8)] + [(1, 24 + i, 2) for i in range(8)]}

LAYOUT_NAMES = {"generic": "Generic: CC 21-46, any channel", "apc40": "AKAI APC40 mkII (generic mode)"}


def midi_script(default: str = "generic") -> str:
    order = [default] + [k for k in LAYOUT_NAMES if k != default]
    options = ", ".join(f'"{LAYOUT_NAMES[k]}", "{k}"' for k in order)
    rows = []
    for name, table in layouts().items():
        rows.append(f'MAPS["{name}"] = [];')
        rows += [f'MAPS["{name}"][{ch * 128 + cc}] = ["{c.glsl}", {c.lo!r}, {c.hi!r}, "{c.curve}", {ch}, {cc}, {json.dumps(ring)}];'
                 for ch, cc, c, ring in table]
    for name, table in buttons().items():
        rows.append(f'BUTTONS["{name}"] = [];')
        rows += [f'BUTTONS["{name}"][{ch * 128 + n}] = ["{c.glsl}", {v!r}, {ch}, {n}];' for ch, n, c, v in table]
    rows += [f'SETUP["{name}"] = {[list(t) for t in SETUP[name]]};' for name in layouts()]
    rows = "\n".join(rows)
    return f"""// GENERATED by tools/chataigne_setup.py from gpu/spec.py: do not edit, re-run the generator.
// MIDI CC -> kaleido variables, no MIDI learn. Pick the layout in this script's parameters.
// curve: lin, log (sizes: equal ratios per step), step (integers).
// Pickup: after a preset or the on-screen surface moves a variable, its fader does nothing until it
// reaches the current value, so the picture never jumps. Knobs with LED rings are sent the value instead.
var layoutParam = script.addEnumParameter("Layout", "Which controller layout to use", {options});
var pickupParam = script.addBoolParameter("Pickup", "A control takes over only once it reaches the current value", true);
script.setUpdateRate(10);

var SETUP = {{}};  // layout -> [[channel, cc, value]...], sent when the layout is chosen (ring styles)
var BUTTONS = {{}};  // layout -> [channel*128 + note] -> [variable, value, channel, note]: radio buttons
var MAPS = {{}};  // layout -> [channel*128 + cc] -> [variable, min, max, curve, channel, cc, ring]; channel 0 = any
{rows}

var caught = [];  // key -> this control has reached the variable and now drives it
var last = [];    // key -> the value this control last asked for (for detecting a crossing)
var sent = [];    // key -> the value this control last set, or last showed on its ring
var lit = [];     // button key -> 1 if its light is on, 0 if off, as last sent
var shownLayout = "";
var wasConnected = false;  // resend everything when the device (re)connects: rings sent before are lost

function param(m) {{ return root.customVariables.kaleido.variables[m[0]][m[0]]; }}
function tol(m) {{ return 0.02 * (m[2] - m[1]); }}

function toValue(m, x) {{
    var t = x / 127.0;
    var v = m[1] + (m[2] - m[1]) * t;
    if (m[3] == "log" && m[1] > 0) v = m[1] * Math.pow(m[2] / m[1], t);
    if (m[3] == "step") v = Math.round(v);
    return v;
}}

function toMidi(m, v) {{
    var t = (v - m[1]) / (m[2] - m[1]);
    if (m[3] == "log" && m[1] > 0) t = Math.log(v / m[1]) / Math.log(m[2] / m[1]);
    return Math.max(0, Math.min(127, Math.round(t * 127)));
}}

function ccEvent(channel, number, value) {{
    var map = MAPS[layoutParam.get()];
    var key = channel * 128 + number;
    var m = map[key];
    if (!m) {{ key = number; m = map[key]; }}
    if (!m) return;
    var p = param(m);
    if (m[6] === "rel") {{  // endless encoder: one step is 1/127 of the range
        var step = value < 64 ? value : value - 128;
        sent[key] = Math.max(m[1], Math.min(m[2], p.get() + step * (m[2] - m[1]) / 127));
        p.set(sent[key]);
        return;
    }}
    var v = toValue(m, value);
    if (caught[key] && Math.abs(p.get() - sent[key]) > tol(m)) caught[key] = false;  // moved elsewhere
    if (pickupParam.get() && !caught[key]) {{
        var cur = p.get();
        var prev = last[key];
        last[key] = v;
        var crossed = prev != undefined && (prev - cur) * (v - cur) <= 0;
        if (Math.abs(v - cur) > tol(m) && !crossed) return;
    }}
    caught[key] = true;
    last[key] = v;
    sent[key] = v;
    p.set(v);
}}

// The APC40 in generic mode drives its own button lights (lit while held, off on release), so the
// lights are sent again after every release, or the release would turn the current style's light off.
function noteOffEvent(channel, pitch, velocity) {{ lit = []; }}

function noteOnEvent(channel, pitch, velocity) {{
    if (velocity == 0) {{ lit = []; return; }}  // some devices send a release as note on, velocity 0
    var map = BUTTONS[layoutParam.get()];
    var b = map[channel * 128 + pitch];
    if (!b) b = map[pitch];
    if (b) root.customVariables.kaleido.variables[b[0]][b[0]].set(b[1]);
}}

function update(dt) {{
    // rings: show a variable's value on its knob whenever something else changed it
    var lp = local.parameters;
    var conn = lp && lp.isConnected ? lp.isConnected.get() : true;
    if (conn && !wasConnected) shownLayout = "";
    wasConnected = conn;
    if (!conn) return;
    var name = layoutParam.get();
    var map = MAPS[name];
    var all = name != shownLayout;
    shownLayout = name;
    if (all) for (var i = 0; i < SETUP[name].length; i++) local.sendCC(SETUP[name][i][0], SETUP[name][i][1], SETUP[name][i][2]);
    for (var key = 0; key < map.length; key++) {{
        var m = map[key];
        if (!m || m[6] !== true) continue;
        var cur = param(m).get();
        if (!all && sent[key] != undefined && Math.abs(cur - sent[key]) <= tol(m) / 4) continue;
        local.sendCC(m[4], m[5], toMidi(m, cur));
        sent[key] = cur;
        last[key] = cur;
        caught[key] = true;  // the knob now holds the variable's value
    }}
    // buttons: light the one whose value the variable holds
    var bmap = BUTTONS[name];
    for (var key = 0; key < bmap.length; key++) {{
        var b = bmap[key];
        if (!b) continue;
        var on = Math.round(root.customVariables.kaleido.variables[b[0]][b[0]].get()) == b[1] ? 1 : 0;
        if (!all && lit[key] === on) continue;
        local.sendNoteOn(b[2], b[3], on);
        lit[key] = on;
    }}
}}
"""


def osc_script(tau: float) -> str:
    return f"""// GENERATED by tools/chataigne_setup.py: do not edit, re-run the generator.
// warp_speed is a rate; the shader needs a position. Integrate it here and send warp_phase, so a speed
// change bends the motion instead of jumping it (Vimix's own time*speed would jump by t*dspeed).
var phase = 0.0;
var speed = 0.0;
var sent = -1.0;
script.setUpdateRate({UPDATE_HZ});

function update(dt) {{
    if (dt > 1.0 / 30.0) dt = 1.0 / 30.0;  // a stall must not jolt the noise (design §8)
    var target = root.customVariables.kaleido.variables.warp_speed.warp_speed.get();
    speed += (target - speed) * (1.0 - Math.exp(-dt / {tau}));
    phase += speed * dt;
    if (Math.abs(phase - sent) > 1e-5) {{
        local.send("/vimix/kaleido/uniform", "warp_phase", phase);
        sent = phase;
    }}
}}
"""


class Builder:
    def __init__(self, c: Client, verbose: bool = False):
        self.c = c
        self.verbose = verbose

    def log(self, msg: str) -> None:
        if self.verbose:
            print("  ..", msg, flush=True)

    def rev(self, h: str) -> int:
        return self.c.call("organic_inspect", {"handle": h})["revision"]

    def child(self, h: str, path: str) -> str:
        return self.c.call("organic_inspect", {"handle": h, "path": path})["handle"]

    def create(self, manager: str, type_: str, name: str | None = None) -> dict:
        self.log(f"create {type_!r} {name or ''}")
        args = {"handle": manager, "revision": self.rev(manager), "type": type_}
        if name:
            args["name"] = name
        return self.c.call("organic_create", args)

    def set(self, h: str, value, path: str | None = None):
        if path:
            h = self.child(h, path)
        return self.c.call("organic_set_value", {"handle": h, "revision": self.rev(h), "value": value})

    def configure(self, h: str, data: dict):
        self.log("configure")
        return self.c.call("chataigne_configure", {"handle": h, "revision": self.rev(h), "data": data})


def build(keep: bool = False, verbose: bool = False, layout: str = "apc40") -> Path:
    c = Client()
    b = Builder(c, verbose)
    if not keep:
        c.call("chataigne_new", {"discardChanges": True})
    p = c.call("chataigne_project")
    OUT_DIR.mkdir(exist_ok=True)

    # --- modules
    osc = b.create(p["modules"], "OSC", "kaleido OSC")["handle"]
    midi = b.create(p["modules"], "MIDI", "controller")["handle"]
    if layout == "apc40":  # select it by name (IDs are per machine); a two-item value, or Chataigne crashes
        b.configure(midi, {"params": {"parameters": [{"controlAddress": "/devices", "value": ["", ""],
                                                      "inputName": APC40_PORT, "outputName": APC40_PORT}]}})
    b.set(osc, 12010, "parameters/oscInput/localPort")  # off Chataigne's default, in case another runs
    outs = b.child(osc, "parameters/oscOutputs")
    for name, port in (("Vimix", VIMIX_PORT), ("kaleido-live", LIVE_PORT)):
        o = b.create(outs, "", name)["handle"]
        b.set(o, port, "remotePort")  # host: "Local" is on, so it is 127.0.0.1 (and not writable)
    print("modules: kaleido OSC (->:7000 Vimix, ->:9000 kaleido-live), controller (MIDI)")

    # --- variables: the surface
    group = b.create(p["variables"], "", "kaleido")["handle"]
    var_mgr = b.child(group, "variables")
    defaults = gen_shader.control_defaults(gen_shader.build_params())
    for ctl in spec.CONTROLS:
        item = b.create(var_mgr, "Float Parameter", ctl.glsl)["handle"]
        param = b.child(item, ctl.glsl)
        c.call("organic_set_range", {"handle": param, "revision": b.rev(param), "minimum": ctl.lo, "maximum": ctl.hi})
        b.set(param, min(max(defaults[ctl.glsl], ctl.lo), ctl.hi))
    print(f"variables: {len(spec.CONTROLS)} in /customVariables/kaleido")

    # --- mappings: variable -> smooth -> OSC
    state = b.create(p["states"], "", "Live")["handle"]
    procs = b.child(state, "processors")
    for ctl in spec.CONTROLS:
        if ctl.name == INTEGRATED:
            continue
        m = b.create(procs, "Mapping", ctl.glsl)["handle"]
        inp = b.create(b.child(m, "inputs"), "Input Value")["handle"]
        r = b.set(inp, f"/customVariables/kaleido/variables/{ctl.glsl}/{ctl.glsl}", "inputValue")
        assert r.get("targetResolved"), f"input target did not resolve for {ctl.glsl}"
        if ctl.smooth > 0 and ctl.curve != "step":
            f = b.create(b.child(m, "filters"), "Smooth")["handle"]
            b.set(f, round(math.exp(-1.0 / (UPDATE_HZ * ctl.smooth)), 4), "filterParams/smoothing")
        out = b.create(b.child(m, "outputs"), "")["handle"]
        b.log("set_command")
        c.call("chataigne_set_command", {"handle": out, "revision": b.rev(out), "module": osc, "menuPath": "", "type": "Custom Message"})
        b.configure(b.child(out, "command"), {
            "parameters": [{"value": "/vimix/kaleido/uniform", "controlAddress": "/address"}],
            "argManager": {"items": [
                {"niceName": "name", "type": "String", "param": {"value": ctl.glsl}},
                {"niceName": "value", "type": "Float", "param": {"value": 0.0}, "paramLink": {"linkType": 1, "mappingValueIndex": 0}},
            ]},
        })
    print(f"mappings: {len(spec.CONTROLS) - 1} in /states/live (+ warp_speed integrated by script)")

    # --- scripts: save first, so their paths are stored relative to the project file
    target = OUT_DIR / "kaleido.noisette"
    c.call("chataigne_save", {"path": str(target)})
    for module, fname, source in ((midi, "midi_map.js", midi_script(layout)),
                                  (osc, "osc_warp.js", osc_script(spec.BY_NAME[INTEGRATED].smooth))):
        path = OUT_DIR / fname
        path.write_text(source.replace("\n", "\r\n"), newline="")  # CRLF, as Chataigne saves it
        s = b.create(b.child(module, "scripts"), "", fname[:-3])["handle"]
        b.set(s, str(path), "filePath")
        b.log(f"script_write {fname}")
        c.call("chataigne_script_write", {"handle": s, "source": source})
    print("scripts: midi_map.js (CC -> variables), osc_warp.js (warp_speed -> warp_phase)")

    c.call("chataigne_save", {"path": str(target)})
    diag = c.call("chataigne_diagnostics", {})
    print(f"saved {target}")
    print("diagnostics:", json.dumps(diag)[:1500])
    return target


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep", action="store_true", help="add to the open project instead of starting a new one")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--layout", choices=sorted(LAYOUT_NAMES), default="apc40", help="the controller layout selected at first")
    ap.add_argument("--print-scripts", action="store_true", help="print the generated scripts and exit")
    a = ap.parse_args()
    if a.print_scripts:
        print(midi_script(a.layout))
        print(osc_script(spec.BY_NAME[INTEGRATED].smooth))
        return
    build(a.keep, a.verbose, a.layout)


if __name__ == "__main__":
    main()
