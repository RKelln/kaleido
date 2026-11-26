---
name: chataigne
description: Drive Chataigne (Ben Kuperberg's show-control app) over its built-in MCP server. Use it to build or edit a project (.noisette): modules, custom variables, states and mappings, module scripts; to inspect or set values live; and to run Chataigne headless, without a window. Covers connecting, the browse, inspect and edit workflow, choosing MIDI devices, Chataigne's JavaScript module API, and the calls that crash it.
license: MIT
compatibility: Chataigne 1.10.5 or newer, with the MCP server on (added to juce_organicui on 2026-10-13; tested on 1.10.5b14 under Linux). Older releases have no MCP server. Upstream has not documented the server yet, so its tools may change between versions. Python 3.8+ for the scripts, standard library only. Any agent that can run shell commands can use it; no MCP client is needed.
---

# Chataigne over MCP

Chataigne includes an MCP server, through its "organic" UI framework. It exposes the open project as
a tree of objects that you can browse, inspect and edit, plus a few project-level tools. The scripts
in `scripts/` talk to it over plain HTTP. If your harness can register MCP servers you can do that
instead; the gotchas below apply either way.

## 1. Setup (once per machine)

1. In Chataigne's settings, turn the **MCP** server on. The default port is 42002 on 127.0.0.1. The
   setting is saved in `~/.Chataigne/Chataigne.settings` (in the `globalSettings` JSON, under `mcp`:
   `/enabled` and `/port`).
2. Add an MCP client there and choose its access level: Inspect, Control, Edit or Full. Writing or
   running scripts also needs **Advanced**. Copy the client's token. Chataigne keeps only a digest of
   it, in `~/.config/Chataigne/MCP/clients.json`, so you can't get the token back later.
3. Store the token where the scripts look for it: `$CHATAIGNE_MCP_TOKEN`, or the file
   `~/.config/chataigne-mcp-token` (chmod 600). **Never print the token or put it in a log, commit or
   message.** The scripts read it and never echo it.
4. Check: `python3 scripts/chataigne_mcp.py ping && python3 scripts/chataigne_mcp.py tools`

Environment variables: `CHATAIGNE_MCP_URL` (default `http://127.0.0.1:42002/mcp`), `CHATAIGNE_MCP_TOKEN`,
`CHATAIGNE_MCP_CLIENT` (the client name sent to the server), `CHATAIGNE_BIN`.

## 2. Running Chataigne

- **With its window:** start it normally; MCP works while the window is open.
- **Headless:** `python3 scripts/chataigne_headless.py start path/to/project.noisette`, then `status`
  and `stop`. This runs `Chataigne -headless` without DISPLAY or WAYLAND_DISPLAY, so there is no
  window and no OpenGL context. MCP, OSC and the scripts all work. Use headless for automated or
  agent-driven work and on machines where the window is slow.
  - A `.noisette` path passed on the command line is **ignored** in headless mode, so the launcher
    opens the project over MCP (`chataigne_open`) instead.
  - **Only one copy runs at a time.** A second launch passes its command line to the running copy and
    exits, unless "allow multiple instances" is on (`startupAndUpdate` → `/allowMultipleInstances`). To
    test against a scratch copy, run it with `HOME=<tmpdir>`, a settings file there that turns on
    multiple instances, and a different MCP port. The token must still be valid for that copy.
  - Headless has no window, so **anything that needs a dialog** has to be done in the window once and
    saved into the project. MIDI devices can be set over MCP; see the gotchas below.
- Chataigne **rewrites `~/.Chataigne/Chataigne.settings` from memory when it quits**, so edit that
  file only while Chataigne is closed.

## 3. Using the MCP tools

Start each session by reading the server's own guide, `python3 scripts/chataigne_mcp.py read
organic://usage`, and the schema of every tool you use (`schema <tool>`). Do this rather than guessing
arguments: the tool set changes between builds, and unknown properties are rejected.

- **Handles.** Every object has a handle like `6:2a10…`. The number before the colon is the project
  *generation*, which changes with `chataigne_new` or `chataigne_open`. After either, all old handles
  are stale, so get the top-level handles again with `chataigne_project`.
- **Finding objects.** `chataigne_project` returns the top-level handles: `modules`, `states`,
  `variables`, `sequences`, `dashboards` and others. Use `organic_browse {"scope": handle}` to list a
  container's children, one level per call, paging with `offset` and `limit`. `query` filters only that
  level. To reach a known address directly, use `organic_inspect {"handle": h, "path": "a/b/c"}`, where
  the path is relative to `h` (for example `variables/myVar/myVar` under a custom-variable group).
- **Edits take a revision.** `organic_inspect` returns `revision`; pass it to `organic_set_value`,
  `organic_create` and similar calls. A stale revision is rejected, so inspect again and retry.
- **Creating objects.** `organic_types {"handle": manager}` lists the types you can create, for example
  `"OSC"` and `"MIDI"` under modules, or `"Float Parameter"` under a variable group. Then call
  `organic_create {handle, revision, type, name}` and set its parameters separately.
- **Many edits at once.** `organic_batch` takes up to 64 operations as one undo step. Give an
  operation an `id`, then refer to it with `target: id` (and an optional `path`) in a later operation.
  `preview: true` checks the batch without applying it.
- **Project files.** `chataigne_new {discardChanges}`, `chataigne_open {path, discardChanges}` and
  `chataigne_save {path}` all need absolute paths, in folders that are approved for the client.
- **Scripts.** `chataigne_script_write {handle, source}` replaces a module script's file on disk and
  reloads it. `source` is capped at **16384 characters**, so split anything larger.
  `chataigne_script_reload` re-runs a script's initialisation. Both need Advanced access.
- **Watching and debugging.** `chataigne_diagnostics` reads warnings, script errors and recent logs,
  and is the first place to look when something is silent. `organic_observe` and the
  `organic://observation` resource record value history. The server also offers MCP prompts:
  `chataigne_troubleshoot_connection`, `chataigne_show_readiness` and `organic_explain_signal_flow`.
- **Avoid `chataigne_configure` (raw JSON) unless you have no alternative.** It can't be undone, and
  it is the call most likely to crash Chataigne; prefer the typed `organic_*` calls.

Library use, for scripting a whole build:

```python
import sys; sys.path.insert(0, "path/to/skills/chataigne/scripts")
from chataigne_mcp import Client
c = Client()
p = c.call("chataigne_project")
mods = p["modules"]
rev = c.call("organic_inspect", {"handle": mods})["revision"]
osc = c.call("organic_create", {"handle": mods, "revision": rev, "type": "OSC", "name": "out"})["handle"]
port = c.call("organic_inspect", {"handle": osc, "path": "parameters/oscInput/localPort"})
c.call("organic_set_value", {"handle": port["handle"], "revision": port["revision"], "value": 12010})
c.call("chataigne_save", {"path": "/abs/path/project.noisette"})
```

## 4. Gotchas (all of these happened)

- **Choosing a MIDI module's device takes exactly this call; anything else fails or crashes.**
  `organic_set_value` rejects the Devices parameter ("Invalid compound parameter value"). Even if it
  accepted it, setting the value would not connect the device. `chataigne_configure` on the parameter
  itself is refused, because it takes containers only. Configure the **module** with the same JSON shape
  a saved project uses, and pass the device **names**; the IDs are machine-specific. Chataigne matches
  by name when the ID is empty:
  ```python
  rev = c.call("organic_inspect", {"handle": midi_module})["revision"]
  c.call("chataigne_configure", {"handle": midi_module, "revision": rev, "data": {"params": {"parameters": [
      {"controlAddress": "/devices", "value": ["", ""], "inputName": NAME, "outputName": NAME}]}}})
  # check: organic_inspect path "parameters/isConnected" -> true; then chataigne_save
  ```
  `NAME` is the ALSA port name on Linux (`amidi -l`, for example `APC40 mkII MIDI 1`); use `""` for
  a side you don't need. `value` **must be a two-item list**. Passing `"value": ""` (a string)
  segfaulted Chataigne 1.10.5b14 in `MIDIDeviceParameter::loadJSONDataInternal`, and the bad entry was
  saved into the project. Before a device is chosen, `organic_inspect` reports the value as a three-item list
  (`["MIDI Devices to connect to", "", ""]`); ignore that, it is a quirk of how the parameter is
  constructed. This also works headless.
- A script that sends feedback when it loads (LED rings, lights) sends it into nothing if the device
  connects later. Watch `local.parameters.isConnected.get()` in `update()` and resend when it turns
  true.
- `chataigne_save` stores the **live** values of every variable, parameter and module value, for example
  wherever someone left the faders. If the project is committed, check the diff before committing.
  When only structure changed, keep the old starting values.
- Chataigne saves script files with **CRLF** line endings. If you generate scripts, write CRLF, or each
  save produces a diff that touches every line.
- Choose "human-readable" (uncompressed) project saving in the settings (`saveAndLoad` →
  `/compressFile` false). This keeps `.noisette` files as JSON that git can diff.
- Chataigne logs every request as "legacy request" when the client uses protocol 2025-11-25. That is
  harmless.
- An OSC output with "Local" on always sends to 127.0.0.1, and its host parameter can't be written.

## 5. Chataigne module scripts (JavaScript)

These are attached to a module (its "Scripts" section) and run on Chataigne's own JS engine, which is
roughly ES5: use `var` and plain functions.

- Parameters in the script's panel: `script.addEnumParameter(name, description, label1, value1, label2,
  value2, …)`, `script.addBoolParameter(name, description, default)`,
  `script.addFloatParameter(name, description, default, min, max)`. Read them with `.get()`.
- Timer: `script.setUpdateRate(hz)`, then define `function update(deltaTime) {…}`.
- MIDI module callbacks: `ccEvent(channel, number, value)`, `noteOnEvent(channel, pitch, velocity)` and
  `noteOffEvent(channel, pitch, velocity)`. Channels are 1-16.
  Send with `local.sendCC(channel, number, value)` and `local.sendNoteOn(channel, pitch, velocity)`.
- OSC module: `local.send(address, arg1, arg2, …)`; incoming messages arrive in
  `oscEvent(address, args)`.
- Project objects: `root.<container>.<child>…`, for example
  `root.customVariables.<group>.variables.<name>.<name>.get()` and `.set(v)`. Names are the objects'
  short names (lower camelCase).
- Debugging: `script.log(…)` and `script.logWarning(…)` write to Chataigne's logger, which
  `chataigne_diagnostics` can read.
- You can test pure script logic outside Chataigne: run it in `node` with small mocks for `script`,
  `local` and `root`.

## 6. MIDI controller notes

- **AKAI APC40 mkII**, power-up "generic" mode. The track faders send CC 7 on channels 1-8 and the
  master fader sends CC 14. The 8 knobs above the grid send CC 48-55 on channel 1. The 8 device knobs
  send CC 16-23, on the channel of the selected track bank.
  - The LED rings show any value you send back on the same CC.
  - Set each ring's style first: CC 56-63 for the top knobs, CC 24-31 for the device knobs. Values:
    0 off, 1 single, 2 volume, 3 pan. The style may reset at power-up, so send it when your script
    starts.
  - From the shell, you can test the rings without Chataigne: `amidi -l`, then
    `amidi -p hw:N,0,0 -S 'B0 30 40'`, which sets knob 1 to half.
- **Pickup** (soft takeover) is easy to do in a script. Ignore a control until its value comes within
  about 2% of the target's current value, or crosses it. Release it again when the target is changed
  from elsewhere.
