# Live Kaleido — Implementation Plan

> **For Hermes:** use `subagent-driven-development` to implement this task-by-task: one fresh
> `delegate_task` per task, spec-compliance review then code-quality review, proceed only when both
> pass. **Do not start work on Ryan's word alone — he plans first, executes second. Present this, wait
> for a green light.** After three failed attempts at the same task, stop chaining workarounds and hand
> Ryan one copy-paste command instead.

**Goal:** make kaleido's fold run at frame rate on video, with its parameters on a hardware surface —
kaleido as a single-pass GLSL custom filter on a Vimix Clone, uniforms generated from `params.NAMES`,
addressed over OSC; Chataigne as the setup-time MIDI→OSC hub; a headless moderngl host running the same
`.glsl` for stills, batch, prints and the parity/continuity tests.

**Architecture:** one GLSL file is the artifact. Two hosts run it — Vimix (for the instrument) and a
~150-line Python harness (for everything offline and for the tests). A generator turns `params.NAMES`
into the `uniform float` block and a name table, so `params.py` stays the single source of truth and no
parameter list is ever typed twice. The design and its evidence are in
[`live-kaleido.md`](live-kaleido.md); read it first, and read §1 (the eight acceptance properties) and
§10 (the gates) twice.

**Tech stack:** Python 3.11 via `uv`; `moderngl` 5.13 (EGL surfaceless — verified working on this box);
`numpy`; `cv2` (already a kaleido dependency) for PNG I/O; GLSL 330 core. No new runtime dependency
beyond `moderngl` (dev-only, `--extra gpu`). No CUDA/ROCm.

**Repo:** `/home/experimance/Documents/work/tpl/applied_ai_2026/tools/kaleido/` (the TPL repo).
All new code goes in `gpu/` and `tests/`. **The CPU render path is read-only** — `kaleido/mapping.py`,
`noise.py`, `render_cpu.py`, `grade.py` must not change; they are the reference the shader is measured
against. Additive only. Commit locally; **do not push** (Ryan's call).

---

## Task 0: Preflight — prove the harness environment and a clean tree

**Objective:** confirm the GPU context, the runner, and that nothing is already dirty.

**Files:** none (probe only).

**Step 1: Check the tree is clean**

Run: `cd /home/experimance/Documents/work/tpl/applied_ai_2026 && git status --short`
Expected: no output, or only files Ryan owns. If `tools/kaleido/` shows uncommitted changes, stop and ask.

**Step 2: Prove a GL context with moderngl**

```bash
cd ~/.hermes/cache/scratch && mkdir -p kaleido-gpu-preflight && cd kaleido-gpu-preflight
uv run --with moderngl --with numpy python -c "
import moderngl, numpy as np
ctx = moderngl.create_standalone_context(require=330)
print('GL', ctx.info['GL_VERSION'], '|', ctx.info['GL_RENDERER'])
print('max texture', ctx.info['GL_MAX_TEXTURE_SIZE'], '| max uniform floats', ctx.info['GL_MAX_FRAGMENT_UNIFORM_COMPONENTS'])
"
```

Expected: `GL 4.6 ... Radeon 780M` (or similar) and `max uniform floats >= 1024`. If
`create_standalone_context` raises, try `moderngl.create_context(standalone=True, backend='egl')`; if
that fails too, **stop** — report the error and do not proceed (the whole plan assumes a working GL
context, and E Appendix A1 proved one exists on this box).

**Step 3: Record the numbers**

Append the version/renderer/uniform limits to `gpu/PREFLIGHT.md` (create the file). One line each.

**Step 4: Commit**

```bash
git add tools/kaleido/gpu/PREFLIGHT.md
git commit -m "chore(kaleido): record GPU preflight for the live port"
```

---

## Task 1: The exposed-parameter list (the single source of truth for uniforms)

**Objective:** one Python module declares which parameters get hardware, and everything downstream
(GLSL declarations, the harness, the Chataigne table) is generated from it.

**Files:**
- Create: `tools/kaleido/gpu/exposed.py`
- Test: `tools/kaleido/tests/test_gpu_exposed.py`

**Step 1: Write the failing test**

```python
# tools/kaleido/tests/test_gpu_exposed.py
from kaleido import params as pm
from gpu import exposed

def test_every_exposed_name_exists_in_params():
    for name in exposed.EXPOSED:
        assert name in pm.NAMES, f"{name} is not in params.NAMES"

def test_glsl_name_has_no_dots_and_is_unique():
    glsl = [exposed.glsl_name(n) for n in exposed.EXPOSED]
    assert all("." not in g for g in glsl)
    assert len(set(glsl)) == len(glsl)

def test_derived_values_are_never_exposed():
    forbidden = {"fold.cx", "fold.cy", "fold.seam", "safe.cx", "safe.cy", "safe.hw", "safe.hh",
                 "safe.tcx", "safe.tcy", "safe.thw", "safe.thh", "safe.on", "safe.ton", "calm.zoom"}
    assert not (set(exposed.EXPOSED) & forbidden)

def test_group_membership_is_total():
    """Every exposed parameter must be in exactly one group (A-D) so the controller layout is derived."""
    seen = [p for g in exposed.GROUPS.values() for p in g]
    assert sorted(seen) == sorted(exposed.EXPOSED)
```

**Step 2: Run it, verify it fails**

Run: `cd tools/kaleido && uv run pytest tests/test_gpu_exposed.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'gpu'` (or `exposed`).

**Step 3: Implement**

```python
# tools/kaleido/gpu/exposed.py
"""Which kaleido parameters get a hardware control, in four groups.

The list is the single source of truth: gen_uniforms.py emits the GLSL declarations, the
harness reads it, and the Chataigne mapping table is generated from it. See live-kaleido.md §9.
Order matters only for the GLSL block, so keep group order stable.
"""

GROUPS = {
    "A_fold":     ["fold.n", "fold.rot", "fold.soft"],
    "B_warp":     ["warp.amp", "warp.freq", "warp.speed", "warp.oct"],
    "C_drift":    ["wedge.rot", "wedge.scale", "wedge.hue", "wedge.shift", "wedge.freq"],
    "D_calm":     ["safe.wobble", "safe.feather", "safe.power", "core.radius"],
}

EXPOSED = [p for g in GROUPS.values() for p in g]


def glsl_name(name: str) -> str:
    """GLSL identifiers cannot contain dots: fold.n -> fold_n."""
    return name.replace(".", "_")
```

**Step 4: Run the tests**

Run: `uv run pytest tests/test_gpu_exposed.py -v`
Expected: 4 passed.

**Step 5: Commit**

```bash
git add tools/kaleido/gpu/exposed.py tools/kaleido/tests/test_gpu_exposed.py
git commit -m "feat(kaleido): the exposed-parameter list for the live port"
```

---

## Task 2: The uniform generator

**Objective:** emit the GLSL `uniform float` block and a JSON name table from `exposed.py` +
`params.DEFAULTS`, with the defaults checked against the source of truth.

**Files:**
- Create: `tools/kaleido/gpu/gen_uniforms.py`
- Create (generated): `tools/kaleido/gpu/generated/uniforms.glsl`
- Create (generated): `tools/kaleido/gpu/generated/uniforms.json`
- Test: `tools/kaleido/tests/test_gpu_uniforms.py`

**Step 1: Write the failing test**

```python
# tools/kaleido/tests/test_gpu_uniforms.py
import json, pathlib, re
from kaleido import params as pm
from gpu import exposed, gen_uniforms

GEN = pathlib.Path(__file__).resolve().parent.parent / "gpu" / "generated"

def test_glsl_block_declares_one_uniform_per_exposed_parameter():
    text = (GEN / "uniforms.glsl").read_text()
    found = re.findall(r"uniform float (\w+);", text)
    assert found == [exposed.glsl_name(n) for n in exposed.EXPOSED]

def test_json_defaults_match_params_defaults():
    table = json.loads((GEN / "uniforms.json").read_text())
    flat = {k: v for g in pm.DEFAULTS.values() if isinstance(g, dict) for k, v in g.items()}
    for entry in table["uniforms"]:
        name = entry["name"]
        assert entry["default"] == float(pm.DEFAULTS[name.split(".")[0]][name.split(".")[1]]), name

def test_generator_is_idempotent():
    before = (GEN / "uniforms.glsl").read_text()
    gen_uniforms.main()
    assert (GEN / "uniforms.glsl").read_text() == before
```

**Step 2: Run it, verify it fails**

Run: `uv run pytest tests/test_gpu_uniforms.py -v`
Expected: FAIL — missing `gpu/generated/uniforms.glsl`.

**Step 3: Implement**

```python
# tools/kaleido/gpu/gen_uniforms.py
"""Generate the GLSL uniform block and a name table from params.NAMES + exposed.EXPOSED.

Run:  uv run python -m gpu.gen_uniforms     (writes gpu/generated/)
The generated files are committed so the shader can be opened in Vimix without a build step;
the idempotence test keeps them honest.
"""

import json
import pathlib

from kaleido import params as pm
from gpu import exposed

OUT = pathlib.Path(__file__).resolve().parent / "generated"
GLSL_HEADER = "// GENERATED by gpu/gen_uniforms.py from kaleido/params.py — do not edit by hand.\n"


def _default(name: str) -> float:
    group, key = name.split(".")
    value = pm.DEFAULTS[group][key]
    if value is None:
        raise ValueError(f"{name} has no numeric default; resolve it in the shader instead")
    return float(value)


def main() -> None:
    OUT.mkdir(exist_ok=True)
    lines = [GLSL_HEADER]
    table = {"uniforms": [], "groups": exposed.GROUPS}
    for name in exposed.EXPOSED:
        g = exposed.glsl_name(name)
        d = _default(name)
        lines.append(f"uniform float {g} = {d:.6f};   // {name}\n")
        table["uniforms"].append({"name": name, "glsl": g, "default": d})
    (OUT / "uniforms.glsl").write_text("".join(lines))
    (OUT / "uniforms.json").write_text(json.dumps(table, indent=2) + "\n")


if __name__ == "__main__":
    main()
```

**Step 4: Generate and test**

Run: `uv run python -m gpu.gen_uniforms && uv run pytest tests/test_gpu_uniforms.py -v`
Expected: 3 passed.

**Step 5: Commit**

```bash
git add tools/kaleido/gpu/gen_uniforms.py tools/kaleido/gpu/generated/ tools/kaleido/tests/test_gpu_uniforms.py
git commit -m "feat(kaleido): generate GLSL uniforms from params.py"
```

> **Note for the implementer:** `warp.oct` defaults to 3 but is used as an octave *count*; keep it a
> float uniform and let `fbm3`'s fractional-octave fade handle continuity (it already does — see
> `noise.py:73-87`).

---

## Task 3: The Vimix preamble fixture and the harness skeleton

**Objective:** render *something* through the same preamble Vimix uses, from Python, to a PNG.

**Files:**
- Create: `tools/kaleido/gpu/vimix_preamble.glsl`
- Create: `tools/kaleido/gpu/harness.py`
- Test: `tools/kaleido/tests/test_gpu_harness.py`

**Step 1: Write the preamble fixture verbatim**

Copy this **exactly** (it is Vimix's header from `src/Filter/ImageFilter.cpp`; see E Appendix B1).
Record the source revision in a comment. If Vimix changes it, update this file and re-run parity.

```glsl
// Copied verbatim from vimix src/Filter/ImageFilter.cpp (master, read 2026-11-25).
// Vimix prepends this to every 'Custom shader' filter. The harness must use the same text,
// or parity is being measured against a different host.
#version 330 core
out vec4 FragColor;
in vec4 vertexColor;
in vec2 vertexUV;
vec3 iChannelResolution[2];
uniform mat4      iTransform;
uniform vec3      iResolution;
uniform sampler2D iChannel0;
uniform sampler2D iChannel1;
uniform float     iTime;
uniform float     iTimeDelta;
uniform int       iFrame;
uniform vec4      iDate;
uniform vec4      iMouse;

// ---- harness-only: Vimix's footer, reproduced ----
void main() {
    iChannelResolution[0] = vec3(textureSize(iChannel0, 0), 0.f);
    iChannelResolution[1] = vec3(textureSize(iChannel1, 0), 0.f);
    vec4 texcoord = iTransform * vec4(vertexUV.x, vertexUV.y, 0.0, 1.0);
    mainImage( FragColor, texcoord.xy * iResolution.xy );
}
```

**Step 2: Write the failing test**

```python
# tools/kaleido/tests/test_gpu_harness.py
import numpy as np
from gpu.harness import render

PASSTHROUGH = """
uniform float tint = 0.25;
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    vec2 uv = fragCoord.xy / iResolution.xy;
    fragColor = texture(iChannel0, uv) * vec4(1.0, tint, 1.0, 1.0);
}
"""

def test_renders_the_input_made_greenish(tmp_path):
    src = np.zeros((8, 8, 3), dtype=np.uint8); src[:, :, 0] = 200; src[:, :, 1] = 200
    out = render(PASSTHROUGH, src, width=8, height=8, uniforms={})
    assert out.shape == (8, 8, 3)
    assert abs(int(out[4, 4, 1]) - 50) <= 2    # 200 * 0.25
```

**Step 3: Run it, verify it fails**

Run: `uv run pytest tests/test_gpu_harness.py -v`
Expected: FAIL — no module `gpu.harness`.

**Step 4: Implement the harness**

```python
# tools/kaleido/gpu/harness.py
"""A headless host for the same .glsl Vimix runs.

~150 lines by design: one context, one program, one quad, one texture in, one array out.
Prepend gpu/vimix_preamble.glsl, then the shader text (no #version of its own), then the
generated uniforms, then the shader source. Feed uniforms by name from gpu/generated/uniforms.json.
"""

import pathlib

import moderngl
import numpy as np

HERE = pathlib.Path(__file__).resolve().parent
PREAMBLE = (HERE / "vimix_preamble.glsl").read_text()

VERTEX = """#version 330 core
in vec2 in_pos;
out vec2 vertexUV;
void main() { vertexUV = in_pos * 0.5 + 0.5; gl_Position = vec4(in_pos, 0.0, 1.0); }
"""


def _context() -> moderngl.Context:
    return moderngl.create_standalone_context(require=330)


def compile_program(ctx, shader_text: str) -> moderngl.Program:
    """Build the program the way Vimix does: preamble, then the shader's own source."""
    uniforms = (HERE / "generated" / "uniforms.glsl").read_text()
    fragment = PREAMBLE.replace(
        "// ---- harness-only: Vimix's footer, reproduced ----", uniforms + "\n"
    ) + shader_text
    return ctx.program(vertex_shader=VERTEX, fragment_shader=fragment)


def render(shader_text: str, source: np.ndarray, width: int, height: int,
           uniforms: dict, time: float = 0.0, ctx=None) -> np.ndarray:
    """Render one frame. `source` is HxWx3 uint8; returns HxWx3 uint8."""
    ctx = ctx or _context()
    prog = compile_program(ctx, shader_text)

    texture = ctx.texture(source.shape[1::-1], 3, source.tobytes())
    texture.build_mipmaps()                      # Task 12 needs this; harmless here

    vbo = ctx.buffer(np.array([-1, -1, 3, -1, -1, 3], dtype="f4").tobytes())
    vao = ctx.vertex_array(prog, [(vbo, "2f", "in_pos")])
    fbo = ctx.simple_framebuffer((width, height))

    prog["iChannel0"] = 0
    prog["iResolution"].value = (float(width), float(height), 1.0)
    prog["iTransform"].write(np.eye(4, dtype="f4").tobytes())
    prog["iTime"].value = float(time)
    prog["iFrame"].value = 0
    for name, value in uniforms.items():
        prog[name].value = float(value)

    texture.use(0)
    fbo.use()
    vao.render(moderngl.TRIANGLES)
    raw = fbo.read(components=3, alignment=1)
    return np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)[::-1]
```

**Step 5: Run the test**

Run: `uv run pytest tests/test_gpu_harness.py -v`
Expected: 1 passed. If the program fails to link, the error text contains the GLSL log — read it, do
not guess.

**Step 6: Commit**

```bash
git add tools/kaleido/gpu/vimix_preamble.glsl tools/kaleido/gpu/harness.py tools/kaleido/tests/test_gpu_harness.py
git commit -m "feat(kaleido): headless harness running the same preamble Vimix uses"
```

---

## Task 4: The noise port (the first real parity test)

**Objective:** port `noise.py` to GLSL and prove the integer hash reproduces the CPU field. E measured
2.5e-6; the tolerance here is looser so it fails loudly on a real mistake.

**Files:**
- Create: `tools/kaleido/gpu/kaleido.glsl`
- Test: `tools/kaleido/tests/test_gpu_noise.py`

**Step 1: Write the failing test**

```python
# tools/kaleido/tests/test_gpu_noise.py
import numpy as np
from kaleido.noise import fbm3
from gpu.harness import render

PROBE = """
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    // encode: x,y,z and octaves/seed are packed into the source image's first rows by the caller
    vec2 t = fragCoord.xy;
    vec3 p = texelFetch(iChannel0, ivec2(t), 0).xyz * 40.0 - 20.0;
    float oct = texelFetch(iChannel1, ivec2(t), 0).x;
    float v = fbm3(p, oct, 0);
    fragColor = vec4(0.5 + 0.5 * v, 0.0, 0.0, 1.0);
}
"""

def test_fbm_matches_cpu_within_tolerance():
    rng = np.random.default_rng(7)
    pts = rng.uniform(-20, 20, size=(64, 64, 3)).astype(np.float32)
    src = ((pts + 20.0) / 40.0 * 255.0).astype(np.uint8)
    for octaves in (1.0, 2.0, 3.0):
        # second channel image carrying the octave count
        ...
```

> **Implementer note:** `iChannel1` is not bound by the harness yet. Simplest correct version: render
> one octave count at a time with the count as a **uniform** (`uniform float probe_oct;` injected in
> the shader under test) instead of a second texture. Do that — the point of this task is the hash,
> not the plumbing.

**Corrected, minimal test:**

```python
# tools/kaleido/tests/test_gpu_noise.py
import numpy as np
from kaleido.noise import fbm3
from gpu.harness import render

PROBE = """
uniform float probe_oct = 3.0;
void mainImage(out vec4 fragColor, in vec2 fragCoord) {
    vec3 p = texelFetch(iChannel0, ivec2(fragCoord.xy), 0).xyz * 40.0 - 20.0;
    fragColor = vec4(0.5 + 0.5 * fbm3(p, probe_oct, 0), 0.0, 0.0, 1.0);
}
"""

def test_fbm_matches_cpu_within_tolerance():
    rng = np.random.default_rng(7)
    pts = rng.uniform(-20, 20, size=(64, 64, 3))
    src = np.clip((pts + 20.0) / 40.0 * 255.0, 0, 255).astype(np.uint8)
    for octaves in (1.0, 2.0, 3.0):
        out = render(PROBE, src, 64, 64, {"probe_oct": octaves}).astype(np.float64)
        gpu = (out[:, :, 0] / 255.0) * 2.0 - 1.0
        decode = (np.floor(src / 255.0 * 40.0 * 255.0 + 0.5) / 255.0)  # must match the encoding above
        ...
        cpu = np.array([fbm3(*p * 40.0 - 20.0, octaves, 0) for p in decode.reshape(-1, 3)])
        assert np.abs(gpu.ravel() - cpu).max() < 1e-2
```

**Step 2: Run it, verify it fails** (no `fbm3` in the shader yet)
Run: `uv run pytest tests/test_gpu_noise.py -v` → FAIL, GLSL compile error naming `fbm3`.

**Step 3: Port `noise.py` to `gpu/kaleido.glsl`**

Transliterate `noise.py:11-87` exactly. Required details, all load-bearing:

- Hash: `uint h = uint(i)*374761393u + uint(j)*668265263u + uint(k)*1274126177u + uint(seed)*2147483647u;`
  then `h = ((h ^ (h >> 13u)) * 1274126177u); h = h ^ (h >> 16u); return h % 12u;` — **uint, not int**.
  GLSL uint multiply wraps by definition, which is the `& 0xFFFFFFFF` in the Python.
- The 12 gradients as a `const vec3 G[12]` array, in the same order as `_G` (`noise.py:11-18`).
- `simplex3` and `fbm3` as direct transliterations; `fbm3`'s fractional-octave fade
  (`w = min(1.0, octaves - o)`) is what makes `warp.oct` continuous — do not "simplify" it away.
- `float` throughout; no `int` arithmetic except the hash and the simplex corner selection.

**Step 4: Run and iterate until it passes**

Run: `uv run pytest tests/test_gpu_noise.py -v`
Expected: PASS with max error well under 1e-2 (E measured 2.5e-6; if you see ~1e-3 the hash is right and
the *encoding* in the test is sloppy — fix the test, not the shader).

**Step 5: Commit**

```bash
git add tools/kaleido/gpu/kaleido.glsl tools/kaleido/tests/test_gpu_noise.py
git commit -m "feat(kaleido): GLSL port of the integer-hash simplex noise, parity-tested"
```

---

## Tasks 5–10: the map, in the order the CPU computes it

Each task is the same shape: a CPU/GPU comparison test against the repo's own functions, then the
transliteration. **Do not reorder** — each depends on the previous stage's values being right.

Common test scaffolding (write once in `tests/_gpu_ref.py`): build the CPU reference with
`kaleido.mapping.build_maps` and `kaleido.params.resolve` at a small size, e.g.

```python
from kaleido import params as pm
from kaleido.mapping import build_maps
import numpy as np

def cpu_maps(width, height, overrides: dict, seed=0, src_w=1024, src_h=576):
    p = pm.load_preset(None)
    for k, v in overrides.items():
        pm.set_path(p, k, v)
    P, flat = pm.resolve(p, aspect=width / height)
    out = np.zeros((height, width, 8))
    build_maps(width, height, P, seed, src_w, src_h, out)
    return out, flat
```

| Task | Stage | CPU reference | Pass criterion |
|---|---|---|---|
| **5** | screen coords + calm zone (`m`, `m_tone`) | `mapping.py:121-131`, `box_d`, `calm_mask` | `m`/`m_tone` max abs error < 1e-5 at 320×180 |
| **6** | curl warp + `wedge_x` + `fold_angle` | `:136-170`, `:197-198` | u/v median < 0.05 px, max < 1.0 px |
| **7** | per-wedge drift (5 fBm) | `:172-187` | u/v median < 0.05 px, max < 1.5 px; and with `wedge.hue=0, wedge.rot=0, wedge.scale=0, wedge.shift=0` the output must be **exactly** periodic in theta (assert with a rotation-invariance test) |
| **8** | core disc | `:189-211` | `core.radius=0.3`: u/v median < 0.05 px; `core.radius=0`: bit-identical to task 7's output |
| **9** | frame mode (`fold.mode=frame`) | `:144-156, 200-203` | u/v median < 0.1 px, max < 2.0 px (it carries an extra `atan`+`sqrt`) |
| **10** | source sample + hue + grade (per-pixel parts only) | `render_cpu.py:116-141`, `grade.py:74-140` | whole-frame mean < 4/255, p99 < 32/255 |

**Task 6 carries one deliberate divergence — put it in the shader, not the CPU:** `fold_angle` uses
`asin`; this GPU's `asin` is its least accurate transcendental (3.9e-4 vs `atan2`'s 2.9e-6) and it
accounts for essentially all the map error (E A5). In GLSL, compute it as

```glsl
// equivalent to asin(c*sin(u)) for |c*sin(u)| <= 1, but through atan:
float s_arg = c * sin(0.5 * PI * x);
float s = atan(s_arg, sqrt(max(1.0 - s_arg * s_arg, 0.0))) / asin(c);
```

Leave the Python alone; the two formulas agree in exact arithmetic, so parity *improves* and the CPU
stays the reference. Add a comment saying so.

---

## Task 11: `mix` and `mix_shape`

**Objective:** the shaped original-vs-folded mix from `live-kaleido.md` §6.

**Files:** modify `gpu/kaleido.glsl`; test `tests/test_gpu_mix.py`.

- `uniform float mix_amount = 0.0;` (excluded from `EXPOSED` — it is an instrument control but not a fold
  parameter; add it to `exposed.py` under a fifth group `E_mix` if the controller has room).
- `uniform float mix_shape = 0.0;` — 0 flat, 1 by calm mask, 2 by radius, 3 by superellipse wipe.
- Test: `mix_amount=0` → output equals the unfolded source exactly (bit-exact); `mix_amount=1` →
  equals the folded output; `mix_shape=1` → pixels with `m > 0.9` are folded and `m < 0.1` are not.

---

## Task 12: Anti-aliasing (the gate that decides the architecture)

**Objective:** implement the best available footprint strategy and measure it (G3 in `live-kaleido.md` §10).

**Step 1: Find out whether mips exist in Vimix.** You cannot test this without Vimix. **Do this instead:**
implement **both** and pick per host.

**Step 2: Derivative route** (used when the input has mips — the harness can build them)

```glsl
vec2 ddx = dFdx(uv), ddy = dFdy(uv);
float lod = 0.5 * log2(max(dot(ddx, ddx), dot(ddy, ddy)) + 1e-8);
vec3 c = textureLod(iChannel0, uv / iChannelRes, lod).rgb;
```

**Step 3: Analytic 3-tap fallback** (used when it does not): evaluate the cheap map at `p`,
`p + (1/W, 0)`, `p + (0, 1/H)` with `warp.oct` forced to 1, take the Jacobian, choose a LOD, and blend
two bilinear taps. Budget: ~3× the cheap map (E §3.7).

**Step 4: Test both against the CPU whole-image reference.** Pass: mean < 4/255 **and** p99 < 32/255 on
a hard-edged synthetic frame (colour bars). Record both rows in `gpu/ACCEPTANCE.md`.
If neither passes, take strategy 3 from the design (host-side Half+Blur prefilter) and record the
deviation — that is a legitimate outcome, not a failure of the plan.

---

## Task 13: Continuity sweeps against the shader

**Objective:** the shader honours property 8. Mirror `tests/test_continuity.py`.

For each parameter in `exposed.EXPOSED`, render at 640×360 at 21 evenly spaced values across the range
used in `live-kaleido.md` §9, and assert that the maximum per-pixel change between consecutive renders is
below a fixed threshold (start with 8/255 mean, tighten after measuring). `fold.n` and `warp.oct` are the
two that will fail if the fractional handling was flattened.

Run: `uv run pytest tests/test_gpu_continuity.py -v`
Expected: 18 passed (one per exposed parameter).

---

## Task 14: Acceptance record — close G1

**Objective:** walk `live-kaleido.md` §1 property by property and write down pass/fail with the number.

**Files:** create `tools/kaleido/gpu/ACCEPTANCE.md`.

For each of the eight properties: the technique used, the test that checks it, the measured number, and
pass/fail. Then the benchmark:

```bash
uv run python -m gpu.bench --width 1920 --height 1080 --oct 1 2 3 4 --iters 60
```

Expected (E A6 measured these on this box): 5.5 / 6.4 / 7.1 / 8.0 ms. If the port comes in more than
30% slower, find out why before adding features — the budget is the design.

Commit. **G1 is now decisionable by Ryan**: ≤16.7 ms and p99 ≤32/255 → proceed to Vimix.

---

## Task 15: Vimix integration (needs Ryan; the agent must not install Vimix)

**Objective:** the shader runs on a Clone with uniforms driven over OSC, holding frame rate.

**Files:** create `tools/kaleido/gpu/vimix-session.md` (the exact click-path + OSC addresses) and
`tools/kaleido/gpu/osc_drive.py` (a tiny sender for rehearsal: `--uniform fold_n=7.2 --rate 50`).

Steps for Ryan, documented not executed:

1. Install Vimix (Flathub/Snap/apt) — pin and record the version.
2. New source from the video; create a **Clone** of it; set the Clone's filter to **Custom shader**;
   paste `gpu/generated/uniforms.glsl` + `gpu/kaleido.glsl`, Build.
3. Rename the Clone `kaleido` (a rename persists in the session; an alias does not) and address it as
   `/vimix/kaleido/uniform sf fold_n 7.2`.
4. Run `uv run python -m gpu.osc_drive --target 127.0.0.1:7000 --clone kaleido --rate 50` and sweep
   `fold_n` 2→12.
5. Report: fps at 1080p, whether the OSC monitor shows lag, and whether `dFdx` compiled (if the shader
   fails on `dFdx`, that is G3's answer — switch the shader to the 3-tap fallback and retry).

**Pass (G2):** steady ≥55 fps at 1080p with 18 uniforms at 50 Hz for 60 s.

---

## Task 16: The Chataigne mapping table (generated, not hand-typed)

**Objective:** turn `gpu/generated/uniforms.json` into the mapping specification, so the surface can be
authored by an agent or by hand.

**Files:** create `tools/kaleido/gpu/gen_chataigne.py`, output `gpu/generated/chataigne-mappings.md`.

For each uniform: MIDI CC (assigned from `exposed.GROUPS`, one CC per parameter starting at 21), a range
and curve per group (A/B/C/D → the ranges in `live-kaleido.md` §9), the smoothing filter (One Euro for
continuous, Crop dead-zone on framing controls), and the exact OSC command
`/vimix/kaleido/uniform` with arguments `s "<glsl_name>"`, `f <value>`.

Then the coupling section, per `live-kaleido.md` §3: **different ranges ⇒ separate Mappings** (one knob
driving `fold_n`, `fold_seam`, `rot_speed` and Vimix `alpha` is four mappings on the same CC), and note
the `sf` argument-linking caveat (verify once in the GUI which argument takes the mapping value).

The agent may **not** drive Chataigne's MCP server without Ryan present — it is a live app on his
machine. Deliver the spec and the literal call sequence (C §7.4 has the verified tool names and the
`organic_batch` shape); Ryan runs it.

---

## Definition of done

- `uv run pytest tests/test_gpu_*.py` green, including parity, continuity and the golden frame.
- `gpu/ACCEPTANCE.md` records all eight properties with numbers and an explicit pass/fail.
- `gpu/bench` reproduces the frame-time budget within 30% of E's measurements.
- `gpu/generated/` and `gpu/kaleido.glsl` together are everything Vimix needs — no Python to run the
  instrument.
- The CPU path is untouched: `git diff --stat` shows no changes under `kaleido/`.
- Ryan has: the design (`live-kaleido.md`), this plan, the shader, the acceptance record, and the
  Chataigne mapping spec. Nothing is pushed.
