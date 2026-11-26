"""The generated Chataigne MIDI script: every layout covers every control once, and the pickup and ring
logic behave (run under node with Chataigne's objects mocked; skipped without node)."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "tools")]

from chataigne_setup import LAYOUT_NAMES, buttons, layouts, midi_script  # noqa: E402
from gpu import spec  # noqa: E402


@pytest.mark.parametrize("name", sorted(LAYOUT_NAMES))
def test_layout_covers_every_control_once(name):
    table, btns = layouts()[name], buttons()[name]
    covered = [c.glsl for _, _, c, _ in table] + sorted({c.glsl for _, _, c, _ in btns})
    assert sorted(covered) == sorted(c.glsl for c in spec.CONTROLS)
    for t in (table, btns):
        keys = [ch * 128 + n for ch, n, _, _ in t]
        assert len(set(keys)) == len(keys)


MOCK = r"""
var vars = {}, sentCC = [], enums = {}, bools = {};
var script = {
  addEnumParameter: function(n, d) { var v = arguments[3]; var p = {get: function() { return p.v; }, v: v}; enums[n] = p; return p; },
  addBoolParameter: function(n, d, v) { var p = {get: function() { return p.v; }, v: v}; bools[n] = p; return p; },
  setUpdateRate: function() {}
};
var sentNotes = [];
var local = { sendCC: function(ch, cc, v) { sentCC.push([ch, cc, v]); },
              sendNoteOn: function(ch, n, v) { sentNotes.push([ch, n, v]); } };
function V(x) { var p = {v: x, get: function() { return p.v; }, set: function(y) { p.v = y; }}; return p; }
var root = { customVariables: { kaleido: { variables: new Proxy({}, { get: function(t, k) {
  if (!(k in vars)) vars[k] = V(0); var o = {}; o[k] = vars[k]; return o; } }) } } };
"""

STEPS = r"""
var out = {};
function v(n) { return Math.round(vars[n].v * 1000) / 1000; }
// generic layout: CC 21 = fold_n 2..12; the variable starts at 6
vars.fold_n = V(6);
ccEvent(1, 21, 0);   out.far = v("fold_n");          // far from 6: ignored (pickup)
ccEvent(1, 21, 30);  out.below = v("fold_n");        // still below: ignored
ccEvent(1, 21, 60);  out.crossed = v("fold_n");      // crossed 6 (51): takes over at 60
ccEvent(1, 21, 0);   out.caught = v("fold_n");       // now follows
vars.fold_n.v = 10;                                  // a preset moves it
ccEvent(1, 21, 5);   out.after_preset = v("fold_n"); // ignored again until picked up
// apc40: fader 1 = channel 1 CC 7; fader 2 = channel 2 CC 7 (fold_soft)
enums["Layout"].v = "apc40";
vars.fold_soft = V(0.0);
ccEvent(2, 7, 0);    out.fader2 = v("fold_soft");
ccEvent(2, 7, 127);  out.fader2_up = v("fold_soft");
ccEvent(3, 7, 127);  out.warp_amp = v("warp_amp");   // starts 0, so 127 is far: ignored
ccEvent(9, 7, 127);  out.unmapped = "ok";
// rings: first update after the layout change sends every ring knob
vars.fold_rot = V(90);
update(0.1);
function isStyle(s) { return (s[1] >= 56 && s[1] <= 63) || (s[1] >= 24 && s[1] <= 31); }
out.styles = sentCC.filter(isStyle).length;
out.rings = sentCC.filter(function(s) { return !isStyle(s); }).length;
out.fold_rot_ring = sentCC.filter(function(s) { return s[0] == 1 && s[1] == 48; })[0][2];
sentCC = [];
update(0.1); out.quiet = sentCC.length;              // nothing changed: nothing sent
ccEvent(1, 48, 100); update(0.1); out.own = sentCC.length;  // the knob itself: no echo
vars.fold_rot.v = -180; update(0.1); out.external = JSON.stringify(sentCC);
// unplug and replug: nothing is sent while disconnected, everything again on reconnect
local.parameters = { isConnected: { v: false, get: function() { return this.v; } } };
sentCC = []; update(0.1); out.offline = sentCC.length;
local.parameters.isConnected.v = true; update(0.1); out.reconnect = sentCC.length;
// apc40 scene buttons: radio group for mix_shape, lights follow the variable
vars.mix_shape = V(0); local.parameters.isConnected.v = false; update(0.1);
local.parameters.isConnected.v = true;   // a reconnect sends every light
sentNotes = []; update(0.1); out.lights_all = JSON.stringify(sentNotes);
noteOnEvent(1, 84, 127); out.shape = v("mix_shape");
noteOnEvent(1, 85, 0); out.shape_release = v("mix_shape");   // velocity 0 is a release: ignored
sentNotes = []; update(0.1); out.lights_change = JSON.stringify(sentNotes);
sentNotes = []; update(0.1); out.lights_quiet = sentNotes.length;
noteOffEvent(1, 84, 0); sentNotes = []; update(0.1); out.lights_release = JSON.stringify(sentNotes);
// cue knob (CC 47, relative) on mix_key 0..0.5: +3 steps, then -1 step, clamped at the bottom
vars.mix_key = V(0.1);
ccEvent(1, 47, 3); out.rel_up = v("mix_key");
ccEvent(1, 47, 127); out.rel_down = v("mix_key");
ccEvent(1, 47, 100); out.rel_floor = v("mix_key");
console.log(JSON.stringify(out));
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_pickup_and_rings(tmp_path):
    js = tmp_path / "t.js"
    js.write_text(MOCK + midi_script("generic") + STEPS)
    out = json.loads(subprocess.run(["node", str(js)], capture_output=True, text=True, check=True).stdout)
    assert out["far"] == 6 and out["below"] == 6
    assert out["crossed"] == pytest.approx(2 + 10 * 60 / 127, abs=1e-3)
    assert out["caught"] == 2
    assert out["after_preset"] == 10
    assert out["fader2"] == 0 and out["fader2_up"] == 0.9
    assert out["warp_amp"] == 0
    assert out["rings"] == len(spec.CONTROLS) - 11  # 15 knobs; the 9 faders, the cue knob and the mix-style buttons have none
    assert out["styles"] == 16  # ring style for every knob, sent with the first update
    assert out["fold_rot_ring"] == round((90 + 180) / 360 * 127)
    assert out["quiet"] == 0 and out["own"] == 0
    assert json.loads(out["external"]) == [[1, 48, 0]]
    assert json.loads(out["lights_all"]) == [[1, 81, 0], [1, 82, 1], [1, 83, 0], [1, 84, 0], [1, 85, 0], [1, 86, 0]]
    assert out["shape"] == 2 and out["shape_release"] == 2
    assert json.loads(out["lights_change"]) == [[1, 81, 0], [1, 82, 0], [1, 83, 0], [1, 84, 1], [1, 85, 0], [1, 86, 0]]  # after a release: all
    assert out["lights_quiet"] == 0
    assert json.loads(out["lights_release"]) == [[1, 81, 0], [1, 82, 0], [1, 83, 0], [1, 84, 1], [1, 85, 0], [1, 86, 0]]
    assert out["rel_up"] == round(0.1 + 3 * 0.5 / 127, 3) and out["rel_down"] == round(0.1 + 2 * 0.5 / 127, 3)
    assert out["rel_floor"] == 0
    assert out["offline"] == 0 and out["reconnect"] == 16 + out["rings"]
