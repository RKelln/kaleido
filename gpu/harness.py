"""A headless host for the same shader text Vimix runs.

One EGL context, Vimix's own preamble and footer (gpu/vimix_preamble.glsl), one full-screen
triangle, one source texture in, one array out. Used by the parity/continuity tests, the
benchmark and `kaleido-gpu still`. The live window (gpu/live.py) reuses compile_program().

Sources go in top-down (numpy/cv2 order) and are flipped on upload, so in GL the texture is
bottom-up like a Vimix framebuffer, and the shader's y convention is the same in both hosts.
"""

from __future__ import annotations

from pathlib import Path

import moderngl
import numpy as np

HERE = Path(__file__).resolve().parent
_PRE = (HERE / "vimix_preamble.glsl").read_text()
HEADER = _PRE.split("//@@HEADER\n", 1)[1].split("//@@FOOTER\n", 1)[0]
FOOTER = _PRE.split("//@@FOOTER\n", 1)[1]

VERTEX = """#version 330 core
in vec2 in_pos;
out vec2 vertexUV;
out vec4 vertexColor;
void main() {
    vertexUV = in_pos * 0.5 + 0.5;
    vertexColor = vec4(1.0);
    gl_Position = vec4(in_pos, 0.0, 1.0);
}
"""


def create_context(standalone: bool = True) -> moderngl.Context:
    if standalone:
        return moderngl.create_standalone_context(require=330, backend="egl")
    return moderngl.create_context(require=330)


def fragment_source(shader_text: str) -> str:
    """What Vimix compiles: header + the filter's code + footer."""
    return HEADER + shader_text + "\n" + FOOTER


def compile_program(ctx: moderngl.Context, shader_text: str) -> moderngl.Program:
    return ctx.program(vertex_shader=VERTEX, fragment_shader=fragment_source(shader_text))


def set_uniforms(prog: moderngl.Program, values: dict) -> None:
    for name, v in values.items():
        if name in prog:  # the compiler drops unused uniforms; that is not an error
            prog[name].value = float(v)


class Host:
    """Renders shader text over a source image. Programs and textures are cached."""

    def __init__(self, ctx: moderngl.Context | None = None):
        self.ctx = ctx or create_context()
        self._progs: dict[str, moderngl.Program] = {}
        self._vbo = self.ctx.buffer(np.array([-1, -1, 3, -1, -1, 3], dtype="f4").tobytes())
        self._vaos: dict[int, moderngl.VertexArray] = {}
        self._tex = None
        self._tex_key = None
        self._fbos: dict = {}

    def program(self, shader_text: str) -> moderngl.Program:
        prog = self._progs.get(shader_text)
        if prog is None:
            prog = compile_program(self.ctx, shader_text)
            self._progs[shader_text] = prog
        return prog

    def source(self, rgb: np.ndarray, mipmaps: bool = True, srgb: bool = False) -> moderngl.Texture:
        """Upload HxWx3 uint8 (top-down). Re-uploads only when the array or settings change."""
        key = (id(rgb), rgb.shape, mipmaps, srgb)
        if self._tex is not None and self._tex_key == key:
            return self._tex
        if self._tex is not None:
            self._tex.release()
        h, w = rgb.shape[:2]
        data = np.ascontiguousarray(rgb[::-1])
        if srgb:
            tex = self.ctx.texture((w, h), 3, data.tobytes(), alignment=1, internal_format=0x8C41)  # GL_SRGB8
        else:
            tex = self.ctx.texture((w, h), 3, data.tobytes(), alignment=1)
        tex.repeat_x = tex.repeat_y = False
        if mipmaps:
            tex.build_mipmaps()
            tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR)
        else:
            tex.filter = (moderngl.LINEAR, moderngl.LINEAR)
        self._tex, self._tex_key = tex, key
        return tex

    def _fbo(self, w: int, h: int, dtype: str):
        key = (w, h, dtype)
        if key not in self._fbos:
            rb = self.ctx.renderbuffer((w, h), 4, dtype=dtype)
            self._fbos[key] = self.ctx.framebuffer(color_attachments=[rb])
        return self._fbos[key]

    def render(self, shader_text: str, src: np.ndarray, width: int, height: int, uniforms: dict | None = None,
               time: float = 0.0, frame: int = 0, mipmaps: bool = True, srgb: bool = False,
               dtype: str = "f1", read: bool = True, components: int = 3):
        """One frame. Returns HxWxC (uint8 for dtype 'f1', float32 for 'f4'), top-down."""
        prog = self.program(shader_text)
        tex = self.source(src, mipmaps, srgb)
        vao = self._vaos.get(id(prog))
        if vao is None:
            vao = self.ctx.vertex_array(prog, [(self._vbo, "2f", "in_pos")])
            self._vaos[id(prog)] = vao
        fbo = self._fbo(width, height, dtype)
        for name, value in (("iResolution", (float(width), float(height), 1.0)), ("iTime", float(time)),
                            ("iTimeDelta", 1.0 / 60.0), ("iFrame", int(frame)), ("iChannel0", 0)):
            if name in prog:
                prog[name].value = value
        if "iTransform" in prog:
            prog["iTransform"].write(np.eye(4, dtype="f4").tobytes())
        set_uniforms(prog, uniforms or {})
        tex.use(0)
        fbo.use()
        fbo.viewport = (0, 0, width, height)
        vao.render(moderngl.TRIANGLES)
        if not read:
            return None
        raw = fbo.read(components=components, alignment=1, dtype=dtype)
        arr = np.frombuffer(raw, dtype=np.uint8 if dtype == "f1" else np.float32).reshape(height, width, components)
        return arr[::-1].copy()

    def finish(self) -> None:
        self.ctx.finish()
