---
title: Chataigne as the Control Layer — MIDI Surface → Vimix (and kaleido)
type: project
tags: [project, yala, kaleido, control-layer, chataigne, midi, osc, mcp]
created: 2026-11-25
updated: 2026-11-25
timestamp: 2026-11-25
description: "How Chataigne sits between a hardware MIDI surface and Vimix (Custom GLSL filter uniforms) or a bespoke renderer — signal path, live output rate, message economy, coupling objects, setup-time LLM authoring over its native MCP server, MIDI resolution, and honest alternatives."
---

# Chataigne as the Control Layer — MIDI Surface → Vimix (and kaleido)

Research done 2026-11-25. Claim markers: **✓** = read at a primary source (URL or repo file path given); **~** = inference from adjacent evidence, not directly stated anywhere; nothing unmarked.

Every `Source/...` path below is `https://raw.githubusercontent.com/benkuper/Chataigne/master/<path>`; every `mcp/...` path is `https://raw.githubusercontent.com/benkuper/juce_organicui/master/<path>`.

---

## 1. Recommendation

Use **Chataigne 1.10.5b14** as the hub and **Vimix** as the primary OSC destination: a Clone source carrying a Custom GLSL filter whose uniforms are the kaleido parameters, addressed by the source's *name* (`/vimix/kaleido/uniform sf fold 7.0`). Author the mapping once at setup time through Chataigne's MCP server, save the project file, and run the show with the MCP listener off — MIDI input, per-destination ranges and curves on one knob, time-based smoothing, and one OSC message per value change all exist natively. The costs are a GPL-3.0 **beta** desktop app on stage (MCP exists only in 1.10.5 betas; stable 1.10.4 has none of it) and an output path that is *event-driven, not frame-clocked* — fine here, because Vimix renders at its own rate and only ever needs the latest value of each uniform.

If you would rather not carry a beta GUI app on stage, the same mapping table in ~200–300 lines of Go (MIDI in → OSC out to Vimix) is a real option and gives you exact control of rate, smoothing and packet count (§9). Chataigne is the right answer if you want to *see and fix* the mapping — and reuse the same surface for Vimix's own mixing controls — without a rebuild.

---

## 2. The signal path, knob → shader uniform

Two module types and one Processor object. In Chataigne's own vocabulary:

```
MIDI surface
  │  USB-MIDI, CC messages
  ▼
[MIDI Module]                        "values" tree: Channel 1 / Control Change / CC21  (Int, raw 0–127)
  │  a value is a Parameter, addressable, saved with the project
  ▼
[Mapping]  (a Processor in the State Machine — created via States > Mapping)
  ├─ Mapping Input  ── TargetParameter "Input Value"  →  points at "…/CC21"
  ├─ Mapping Filters (ordered chain: Remap → Curve Map → One Euro → …)
  ├─ Out Values     (the filtered result, one per input channel)
  └─ Mapping Output(s) ── one BaseCommandHandler each, holding a command
  ▼
[OSC Module]  command = "Custom Message"  (address "/kaleido/fold", one float argument)
  ▼
OSC Output  ── UDP → 127.0.0.1:9000  (or another host/port)
  ▼
Vimix, UDP 7000
   '/vimix/kaleido/uniform sf fold 7.0'   →  a GLSL uniform in the Clone source's Custom filter
   '/vimix/kaleido/alpha f 0.6'           →  Vimix's own source attribute (not a uniform)
```

Verified pieces of that chain:

- **MIDI Module** receives notes and CCs from a selected input device; each CC becomes a value named `CC<number>` under `Channel N / Control Change`, created automatically when `Auto Add` is on. The stored value is the raw CC data byte. ✓ `Source/Module/modules/midi/MIDIModule.cpp` (`controlChangeReceived()` → `updateValue(channel, "CC"+String(number), value, …)`) and the docs page [MIDI](https://benkuper.notion.site/MIDI-2684d9b2181b44d3b6c040b5b4e8809c?pvs=25) (device selection = top line input / bottom line output).
- **A Mapping has exactly four parts** — Inputs, Filters, Outputs, and an internal "Out Values" container — and its input is a `TargetParameter` named "Input Value" whose target is chosen from *all module values in the project*. ✓ `Source/Common/Processor/Mapping/Input/MappingInput.cpp` (`StandardMappingInput` ctor: `addTargetParameter("Input Value", "Parameter to be the input")`, `customGetTargetFunc = &ModuleManager::…showAllValuesAndGetControllable`) and the docs page [Mappings](https://benkuper.notion.site/Mappings-fa4420f33d3447dfaed972abc48f6e64?pvs=25).
- **An OSC Module's only command is "Custom Message"** — you supply the address and the arguments yourself. ✓ `Source/Module/modules/osc/OSCModule.cpp` registers exactly one definition: `CommandDefinition::createDef(this, "", "Custom Message", &CustomOSCCommand::create)`. The address is an ordinary editable string parameter and the arguments are a managed list of typed `CustomValuesCommandArgument`s, each backed by a real Parameter — which is what makes the outgoing OSC argument typed (float / int / string). ✓ `Source/Module/modules/common/commands/osc/CustomOSCCommand.cpp` (`address`, `customValuesManager`, `OSCHelpers::addArgumentsForParameter(m, p, …)`).
- **A Mapping Output is a command handler**: it holds one command and pushes the mapping's value into it. ✓ `Source/Common/Processor/Mapping/Output/MappingOutput.cpp` (`setValue(var, int)` → `command->setValue(value, multiplexIndex)`).

Practical consequence: **the fewer arguments, the less to go wrong.** Chataigne auto-links the mapping value to a command's parameter when you assign the command to an output ("Commands will automatically lock one of their parameter to the output value of this mapping" ✓ docs, Mappings page). A one-argument command therefore cannot be mis-wired. Vimix forces the two-argument form for uniforms (`sf` = name then value) — that is the one case where you must check the link, and it is dealt with in §6.

What the destination sees is *not* a frame-synced snapshot: it receives small UDP packets when values change, and it keeps the most recent value per address — Vimix holds each uniform's last value until the next message, exactly as a fixed-function uniform should. That is the normal OSC instrument pattern, and it is why an event-driven controller is acceptable here at all (§5).

---

## 3. Vimix as the destination — what it accepts, verified

**Vimix** (`brunoherbelin/vimix`, GPL-3.0-or-later, 371 stars, pushed 2026-11-24) is a Live Video Mixer whose **Clone source can host a Custom GLSL filter**, and every uniform that filter declares is addressable over OSC. On Linux it installs from Flathub (`io.github.brunoherbelin.Vimix`), Snap, or `sudo apt install vimix`; the GitHub release assets are macOS `.dmg` only. ✓ `README.md` + repo API + releases API.

All of the following was read in the wiki source, `https://raw.githubusercontent.com/wiki/brunoherbelin/vimix/Open-Sound-Control-API.md` (the rendered wiki page is harder to read than the raw markdown):

- **Address form** `/vimix/<target>/<attribute> <args>`; "Arguments for vimix messages must be of type float `f` (or in some specific case strings `s`)". A malformed address logs a warning and is dropped. ✓
- **Targets**: exact source name (case-sensitive); `#` + index (0-based, position in the left source panel); `current` (active source); an **alias** created at runtime (`/vimix/#0/alias s vivi`); plus the bulk targets `all`, `selection`, `batch#n`. ✓
- **Custom shader uniforms**: `/vimix/#0/uniform sf pix 0.9` — mandatory arguments are a case-sensitive string (the variable name, declared in the GLSL, e.g. `uniform float pix = 0;`) and a float. "If the source doesn't supports GLSL shader code, nothing happens." ✓
- **Filter selection**: `/vimix/#1/filter ss custom '/home/username/shadertoycode.glsl'` — the `custom` filter takes the shader filename as its second string argument. ✓
- **Raw shader code**: `/vimix/#0/code s 'void mainImage(out vec4 o, in vec2 i) { … }'`. ✓
- **Everything else on the same surface**: `alpha` / `transparency` (each with an optional *second* float = animation duration in ms), `loom` (alpha *speed* per second), `play`/`pause`/`replay`, `speed`, `position`, `filter` (none / delay / resample / blur / sharpen / smooth / edge / alpha / custom), and `/vimix/output/fading`, `srt-start f <port>`, `srt-stop`. ✓
- **Ports**: Vimix listens on UDP **7000** and sends its status bundles from **7001**, per the wiki's own `oscsend localhost 7000 …` / `oscdump 7001` example. ✓
- **Translation table**: incoming addresses can be rewritten first, via `osc.xml` in Vimix's settings directory; "the arguments are passed without change". ✓ It is a second place you *could* stabilise addresses — but a per-message mapping table is a worse source of truth than getting the addresses right.

One asymmetry matters for smoothing: several Vimix attributes take an optional trailing animation duration in milliseconds (`/vimix/current/alpha ff 1.0 1000`), but **`uniform` documents only name + value**. Vimix will *not* interpolate a uniform for you. ✓ (doc) / ~ (conclusion)

> Fragment shaders are stateless across frames, so a uniform cannot be smoothed inside the GLSL either without a feedback buffer. On the Vimix path, smoothing has to happen upstream, in Chataigne — see §8. ~

### 3.1 Addressing convention to author at setup (name, not index, not alias)

The three target forms are not equal:

| Form | Survives saving the session? | Survives adding / reordering sources? |
|---|---|---|
| `#index` (e.g. `#2`) | yes (positional) | **no** — indices shift as sources are added, inserted or deleted |
| `alias` (`/vimix/#0/alias s vivi`) | **no** — "The alias is valid until vimix is closed" | n/a |
| `rename` (`/vimix/#0/rename s vivi`) | **yes** — "The source will be saved with this new name when saving the Session" | **yes** — the name travels with the source |

✓ all three from the OSC API page.

**Convention: rename the source once, then address it by name forever.**

```
setup, once per session (or by hand):
  /vimix/#2/rename s kaleido          → the Clone source becomes "kaleido" and stays that name in the session

every saved mapping in the show:
  /vimix/kaleido/uniform sf fold 7.0
  /vimix/kaleido/uniform sf seam 0.42
  /vimix/kaleido/alpha f 0.6
```

Names are case-sensitive — freeze the casing in both the Vimix session and the Chataigne project, and treat a rename as a breaking change to both. Keep `current` for performance-time actions (`next`/`previous`/`alpha`/`fading`) where you *mean* "whatever is live"; never put `#index` in a saved show, because the index is a property of the panel layout, not of the artwork.

### 3.2 Two-step vs one hop

| | (a) surface → Chataigne → **Vimix only** | (b) surface → Chataigne → **Vimix + separate renderer** |
|---|---|---|
| Apps on stage | 2 | 3 |
| Who owns the pixels | Vimix, via a Custom GLSL filter on a Clone source | your renderer; Vimix can still show it as a source |
| OSC traffic | 10–30 uniform messages + a few source attributes | the same, plus a parallel set to the renderer |
| Failure modes | one app to crash, one socket | two apps, two sockets, plus a window/compositor question |
| Where the shader lives | GLSL in Vimix's editor; uniform name *is* the OSC address | renderer's parameter list, own hot-reload |
| VJ affordances on the same surface | crossfades, filters, source selection, output fading, SRT start/stop — all already there | renderer's controls only |

**Recommend (a) for a live set.** It is fewer moving parts at 2 a.m., it keeps one OSC namespace, and — the part that actually matters for VJ-ing — Vimix's own attributes (`alpha`, `fading`, `filter`, `selection`, `srt-start`) mean the *same* control surface also does the mixing, not just the kaleido instrument. That is Chataigne earning its place as a hub rather than being an OSC formatter.

Choose (b) when the effect needs something a single-pass Custom filter cannot do: multiple render targets, feedback/accumulation buffers, compute, or its own clock and load lifecycle. Note the cost honestly: in (b) one knob drives two apps, which is just §6's coupling — but you now maintain *two* parameter namespaces for one instrument, and a mapping to the app that is not on screen is invisible until it fails on stage.

---

## 4. Message economy: 10–30 messages at up to 60–120 Hz

Each uniform is a separate OSC message with its own address, so a full instrument update is 10–30 packets. What Chataigne can and cannot do about it:

| Need | Feature | Where it lives | Verdict |
|---|---|---|---|
| Don't resend unchanged values | **Send On Output Change Only** (default **ON**) and **Send On Input Change Only** | Mapping → "Parameters" (collapsed section, top of the mapping inspector) | ✓ real, and the main lever — idle knobs send nothing |
| Cap the packet rate of one mapping | **FPS (Lag)** filter: wall-clock, `1000 / Frequency` ms between passes, 0.01–50 Hz | Add filter → **Time → FPS** | ✓ real; per mapping, no global version |
| Clocked / continuous processing | **Update rate** (1–500 Hz, default 50) and **Force Continuous Process** | Mapping → "Parameters" | ✓ real; the clock runs *only* when a continuous filter (Smooth/Damping/One Euro/FPS/Delay/Speed/Freeze) is present or you force it |
| Smooth / interpolate in time | **One Euro**, **Damping** (both integrate real `deltaTime`); Smooth (per tick, rate-dependent) | Add filter → **Time** | ✓ real, per mapping |
| Push state once | **Send After Load**, **Send on Activate** | Mapping → "Parameters" | ✓ real |
| **OSC bundles** (many messages, one packet) | — | — | ✗ **does not exist** on the sending side. The OSC module builds one `OSCMessage` per command and queues it; there is no bundle construction anywhere in the send path (`OSCModule.cpp`, `CustomOSCCommand.cpp` — bundles appear only on the *receive* side, `oscBundleReceived`). |
| Global throttle / message budget | — | — | ✗ does not exist |
| Queue depth / backpressure | — | — | ✗ the per-output queue is unbounded; overload shows up as latency, not as dropped messages |

✓ everything in the table is read from `Source/Common/Processor/Mapping/Mapping.cpp`, `…/Filter/filters/number/LagFilter.cpp`, `Source/Module/modules/osc/OSCModule.cpp`.

**Policy for a Vimix instrument:**
- Author with on-change sends. A performer moves one to three controls at a time: that is one to three packets per CC event, i.e. tens of messages per second, not thousands.
- Add **FPS at 60 Hz** only to parameters that are both continuous *and* continuously changing (rotation, drift) when you want a guaranteed ceiling.
- Do **not** put all 30 uniforms in continuous mode at 60 Hz: that is ~1,800 packets/s of data that mostly has not changed, and it buys nothing over on-change + upstream smoothing.
- To resynchronise after a renderer or Vimix restart, use **Send on Activate** (toggle the mapping) or **Send After Load** — not continuous mode.

Order-of-magnitude for a 12-control surface driving 30 uniforms: typical 20–200 messages/s, worst case a few hundred. Trivial for UDP on loopback and for Vimix to apply per frame. ~

---

## 5. Live output: protocol, rate, throttles, what to configure

### Protocol
OSC over UDP. One module can have several OSC Outputs, each with its own host/port, all receiving the same messages. ✓ [OSC docs page](https://benkuper.notion.site/OSC-d755809316c8471ab3ae63d3ce6f3373?pvs=25) ("You can create as many outputs you want, each one will send the exact same messages at the same time").

### Are messages rate-limited? No — and that is the important answer
The send path has **no throttle**. Each OSC Output owns a thread with an **unbounded queue**; a triggered command pushes a message and wakes the thread, which sends immediately. ✓ `Source/Module/modules/osc/OSCModule.cpp`, `OSCOutput::sendOSC()` (locks, pushes to `messageQueue`, `notify()`) and `OSCOutput::run()` (pops and `sender.send(*msgToSend)` as fast as it can drain). There is no "send rate" parameter anywhere on the OSC module. ✓ (grep for rate/timer/throttle in `OSCModule.cpp`: no hits)

So the message rate = **whatever rate commands get triggered at**, which is set by three things:

1. **Input events.** With no continuous filter, a Mapping processes when its input parameter changes. Knob twist rate → message rate. A MIDI CC at 30–100 Hz per knob → at most 30–100 OSC messages per second per destination.
2. **Mapping "Update rate" — a real clock, and the only one in the value path.** Default **50 Hz**, configurable **1–500 Hz**, applied by a dedicated `Mapping` thread: `rateMillis = 1000.0 / updateRate; … process(); … wait(millisToWait);` ✓ `Source/Common/Processor/Mapping/Mapping.cpp` (`Mapping::run()`, and the parameter declared as `addIntParameter("Update rate", "This is the update rate at which the mapping is processing. This is used only when continuous filters like Smooth and Damping are presents", 50, 1, 500, false)`).
   This clock is **only started when needed**: when a *continuous* filter is present (any filter with `processOnSameValue`, i.e. Smooth / Damping / One Euro / FPS / Delay / Freeze / Speed), or when you explicitly tick **"Force Continuous Process"**. ✓ same file (`checkFiltersNeedContinuousProcess()`, `forceContinuousProcess`).
3. **Filters that convert time to events** — see §8; `FPS` (Lag) is a straight rate limiter with a wall-clock implementation. ✓ `Source/Common/Processor/Mapping/Filter/filters/number/LagFilter.cpp` (`msToWait = 1000.0 / frequency`, range 0.01–50 Hz).

### Per-mapping send policy (four switches, all on the Mapping object)
| Parameter | Default | What it does |
|---|---|---|
| Send On Input Change Only | false | trigger outputs only when an *input* changed |
| Send On Output Change Only | **true** | trigger outputs only when the *filtered result* changed (this is what suppresses duplicate OSC traffic) |
| Send After Load | false | push all values once after opening the project |
| Send on Activate | false | push all values once when the mapping is enabled |

✓ all four, `Mapping.cpp` ctor.

**Recommended config for kaleido:** leave `Update rate` at 50 (or set 30) and `Send On Output Change Only` on; **do not** turn on Force Continuous Process for all 45 parameters. Continuous mode on 45 mappings at 60 Hz is ~2,700 UDP packets/s for values that mostly aren't moving. Event-driven + renderer-side interpolation is cheaper and behaves better.

Also configure: OSC Output → tick **Local** (forces 127.0.0.1) or fill `Remote host` + `Remote port`; the module's `Local Port` is only for *input* and should be left off if you never send OSC back. ✓ OSC docs page; `OSCOutput::setupSender()` builds the socket from `useLocal ? "127.0.0.1" : remoteHost` and `remotePort`.

### Other output paths (why OSC and not the others)
The module list includes UDP, TCP Client/Server, HTTP, WebSocket Client/Server, MQTT, Serial, OSCQuery. ✓ docs [The Modules](https://benkuper.notion.site/The-Modules-abfdbd8f4dee43ed8c25d935b778fff8?pvs=25).
- **UDP module** would give you raw bytes / lines / COBS, but it parses *incoming* text protocols and its only rate control (Receive Frequency) is on the input side. ✓ [UDP docs](https://benkuper.notion.site/UDP-824aad2b69a04b72a7e1c6723b8b29b5?pvs=25)
- **WebSocket Server** suits browsers, not a UDP-native renderer.
- **OSCQuery** is for discovering/controlling *other* OSCQuery apps, and its sync is manual ("There is currently not support for live syncing"), so it is not a path to a custom renderer. ✓ [OSCQuery docs](https://benkuper.notion.site/OSCQuery-9c2f2e68290d4f57b1eca995305d9350?pvs=25)
- **OSC** is the right one: typed float32 arguments, one packet per value change, no framing or handshake.

Unverified: the sustained-message ceiling of the OSC output thread on Linux. There is no documented number; the queue is unbounded, so overload shows up as growing latency/queue, not as dropped messages. ~

---

## 6. Coupling: one knob → several destinations

### The objects, precisely

- **Mapping** — the unit of one input → filtered value → outputs. ✓ `Mapping.h/.cpp`
- **Mapping Input** — one per source value; a mapping can have several, and each produces its own channel that filters can address individually. ✓ docs: "You can use multiple input values to process them together or do operation between them"; "If you have multiple inputs, you can select which one a filter will process using the 'Channels' menu in the filter header".
- **Mapping Filters** — an ordered chain applied to the value(s). Full native list, verified from the factory registration in `Source/Common/Processor/Mapping/Filter/MappingFilterManager.cpp`:
  - **Remap**: `Remap` (min/max in→out), **`Curve Map`** (arbitrary curve editor), `Math`, `Inverse`, `Crop`
  - **Conversion**: Convert To Integer / Float / Boolean / String / Point2D / Point3D / Color, Hex To Color, `Merge`, Conversion
  - **Time**: **`Smooth`**, **`Damping`**, **`One Euro`**, **`FPS`**, `Delay`, `Speed`, `Freeze`
  - **Color**: Color Shift, Color Remap. **String**: slice/replace/offset.
  - `Condition`, `Script` (JS)
- **Mapping Output(s)** — a *manager*, so one Mapping can drive many commands. ✓ `MappingOutputManager om` + `mapping->om.items` in the diagnostics snapshot (`Source/MCP/ChataigneMcp.cpp` lines ~247–259).
- **Multiplex** — the mechanism for *N parallel copies of the same processing*, driven by lists. ✓ [Multiplex docs](https://benkuper.notion.site/Multiplex-659834e9dde94f59a33688bc16d9c86b?pvs=25): a multiplex has a count and lists of that length; you can "link a specific parameter in Consequences, Mapping Output or Mapping Filter to an element of the list", and per-index filter values are real (`filterParams.getLinkedValue(p, multiplexIndex)` throughout the filter sources ✓). **It is not the tool for one knob → N differently-scaled destinations** unless you build a list to hold the per-index scaling values; I could not verify that list authoring is reachable over MCP (§11).
- **Custom Variables** — a project-wide value store with presets; CV values can be mapping inputs and can be written by commands. ✓ Special Modules docs: "Custom Variables : … you can use [them] in Conditions and Mapping inputs, and [it] allows also control over those variables. For instance you can set a variable's value, or add +1". Alternatively the **Generic** special module "allows to control any parameter of your project, and get the value of any of those parameters as well" ✓ ([Special Modules](https://benkuper.notion.site/Special-Modules-b2bd56802b844870a4e8738fc2e139b8?pvs=25)).

### The rule

> **Different destination ranges ⇒ separate Mappings, all pointing at the same input value. Identical values to several destinations ⇒ one Mapping with several Outputs.**

Because a mapping's filters produce *one* filtered result that all of its outputs share ✓ (`MappingOutput::setValue(var value, …)`), you cannot give destination A a 3–11 range and destination B a 0–1 range inside one mapping unless you go through Multiplex lists. Separate mappings cost nothing at runtime (each is a thin object) and are the only thing that keeps each link readable and independently correctable — including by an agent.

### Worked example — one knob, four destinations, into Vimix

Physical: one knob sending **CC 21** on channel 1. Semantics: it is the "fold" gesture, and it moves fold count, seam position and rotation speed together, plus it cross-fades the original against the folded version.

| Mapping | Input | Filters | Output command (OSC module, "Custom Message") |
|---|---|---|---|
| `M fold` | `…/Channel 1/Control Change/CC21` | Remap `0–127 → 3–11`; Convert To Integer | `/vimix/kaleido/uniform` args: `s "fold"`, `f <value>` |
| `M seam` | `…/CC21` | Remap `0–127 → 0–1`; **Curve Map** (S-curve, so the middle of the throw is calm); One Euro (min cutoff 0.7, beta 0.05) | `/vimix/kaleido/uniform` args: `s "seam"`, `f <value>` |
| `M rotspd` | `…/CC21` | Remap `0–127 → −1–1`; Crop (dead zone ±0.1, no drift at centre); Damping (force 0.5, friction 0.35) | `/vimix/kaleido/uniform` args: `s "rot_speed"`, `f <value>` |
| `M mix` | `…/CC21` | Remap `0–127 → 0–1` | `/vimix/kaleido/alpha` args: `f <value>` — a **Vimix attribute**, not a uniform |

- Ranges come from **Remap**; response shape from **Curve Map** (per destination, independent); tactile feel from the **Time** filters (§8).
- All four mappings read the same MIDI value, so the hardware is declared once and the coupling lives in the mapping set, not in the device.
- The last row is the "uniform + a second destination" case *inside Vimix*: `/alpha` is Vimix's own mixing control, so the fold gesture also decides how much of the original is visible against the folded clone. For a destination in a *different* app (a bespoke renderer), the shape is identical — one more mapping, same input, its own Remap/Curve, pointing at that app's OSC port.
- If two destinations had to receive the *same* number (say fold count also drives a second shader's uniform), the cheaper form is one Mapping with two Outputs — same value, two addresses. The moment their ranges or curves differ, split into separate mappings.

> **⚠ Argument-linking caveat for `uniform`.** Vimix wants `sf` — *name then value* — so the command has two arguments, and only the float one should follow the mapping. The docs say a command's parameter "automatically lock[s] one of their parameter to the output value of this mapping" ✓, but *which* argument gets locked, and whether you can re-point it over MCP, is not something I could verify without running the app (§11 #12). Two mitigations, both cheap: check one command in the GUI and, if the link landed on the string argument, either click the link icon once per command (a setup-time cost of ~30 clicks for 30 uniforms) or write the whole command's saved JSON with `chataigne_configure` (Full Access, undoable=false) after exporting a working example with `chataigne_export`. The saved JSON keeps the arguments under an `argManager` key ✓ `CustomOSCCommand.cpp` (`getJSONData`/`loadJSONDataInternal`).

---

## 7. The setup-time LLM workflow

### 7.1 Before any tool call

Chataigne 1.10.5b14 → **panel menu → MCP Connections** → create a client, pick a profile, approve folders, copy the credential, enable the listener. Endpoint `http://127.0.0.1:42002/mcp`; clients supply `Authorization: Bearer <credential>`; Host/Origin must match the loopback endpoint; credentials are stored as SHA-256 fingerprints (not recoverable — rotate if lost). ✓ `Tools/mcp/README.md`, `Tools/mcp/CLIENTS.md` (repo). Codex: `codex mcp add chataigne --url http://127.0.0.1:42002/mcp --bearer-token-env-var CHATAIGNE_MCP_TOKEN`; Claude Code: `.mcp.json` with an `http` server and the same header form. ✓ `Tools/mcp/CLIENTS.md`

Three resources to read once at the start of a session (cheap, and they carry the authoring rules):
`organic://usage` (workflow + permission notes), `organic://capabilities` (live schemas), `organic://project` (root handle). ✓ `mcp/OrganicMcpProvider.cpp` lines ~494–510.

### 7.2 Grants — which profile each step needs

| Profile | Adds | Steps in this workflow that need it |
|---|---|---|
| **Inspect** | read project, discover types, read diagnostics, observe values | `chataigne_project`, `organic_browse`, `organic_inspect`, `organic_types`, `chataigne_commands`, `chataigne_diagnostics`, `organic_observe`, `chataigne_changes` |
| **Control** | operate existing behaviour | `organic_set_value` on *runtime* values, `organic_trigger`, `chataigne_execute_command` (e.g. "play it back at me now") |
| **Edit** | authoring | `organic_create`, `organic_rename`, `organic_set_range`, `organic_set_enum_options`, `organic_move/duplicate/reorder/remove`, `organic_add_controllable`, `chataigne_set_command`, `chataigne_save`, `chataigne_export`, `chataigne_export_selection`, `chataigne_new`, `organic_undo/redo` |
| **Advanced** (separate remembered grant) | introducing/exercising executable behaviour | `chataigne_open`, `chataigne_import`, `chataigne_script_write/reload/invoke`, and `chataigne_set_command` *when the chosen command is executable* (a Script/OS command). Docs: "Advanced grants code execution; it is not a filesystem sandbox" |
| **Full Access** | everything incl. accessible paths | `chataigne_configure` (arbitrary serialized JSON — explicitly requires Full: `if (c.grant.access != Access::full) throw Error(-32003, …)`), `chataigne_import` |

✓ all from `Source/MCP/ChataigneMcp.cpp` (`add(...)` capability flags and prevalidators), `Tools/mcp/CLIENTS.md`, `MCP PLAN.md`.

**Authoring a mapping config needs Edit; it does not need Advanced or Full** — as long as you avoid `chataigne_configure`/`chataigne_import` and avoid executable commands. `chataigne_save` and `chataigne_export_selection` are Edit + an *approved absolute path* (folder grant). ✓

### 7.3 Saving and loading over MCP — yes, all of it

- `chataigne_save` — `{path}` absolute, approved folder; overwrites. Reversible=false, external effect=true. ✓
- `chataigne_open` — `{path, discardChanges}`; requires Advanced ("project loading can introduce scripts and system commands"). ✓
- `chataigne_new` — `{discardChanges}`; Edit. Refuses if unsaved changes exist. ✓
- `chataigne_export` — dump a container's existing JSON format to a file; Edit. ✓
- `chataigne_export_selection` — native **`.lilnut`** selection export of top-level modules / variable groups / states / sequences / routers, 1–64 handles, 1 MiB limit; `chataigne_import` reloads it. ✓ ("Native selection export produces importable `.lilnut` files")
- Nothing about a *saved project* needs MCP at show time: the file loads standalone and the listeners/credential can be off. ✓ (MCP is opt-in; `MCP PLAN.md` + `Tools/mcp/README.md`: "Listeners are opt-in")

### 7.4 The literal call sequence

Names below are the real tool names, read from the source: `organic_*` in `mcp/OrganicMcpProvider.cpp` (22 tools), `chataigne_*` in `Source/MCP/ChataigneMcp.cpp` (26 tools). Revisions are echoed from inspection; every edit returns a new revision and a `transaction` id.

```
 0  (Vimix side, once, by hand or with an OSC one-liner — not a Chataigne step)
       oscsend localhost 7000 /vimix/#2/rename s kaleido       # fix a NAME, never an index (§3.1)
       oscsend localhost 7000 /vimix/kaleido/uniform sf fold 3.0   # prove the uniform is live before authoring
 1  organic_browse  {}                                        # → project root handle
 2  chataigne_project  {}                                     # → per-workflow root handles (modules, states/CV/…)
 3  organic_browse  {scope: <modules root>, query: "midi"}    # find the MIDI module (or create it, step 5)
 4  organic_types   {handle: <module manager handle>}         # discover the MIDI module's factory "type" string
 5  organic_create  {handle: <module manager>, type:"MIDI", name:"Surface"}     [Edit]
 6  organic_inspect {handle: <MIDI module>}                   # → parameters (Devices, Auto Add), and child containers
 7  organic_set_value {handle:<MIDI "Devices" param>, revision:n,
                       value:"<device name substring>"}       [Edit/Control]  # connect the input device
       # ~ "Devices" is a custom MIDIDeviceParameter; if organic_set_value refuses it, this one step
       #   is GUI-only (pick the port once) and everything else stays authorable
 8  organic_browse  {scope: <MIDI module "Values">, query:"CC21"}              # the value the input will target
       (if the surface hasn't been touched yet: ask Ryan to wiggle each knob once, with Auto Add on,
        so the CC values exist — they persist in the project once created)
 9  organic_browse  {scope: <states root>}                    # → the state's "Mappings" manager handle
10  organic_types   {handle: <mappings manager>}              # → type string for a Mapping
11  organic_create  {handle:<OSC module manager>, type:"OSC", name:"vimix"}   # OSC module; set its output host/port (127.0.0.1 : 7000)
12  chataigne_commands {module: <OSC module handle>}          # → menuPath "", type "Custom Message"
13  organic_inspect {handle: <mapping>, path: "Inputs/Input 1"}   # → its "Input Value" target param + revision
14  organic_set_value {handle:<that target param>, revision:n, value:"<CC21 address>"}
       # verify: response contains targetResolved:true and a targetHandle   ← do not skip this
15  (repeat 9–14 per destination: one Mapping per range/curve — §6)
16  organic_batch   { operations: [ … ] }                     # create filters & outputs, assign commands
17  chataigne_diagnostics {scope:"<state>"}                   # unresolved_target / missing_asset findings must be empty
18  chataigne_changes {}                                      # textual review of what will be saved
19  chataigne_save {path:"/home/experimance/…/kaleido.chat"}  [Edit + approved folder]
20  (optional) chataigne_export_selection {handles:[…], path:"…/surface.lilnut"}  [Edit]
```

Insert. **Every address authored into the saved project must be name-based**: `/vimix/kaleido/uniform`, `/vimix/kaleido/alpha` — never `#index`, never `alias`, because neither survives the session (§3.1). The OSC module's output port must be **7000** (Vimix's listener), not the `42002` of the MCP server and not a made-up renderer port.

Notes that save time:
- Anything addressable can be set with `organic_set_value` as long as it is a **Parameter with a revision**; `organic_inspect {path: "…"}` resolves a child by its discovered relative address, so you can reach deep parameters without new handles. ✓ `organic_inspect` description in source.
- `chataigne_set_command` is what attaches an OSC command to a Mapping Output: `{handle: <mapping output>, revision, module: <OSC module handle>, menuPath: "", type: "Custom Message"}` → then `organic_set_value` the command's `address` parameter. ✓ signature from `ChataigneMcp.cpp`.
- A Vimix uniform command needs two arguments (`s` name, `f` value) — see the linking caveat in §6 before authoring 30 of them; check the first one, then batch the rest.
- Address the *attribute* correctly: `/vimix/kaleido/uniform` takes the uniform name as an argument; `/vimix/kaleido/alpha`, `/fading`, `/filter`, `/position` are addresses whose last segment is the attribute itself.
- Execute the whole thing in a few `organic_batch` calls, not 200 individual edits: batch groups edits into one named undo, supports `id`/`target` chaining (create a thing, then configure it by `target: "id"`), prevalidates, and stops on failure reporting completed work. ✓ (`organic_batch` source + prevalidator: nested `chataigne_new`/`chataigne_open`/undo/redo are rejected).

### 7.5 `organic_batch` payload skeleton

Real schema of one operation: `{name, arguments, id?, target?, path?}` — `target` injects a previous operation's handle (and its current revision) into `arguments`; `path` resolves a discovered relative child under it. ✓ `mcp/OrganicMcpProvider.cpp` lines ~401–404. Type strings below are placeholders for whatever `organic_types` returns — that is the one thing you must query, not guess (§11).

```json
{
  "operations": [
    {
      "id": "map_fold",
      "name": "organic_create",
      "arguments": { "handle": "<mappings manager handle>", "revision": 12,
                     "type": "<mapping type from organic_types>", "name": "M fold" }
    },
    {
      "name": "organic_set_value",
      "target": "map_fold",
      "path": "Inputs/Input 1/Input Value",
      "arguments": { "value": "/modules/Surface/values/Channel 1/Control Change/CC21" }
    },
    {
      "id": "f_remap",
      "name": "organic_create",
      "arguments": { "handle": "…", "revision": 1, "type": "<Remap filter type>", "name": "Remap" }
    },
    { "name": "organic_set_value", "target": "f_remap", "path": "outRange",
      "arguments": { "value": [3, 11] } },
    {
      "id": "out_fold",
      "name": "organic_create",
      "arguments": { "handle": "…", "revision": 1, "type": "<mapping output type>", "name": "Out fold" }
    },
    {
      "name": "chataigne_set_command",
      "target": "out_fold",
      "arguments": { "module": "<OSC module handle>", "menuPath": "", "type": "Custom Message" }
    },
    { "name": "organic_set_value", "target": "out_fold", "path": "<command>/address",
      "arguments": { "value": "/kaleido/fold" } },
    {
      "name": "organic_create",
      "arguments": { "handle": "<command custom-values manager>", "revision": 1,
                     "type": "<float argument type>", "name": "value" }
    }
  ],
  "preview": true
}
```

Send it once with `preview: true` to get `{valid, deferredValidation}` before committing it for real. ✓ (`preview` returns early with those fields.)

### 7.6 Discovering the parameter list

**Case A — the parameter list lives in Vimix (recommended default).** The uniforms *are* the GLSL. So the agent reads the shader file the Clone source points at (the file whose path the `custom` filter was given) and greps its `uniform` declarations:

```
grep -nE '^\s*uniform\s+(float|int|vec2|vec3|vec4)\s+[A-Za-z_][A-Za-z0-9_]*' kaleido_clone.glsl
```

Each match is one OSC destination: `uniform float fold = 3.0;` → `/vimix/kaleido/uniform sf fold <value>`. Kaleido's `params.py`'s `NAMES` is then only used to *cross-check* that every parameter the renderer knows about is actually declared and addressed. Two rules that keep this honest:
- Only `float` uniforms can be driven this way — Vimix's uniform message takes one `f`. An `int` uniform (fold count as a real integer) arrives as a float and must be rounded in the shader (or kept float and floored inside the GLSL). ~
- Author the OSC command's argument list in Vimix's argument order (`s` name, then `f` value), one command per uniform, all pointing at the same source name (§3.1).

**Case B — a bespoke renderer.** Chataigne cannot discover it either. Two honest options:
1. **Read it from the source of truth.** `kaleido/params.py`'s `NAMES` (~45 floats), or better a `--dump-params` JSON the renderer prints; the agent reads that file and emits one OSC command per parameter. Offline, deterministic, no dependency on the renderer being up.
2. **Let the OSC module learn addresses.** With the OSC module's `Auto Add` on, any incoming message becomes a value automatically ✓ (OSC docs), so a renderer that announces itself at startup populates the tree with no hard-coded list — at the cost of a startup ordering rule and a project that depends on what got announced.

Either way leave `Auto Add` **off** at show time, so a stray packet cannot mutate the saved project mid-set.

---

## 8. MIDI resolution and smoothing

### Where 7-bit visibly steps

A CC gives 128 positions. Whether you see that depends on *what the parameter does per step*:
- **Rotation / drift is the worst case.** Map a CC to rotation over, say, 0–360° and each step is 2.8°; the image snaps between 128 orientations instead of creeping. Narrow it to a 0–20° trim and each step is 0.16° — nearly invisible. So the artifact is a function of *range per step*, and coupling a knob to a small range is itself half the fix.
- **Continuous-during-playback parameters** (rotation speed while the video runs, seam drift, zoom drift): the quantization doesn't just look chunky, it changes *speed* in steps, and at 24/25/30/60 fps those steps land as uneven frame-to-frame deltas — visibly jaggy motion / judder rather than a smooth pan. Frame rate does not fix it: more frames per second just shows the same staircase more finely, with occasional duplicate frames where two consecutive frames land inside one CC step and then a double-size jump. **7-bit plus any frame rate = stepping; you need either more input bits or interpolation in time.**
- **Less affected:** anything already discrete (fold count 3–11 is *fine* at 7-bit — that is exactly what the Remap + Convert To Integer pair is for), colours, and parameters whose perceptible difference exceeds one step.

### Options, cheapest first

1. **Interpolate in the renderer, as a function of time — only if you own the render loop.** Keep the received float, and in the frame loop move the *applied* value toward it with `applied += (target - applied) * (1 - exp(-dt / tau))`, `dt = 1/fps` in seconds, `tau` ≈ 0.03–0.15 s. This is the smallest fix: no new hardware, no Chataigne tuning, no dependence on how many messages arrived. It also removes the frame-rate coupling entirely because `tau` is in seconds — the same feel at 24 or 60 fps. For rotation, integrate *speed* rather than the angle so the staircase turns into constant-velocity drift.
2. **Chataigne-side time-based filtering** — use only where the *instrument feel* should come from the controller, not the renderer:
   - **One Euro** — time-based and adaptive. `Min Cutoff` (Hz, default 0.3) and `Beta` (default 0.1); the implementation recomputes `freq = 1.0 / deltaTime` on every call ✓ `Source/Common/Processor/Mapping/Filter/filters/number/oneeuro/OneEuroFilter.cpp`. Best general-purpose choice: calm when still, responsive when moved fast.
   - **Damping** — physics (Force / Friction, integrated with `deltaTime`) ✓ `…/filters/number/DampingFilter.cpp`. Gives knobs inertia; excellent for rotation because it converts steps into continuous velocity.
   - **FPS (Lag)** — a wall-clock rate limiter, `1000.0 / frequency` ms between passes, 0.01–50 Hz ✓ `…/filters/number/LagFilter.cpp`. Use to *cap* OSC traffic, not to smooth.
   - **Smooth** — ⚠️ **not** time-based: it is `out += (in − out) × (1 − smoothing)` once per process tick ✓ `…/filters/number/SimpleSmoothFilter.cpp`. Its effective time constant is therefore a function of the Mapping **Update rate**: with `tau = −Δt / ln(smoothing)`, at 50 Hz (Δt = 20 ms) `smoothing 0.5` gives **tau ≈ 29 ms**; double the update rate and you have silently halved the smoothing time. If you use Smooth at all, treat its value as `f(Update rate)` and re-derive it whenever you touch the rate. (Same applies to `Speed`/`Freeze` in the sense that they run on the tick, not on wall time.)

3. **14-bit CC pairs** — the only fix that actually adds resolution, and it is composable natively **without scripting**: a Mapping with **two inputs** (MSB = CC *n*, LSB = CC *n+32*), a **Math → Multiply 128** filter on channel 1 only, then a **Merge → Sum** filter, which collapses all input channels into a single value ✓ `…/filters/conversion/MergeFilter.cpp` (operators: Min / Max / Average / Sum / Multiply / Distance / Difference, `processInternal(Array<Parameter*> inputs, …)` → one output) and `…/filters/number/MathFilter.cpp` (Multiply, and per-channel assignment per the docs). Then Remap 0–16383 to the destination range. Limits: the device must actually *send* 14-bit pairs (many don't; lots of modern controllers send 7-bit only, and endless encoders send relative increments), and the two CCs must arrive as one coherent pair (a fast twist can deliver LSB/MSB out of order — Chataigne processes each arriving value, so you may see a transient) ~.
4. **Relative encoders** — the MIDI module has **no relative mode**: it stores the raw value the encoder sends (often 0–127 with a jump-around or two's-complement increments) ✓ (`MIDIModule.cpp` contains no "relative" handling; CC values are stored as received). Practical consequences: absolute-mapped parameters jump when the encoder wraps, and a "position" parameter can't be driven correctly. Workaround that stays native: map the two encoder directions to two commands (increment/decrement) or accumulate in the renderer; a JS **Script** filter could also accumulate but that costs the Advanced grant. ~
5. **OSC floats from a different input device** — changes nothing about resolution if the source is still MIDI 7-bit; it matters only if a non-MIDI source (touch/tablet/network fader) produces floats directly. Worth knowing: OSC *carries* float32 fine, the quantization is upstream ✓ (CustomOSCCommand builds OSC arguments from typed parameters).

> **⚠ The interpolation loop itself is clocked, and its clock is not your frame rate.** `One Euro`, `Damping`, `Smooth`, `FPS`, `Delay`, `Speed` and `Freeze` are all evaluated inside `Mapping::run()`, which processes the mapping *once per tick of the Mapping's `Update rate`* — **50 Hz by default, 1–500 Hz configurable** ✓ (`Mapping.cpp`: `rateMillis = 1000.0 / updateRate; … process(); … wait(millisToWait)`). Their internal maths is time-correct (real `deltaTime`, real wall clock), but the *output* can only change at that tick rate. So a One Euro filter at the default 50 Hz hands Vimix a signal that steps at 50 Hz — 50 updates a second regardless of whether Vimix is rendering at 24, 30 or 60 fps, which at 60 fps means some frames repeat a value and motion is not frame-uniform. It still looks far better than raw 7-bit, but if you want frame-rate-matched motion set `Update rate` to 60 (or 120 for headroom); the cost is proportional OSC traffic *for the filtered mappings only*, and only while their outputs are actually changing (Send On Output Change Only still applies). With no continuous filter at all there is no clock — values simply pass through on input change. ✓ code, ✓ §4 for the send switches.

### Minimum-effort recommendation

**If the destination is Vimix uniforms (the default case):** option 1 is *not available* — you do not own the render loop and a fragment shader cannot hold per-frame state, so there is nothing downstream to interpolate in. Smoothing must happen in Chataigne, and the cheapest correct choice is:
- **One Euro** on every uniform that a human turns, at the default `Update rate` of 50 Hz. That is one filter per mapping, time-based by construction, and it is what turns 128 steps into something that reads as continuous motion.
- **Damping** instead of One Euro for rotation/drift when you want the knob to feel weighted: it converts steps into *velocity*, which is exactly what a rotating image wants.
- **Crop (dead zone)** on the input mapping so the centre of the throw is quiet and the image stops drifting at rest.
- **FPS at 60 Hz** on top only if you also want a hard packet ceiling.

**If the destination is a bespoke renderer (kaleido hosted separately):** do it downstream — **`tau`-based, `dt` in seconds**, applied in the render loop (option 1). That is the smallest fix, it is immune to packet rate, and it gives identical feel at 24 or 60 fps. Use One Euro in Chataigne only where the *controller* should feel weighted.

Either way:
- Leave `Update rate` at its default 50 Hz unless you have a reason; if you change it, re-derive anything using **Smooth**.
- Don't reach for 14-bit pairs unless the surface actually sends them; verify with the MIDI module's log (`Log Incoming`) that both CC numbers arrive.
- Vimix's *animatable* attributes (`alpha`, `transparency`, `speed`, `position`, `threshold`, `fading`) accept a trailing duration in ms — you can lean on Vimix to glide those, and reserve Chataigne filters for uniforms, which have no such argument (§3). ✓ wiki

---

## 9. Alternatives, and when Chataigne is the wrong tool

| Option | License / stack | What it gives you | What it costs |
|---|---|---|---|
| **Chataigne** | GPL-3.0, C++/JUCE desktop app, self-hosted, no account ✓ | MIDI in, filter chains with ranges/curves/time filters, OSC out, GUI editor, states/presets/dashboard, MCP for setup authoring | Beta-only for MCP; a GUI app to keep alive on stage; event-driven output model; the git repo alone is ~172 MB (~176,263 KB via the GitHub API), so measure the AppImage before planning the USB stick |
| **libmapper + WebMapper** | LGPL-2.1 (libmapper, webmapper) ✓, IDMIL/McGill | Distributed many-to-many mapping: signals declared on a multicast bus, mDNS discovery, **arbitrary `y = f(x)` expressions per connection** ✓ (`doc/expression_syntax.md`), bindings for Max/Pd/SuperCollider/C++/Python/Rust/Puredata/TD/Unity/Godot | No MIDI in and no OSC-out-to-a-random-app out of the box: you write the device that declares signals (or host it in Pd/Max/SC); a *network* mapping model is more machinery than one controller → one renderer |
| **Pure Data** | Standard Improved BSD ✓ | Extremely cheap, `[ctlin]` MIDI in, `[oscformat]/[netsend]` out, patch = plain text, `[line]`/`[lop~]`-style time-based smoothing, runs headless on a Pi | You hand-build the mapping table as a patch (a graph, not a table); no typed parameter model; curve editing is by hand; no discovery/introspection — the LLM can emit a patch but cannot verify it |
| **Open Stage Control** | GPL-3.0 ✓, JS/Electron, headless capable ✓ | Best-in-class **touch UI** for the surface; OSC/MIDI in-out; custom module for scripted mapping | Its centre of gravity is the interface, not the mapping; mapping logic is JS in widgets/modules; Electron runtime |
| **TouchDesigner** | Proprietary ✓; Windows 10/11 + macOS 13+ only ✓ — **no Linux** | Full visual engine; if the renderer lived inside TD you wouldn't need a control layer at all | Wrong tool for a Linux box driving an external renderer; licence, GPU, and it would duplicate kaleido |
| **Go daemon: MIDI-in → OSC-out, JSON mapping table** | your stack, single binary, ~200–300 lines | Exact control of rate, smoothing (time-based by construction), 14-bit combining, relative encoders; config is a plain-text mapping table you can diff and version; trivially supervised by systemd; no GUI to babysit | No editor: you author by editing JSON and restarting (or hot-reloading); no built-in filter GUI/curve editor; you write the MIDI device library glue; coupling logic is yours to get right |

**When Chataigne is right:** the mapping is still moving — you want to change a range or curve *between takes* and hear/see it immediately, you want a browsable tree of every value and a live "what is this knob doing" inspector, you want states/presets (whole parameter sets recalled from one button), and you want the whole thing authorable by an agent into a reviewable text file.

**When it is overkill:** the mapping is finished and fixed; the box must boot straight into the show with nothing but the renderer and a daemon; you need guaranteed frame-locked output or sub-10 ms control latency; or you specifically need 14-bit/relative-encoder handling on many controls, which Chataigne does not give you natively and the daemon does in twenty lines. Also if you would be running Chataigne *only* to convert CC to OSC — that is a 200-line program's job.

Middle path worth naming: **Chataigne for authoring + a Go daemon for the show** is not available (the mapping doesn't transfer), but **Chataigne for authoring, saved project, Chataigne at show time** is coherent — the risk is the beta app on stage, not the design.

---

## 10. Version and stability risk

- **MCP does not exist in stable.** `Tools/mcp/` and `Source/MCP/` both 404 at tag **1.10.4** (contents API, `?ref=1.10.4`), and the changelog first mentions it in **1.10.5b5**: "Added opt-in AI client connections with per-client access controls, a native bridge and client bundles…" plus "project discovery, diagnostics, observations and undoable authoring". ✓ (`https://benjamin.kuperberg.fr/chataigne/releases/update.json`)
- **Current versions (2026-11-25):** stable **1.10.4** (tag commit 2026-09-13), beta **1.10.5b14** (tag commit 2026-11-19). ✓ GitHub commits API + `update.json`. Linux 64-bit **AppImage** is offered for b14 (`linux-x64-1.10.5b14.AppImage`), plus armhf/aarch64. ✓ site download block. Repo active: pushed 2026-11-24, 1,717 stars, GPL-3.0. ✓
- **What b14 has that 1.10.4 does not** (beyond MCP): NDI/OMT video outputs, Phidget 1012 module, Buttplug module, Firmata serial, DMX HTP/LTP merging and interface selection, CV-Values sequence layers with per-parameter automation and transition curves, overlapping audio-clip playback with crossfades, dashboard custom ranges, multi-editing across managers.
- **Two beta fixes that matter specifically to this design:** `[Mapping] Preserved every queued input frame and captured parameter-reference value instead of reading a newer value during delayed callbacks` (b2) — i.e. in 1.10.4-era code a fast knob *could* hand the mapping a newer value than the one that triggered it; and `[OSC] Linked integer arguments now round before clamping` (b2). Both are in the value path you are relying on. ✓ `update.json`
- **Vimix side of the dependency.** GPL-3.0-or-later, 371 stars, pushed 2026-11-24 — active. Latest GitHub release **0.9.3** (2026-10-31); GitHub release assets are macOS `.dmg` only, so on this Linux box the install path is Flathub/Snap/apt (`README.md`). Two operational consequences: (a) the packaged Linux version may lag the GitHub tag, so pin whatever the flatpak/apt channel gives you and record it; (b) if Vimix comes from Flatpak, its settings directory (where `osc.xml` lives) is inside the sandbox (`~/.var/app/io.github.brunoherbelin.Vimix/…` ~ unverified path), and inbound UDP to `127.0.0.1:7000` requires the sandbox to keep network access — check once, on the show machine, with `oscsend localhost 7000 /vimix/info/log` or the wiki's `oscdump` test. ✓ install/licence facts from repo + README; ~ sandbox specifics.
- **Risk posture.** MCP is five betas old (b5 → b14), tool signatures and grant rules can still move; the `.chat`/JSON project format is older but not frozen either. Concretely:
  - **Pin the exact AppImage** (`linux-x64-1.10.5b14.AppImage`, checksum it, keep the file) and never update between rehearsal and show.
  - **Treat the OSC/Mapping layer as the show-critical path** and MCP as authoring-only. The Mapping/OSC/filter machinery is years old; the MCP server is weeks old. Your rehearsal should be able to run with the MCP listener off and the client credential revoked.
  - **Keep the project file in git** with the renderer's mapping table alongside it — `chataigne_changes` gives you a textual "what did the agent change" before each save, and the saved `.chat` is JSON you can diff.
  - **Make kaleido tolerant of missing addresses** (defaults for every uniform) so a project that half-loaded is a degraded show, not a black screen.
  - **Keep the Go-daemon fallback written down** (§9), even if unwritten as code: the mapping table is the artifact that ports.

---

## 11. Open questions I could not verify

1. **The `type` strings returned by `organic_types`** for the Mappings manager, the filter manager (e.g. whether a Remap filter's type string is `"Remap"`, `"Simple Remap"` or `"SimpleRemapFilter"`), and the mapping-output manager. The tool contract and the acceptance record both say typed create covers "mapping input/filter/output, multiplex and transition authoring with undo" ✓ (`Tools/mcp/ACCEPTANCE.md`), but the strings are runtime data — I could not run Chataigne. Any generated payload must query them first.
2. **Whether the OSC "Custom Message" argument list is exposed as a creatable manager over MCP** (`customValuesManager` / `CustomValuesCommandArgument`). The manager exists and arguments are ordinary typed parameters ✓, and generic manager ops are claimed to cover a named list of families that does *not* include custom-values arguments ✓ (`MCP PLAN.md` capability table lists states, processing, routing, variables, presets, dashboards…), so this may require `chataigne_configure` (Full Access) or manual creation.
3. **Whether a Mapping Input's "Input Value" target accepts a module-value address in the exact string form** `organic_set_value` expects. The tool description says target values accept "project-wide discovery addresses or paths relative to `targetRoot`" and return `targetResolved`/`targetHandle` ✓; the concrete address syntax is generated by discovery, and I did not observe one. Verify with `targetResolved` after the first write and inspect `targetRootAddress`.
4. **Multiplex list authoring over MCP** (`Multiplex/List` + list items). Not in the documented capability families; needed only if you want per-index scaling inside one mapping (§6).
5. **Sustained OSC throughput / queue behaviour on Linux** — no documented ceiling, unbounded queue, one thread per output ✓ code; no measurement.
6. **CC parameter min/max** — I verified the *value* stored for a CC is the raw data byte from `controlChangeReceived()` ✓, but the `MIDIValueParameter` declaration lives in juce_organicui (not found at the paths I tried), so I did not read the declared range. Treat "0–127" as inferred. ~
7. **Hot-plug behaviour** of the MIDI module when the surface is connected after the project opens, and whether `Devices` reconnects by name. Not tested; the docs only describe the selection parameter ✓ page, not reconnect semantics.
8. **Detective page** (live value debugging / `chataigne_detective_watch`, `chataigne_detective_inspect`) — the Notion page failed to extract, so I describe the tools' existence from source ✓ but not their workflow.
9. **The in-app assistant** (`AI Assistant` panel, ChatGPT-plan OAuth or an installed Claude Code) can do the same authoring without any MCP client setup ✓ `Tools/mcp/ASSISTANT.md` — attractive for a one-off authoring session, but it is the one path that wants a vendor account (ChatGPT plan) or a Claude Code install. Not evaluated further.
10. **Vimix: whether it accepts OSC *bundles* as input.** The wiki documents bundles only as messages Vimix *sends* (status bundles); the receiving direction is described purely as address/argument translation. Treat one-message-per-uniform as the only guaranteed form. ✓ (absence of evidence in the wiki, not verified against the source)
11. **Vimix: whether `uniform` accepts an undocumented animation-duration argument.** Every animatable attribute documents an optional trailing ms value; `uniform` documents only name + value. Not tested. ✓ (doc) 
12. **Which argument of a two-argument OSC command receives the mapping value, and whether that link can be authored over MCP.** The mechanism is a `ParameterLink` with a `MAPPING_INPUT` link type on the argument ✓ (`Source/Common/Command/CustomValues/CustomValuesCommandArgument.cpp`, `ParameterLink.h`); links are **not** Controllables, so they are not `organic_set_value` targets. The saved JSON carries the argument manager (`argManager`) and links are serialized ✓, so `chataigne_configure` (Full Access) is the escape hatch — but I could not observe the exact JSON or the default auto-link target.
13. **Vimix: the OSC listener port is configurable in settings?** The wiki's own examples use 7000 in / 7001 out; I did not read a settings page confirming whether those are fixed or configurable.
14. **Vimix: whether a `Clone` source's Custom filter uniform set changes live** when the shader is swapped with `/filter ss custom <path>` — i.e. whether stale uniforms from the previous shader keep receiving messages harmlessly. Not tested; assume you must re-send all uniforms after a shader swap (mitigated by **Send on Activate**).
15. **Whether `sendOnOutputChangeOnly` suppresses the very first send** when a value hasn't changed since load — mitigated by `Send After Load` / `Send on Activate` ✓ parameters exist; behaviour not observed.

---

## Appendix — sources actually fetched

Repo and release facts
- `https://api.github.com/repos/benkuper/Chataigne` (license, stars, pushed_at)
- `https://api.github.com/repos/benkuper/Chataigne/tags?per_page=20`
- `https://api.github.com/repos/benkuper/Chataigne/commits/1.10.4` and `…/commits/1.10.5b14`
- `https://api.github.com/repos/benkuper/Chataigne/contents/Tools/mcp?ref=1.10.4` (404) and `?ref=1.10.5b14` (200)
- `https://api.github.com/repos/benkuper/Chataigne/contents/Source/MCP?ref=1.10.4` (404) / `?ref=1.10.5b14` (200)
- `https://benjamin.kuperberg.fr/chataigne/releases/update.json` (stable/beta versions + all changelogs)
- `https://benjamin.kuperberg.fr/chataigne/en` (download block, platform list)

MCP server (Chataigne side)
- `Tools/mcp/README.md`, `Tools/mcp/CLIENTS.md`, `Tools/mcp/ACCEPTANCE.md`, `Tools/mcp/ASSISTANT.md`, `MCP PLAN.md`
- `Source/MCP/ChataigneMcp.cpp` (all `chataigne_*` tool names, schemas, capability flags, prevalidators)

MCP server (OrganicUI / `organic_*` side)
- `https://api.github.com/repos/benkuper/juce_organicui` + tree (`mcp/…`)
- `mcp/OrganicMcpProvider.cpp` (all 22 `organic_*` tools, schemas, batch semantics, resources, prompts, observation interval)
- `mcp/McpCore.cpp`, `mcp/McpServer.cpp` (fetched, only lightly used)

Chataigne value path / objects
- `Source/Common/Processor/Mapping/Mapping.cpp`, `Mapping.h`
- `Source/Common/Processor/Mapping/Input/MappingInput.cpp`, `Input/MappingInput.h`
- `Source/Common/Processor/Mapping/Output/MappingOutput.cpp`
- `Source/Common/Processor/Mapping/Filter/MappingFilterManager.cpp` (canonical filter list)
- `…/Filter/filters/number/SimpleSmoothFilter.cpp`, `DampingFilter.cpp`, `LagFilter.cpp`, `MathFilter.cpp`
- `…/Filter/filters/TimeFilter.cpp`, `…/filters/DelayFilter.cpp`
- `…/Filter/filters/number/oneeuro/OneEuroFilter.cpp` and `…/number/OneEuroFilter.cpp` (mapping filter)
- `…/filters/conversion/MergeFilter.cpp`
- `Source/Common/ParameterLink/ParameterLink.h` (links are not Controllables → not MCP-addressable)
- `Source/Module/modules/osc/OSCModule.cpp`, `Source/Module/modules/common/commands/osc/CustomOSCCommand.{h,cpp}`
- `Source/Module/modules/midi/MIDIModule.cpp`
- `Source/Module/modules/` and `Source/Module/modules/osc/`, `…/custom/`, `…/midi/` directory listings

Chataigne documentation (Notion — the GitBook mirror at `bkuperberg.gitbook.io/chataigne-docs` is a stub pointing at Notion; the `benjamin.kuperberg.fr/chataigne/docs` short link redirects to the Notion page)
- `https://benkuper.notion.site/The-Amazing-Chataigne-Documentation-079bd5a0b7e648bbbfe34c3c869a3985`
- `…/The-Modules-abfdbd8f4dee43ed8c25d935b778fff8`
- `…/OSC-d755809316c8471ab3ae63d3ce6f3373`
- `…/OSCQuery-9c2f2e68290d4f57b1eca995305d9350`
- `…/MIDI-2684d9b2181b44d3b6c040b5b4e8809c`
- `…/UDP-824aad2b69a04b72a7e1c6723b8b29b5`
- `…/Web-Dashboard-75ea82deee4b46fbb3d72d2c10d9fc48` (default port 9999 — bonus: a browser touch UI for spare parameters, from the same project)
- `…/Mappings-fa4420f33d3447dfaed972abc48f6e64`
- `…/Multiplex-659834e9dde94f59a33688bc16d9c86b`
- `…/Special-Modules-b2bd56802b844870a4e8738fc2e139b8`
- `…/Introduction-to-Custom-Variables-8270a05d6d0b44b0a292938bee32eb96`
- `…/Introduction-to-the-Detective-1447e066dc324f5380470d7a584f63c3` — **extraction failed**, page not read

Vimix
- `https://raw.githubusercontent.com/wiki/brunoherbelin/vimix/Open-Sound-Control-API.md` (the whole OSC surface: address form, targets/alias/rename, `uniform`, `filter`, `code`, `output`, translation table, `oscsend localhost 7000` / `oscdump 7001` testing section)
- `https://raw.githubusercontent.com/wiki/brunoherbelin/vimix/Home.md`
- `https://raw.githubusercontent.com/brunoherbelin/vimix/master/README.md` (GPL-3.0-or-later; flatpak/snap/apt on Linux; build-from-source notes)
- `https://api.github.com/repos/brunoherbelin/vimix` + `…/releases?per_page=3` (0.9.3, 2026-10-31, macOS assets only)

Alternatives
- `https://api.github.com/repos/libmapper/libmapper` + `https://raw.githubusercontent.com/libmapper/libmapper/main/README.markdown` + `…/main/doc/expression_syntax.md`
- `https://api.github.com/orgs/libmapper/repos?per_page=100` (bindings: max/pd, SuperCollider, Rust, Godot, Unity, `mathr`, `webmapper`, `Mapper4TD`)
- `https://api.github.com/repos/libmapper/libmapper-contrib/contents` + `readme.md` + `contents/protocol%20bridges` (only `tuio` present — the readme lists a MIDI bridge that isn't in the repo)
- `https://openstagecontrol.ammd.net/docs/getting-started/introduction/` and `https://openstagecontrol.ammd.net/docs/credits/` (GPL-3.0)
- `https://api.github.com/repos/pure-data/pure-data` + `https://raw.githubusercontent.com/pure-data/pure-data/master/LICENSE.txt` (Standard Improved BSD)
- `https://derivative.ca/UserGuide/System_Requirements` (Windows 10/11 + macOS only)
