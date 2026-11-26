"""kaleido-live: the shader in a window, on an image, a video or a camera, driven over OSC.

    uv run kaleido-live IMAGE_OR_VIDEO [--fullscreen] [--port 9000] [-p frost] [--look art]
    uv run kaleido-live --camera 0

The same shader text as the Vimix filter (gpu/kaleido.glsl behind gpu/gen_shader.py's
declarations, behind Vimix's own preamble), so what you rehearse here is what Vimix shows.
This host adds what a fragment shader cannot do by itself:
  - smoothing per control (one-pole, time constants from gpu/spec.py; --smooth 0 disables)
  - warp.speed integrated into a phase, so changing the speed never jumps the warp
  - mipmapped sRGB source textures (gamma-correct filtering), decode on a thread, newest frame wins
  - hot reload: edit gpu/kaleido.glsl or gpu/spec.py and the shader recompiles

OSC in (UDP, default port 9000), any of:
  /kaleido/<name> f            e.g. /kaleido/fold_n 7.2   (GLSL names: fold_n, warp_amp, fold_mix, ...)
  /vimix/<anything>/uniform sf <name> <value> [ms]   the exact message Vimix takes, so one
                                                     Chataigne project can drive either host
  /kaleido/reset               controls back to the preset
  /kaleido/snap [path]         save the next frame as a PNG
  /kaleido/fullscreen          toggle fullscreen
Keys: Esc/Q quit, F fullscreen, Space pause, M fold<->original, 0-3 mix shape, R reset,
      S save a PNG, [ ] fold.n -/+ 1, H print the current values, C hub follows the mouse.
Mouse: drag (left button) moves the hub, right click recentres it, scroll zooms.
"""

from __future__ import annotations

import argparse
import math
import queue
import sys
import threading
import time
from pathlib import Path

import cv2
import numpy as np

from . import gen_shader, spec
from .harness import compile_program

HERE = Path(__file__).resolve().parent
# texcoord = iTransform * (u, v, 0, 1): v -> 1 - v (column-major, as GL reads it)
FLIP_Y = np.array([[1, 0, 0, 0], [0, -1, 0, 0], [0, 0, 1, 0], [0, 1, 0, 1]], dtype="f4")
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpg", ".mpeg", ".gif"}


# ------------------------------------------------------------------ source

class Source:
    """Frames as top-down RGB uint8, produced on a thread; get() returns the newest or None."""

    def __init__(self, path: str | None, camera: int | None, max_side: int = 2048):
        self.max_side = max_side
        self.paused = False
        self._q: queue.Queue = queue.Queue(maxsize=2)
        self._stop = threading.Event()
        self.still = None
        self.fps = 30.0
        if camera is None and path and Path(path).suffix.lower() not in VIDEO_EXT:
            im = cv2.imread(path, cv2.IMREAD_COLOR)
            if im is None:
                raise SystemExit(f"cannot read {path}")
            self.still = self._prep(im)
            return
        self.cap = cv2.VideoCapture(camera if camera is not None else path)
        if not self.cap.isOpened():
            raise SystemExit(f"cannot open {'camera %d' % camera if camera is not None else path}")
        self.fps = self.cap.get(cv2.CAP_PROP_FPS) or 30.0
        self.is_file = camera is None
        self.drops = 0
        self._t = threading.Thread(target=self._run, daemon=True)
        self._t.start()

    def _prep(self, bgr: np.ndarray) -> np.ndarray:
        h, w = bgr.shape[:2]
        if max(h, w) > self.max_side:
            k = self.max_side / max(h, w)
            bgr = cv2.resize(bgr, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA)
        return np.ascontiguousarray(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))  # top-down, as Vimix

    def _run(self) -> None:
        period = 1.0 / max(self.fps, 1.0)
        next_t = time.perf_counter()
        while not self._stop.is_set():
            if self.paused:
                time.sleep(0.02)
                next_t = time.perf_counter()
                continue
            ok, frame = self.cap.read()
            if not ok:
                if self.is_file:
                    self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)  # loop
                    continue
                time.sleep(0.01)
                continue
            frame = self._prep(frame)
            try:
                self._q.put_nowait(frame)
            except queue.Full:  # the renderer is behind: drop the oldest, newest wins
                try:
                    self._q.get_nowait()
                    self.drops += 1
                except queue.Empty:
                    pass
                self._q.put_nowait(frame)
            if self.is_file:  # pace files at their own rate; cameras pace themselves
                next_t += period
                delay = next_t - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                else:
                    next_t = time.perf_counter()

    def get(self):
        if self.still is not None:  # an image is uploaded once
            s, self.still = self.still, None
            self.done = True
            return s
        if getattr(self, "done", False):
            return None
        frame = None
        try:
            while True:
                frame = self._q.get_nowait()
        except queue.Empty:
            pass
        return frame

    def close(self) -> None:
        self._stop.set()


# ------------------------------------------------------------------ controls

class Controls:
    """Target values (set by OSC/keys) and smoothed values (what the shader gets)."""

    def __init__(self, defaults: dict[str, float], smooth_scale: float):
        self.defaults = dict(defaults)
        self.target = dict(defaults)
        self.value = dict(defaults)
        self.tau = {c.glsl: c.smooth * smooth_scale for c in spec.CONTROLS}
        self.lock = threading.Lock()
        self.phase = 0.0  # integrated warp.speed
        self.fullscreen = False  # set by /kaleido/fullscreen (a toggle request)
        self.snap = False  # set by /kaleido/snap [path]

    def set(self, name: str, v: float) -> bool:
        if name not in self.target:
            return False
        with self.lock:
            self.target[name] = float(v)
        return True

    def reset(self) -> None:
        with self.lock:
            self.target = dict(self.defaults)

    def step(self, dt: float) -> dict[str, float]:
        with self.lock:
            for k, t in self.target.items():
                tau = self.tau.get(k, 0.0)
                if tau <= 0 or k in ("mix_shape", "warp_phase"):
                    self.value[k] = t
                else:
                    self.value[k] += (t - self.value[k]) * (1.0 - math.exp(-dt / tau))
            out = dict(self.value)
        self.phase += out.get("warp_speed", 0.0) * dt
        # Chataigne (chataigne/osc_warp.js) integrates the speed itself and sends warp_phase; add ours
        out["warp_phase"] = self.phase + out.get("warp_phase", 0.0)
        out["warp_speed"] = 0.0  # the phase carries it; the shader's time*speed term is for Vimix
        return out


def start_osc(controls: Controls, port: int, verbose: bool):
    from pythonosc.dispatcher import Dispatcher
    from pythonosc.osc_server import ThreadingOSCUDPServer

    def kaleido(addr, *args):
        name = addr.rsplit("/", 1)[-1]
        if name == "reset":
            controls.reset()
        elif name == "fullscreen":
            controls.fullscreen = True  # a toggle; done on the window thread
        elif name == "snap":
            controls.snap = args[0] if args and isinstance(args[0], str) else True
        elif args and not controls.set(name, args[0]) and verbose:
            print(f"osc: unknown control {name}", file=sys.stderr)

    def vimix(addr, *args):
        if addr.endswith("/uniform") and len(args) >= 2 and isinstance(args[0], str):
            if not controls.set(args[0], args[1]) and verbose:
                print(f"osc: unknown uniform {args[0]}", file=sys.stderr)

    d = Dispatcher()
    d.map("/kaleido/*", kaleido)
    d.map("/vimix/*", vimix)
    if verbose:
        d.set_default_handler(lambda addr, *a: print(f"osc: ignored {addr} {a}", file=sys.stderr))
    server = ThreadingOSCUDPServer(("0.0.0.0", port), d)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ------------------------------------------------------------------ window

def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("source", nargs="?", help="image or video file")
    ap.add_argument("--camera", type=int, help="camera index instead of a file")
    ap.add_argument("-p", "--preset")
    ap.add_argument("--look", default="art", choices=["art", "slide", "flatten"])
    ap.add_argument("--set", action="append", default=[], metavar="group.name=value")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--port", type=int, default=9000, help="OSC listen port")
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--monitor", type=int, default=0, help="monitor index for --fullscreen")
    ap.add_argument("--size", default="1280x720", help="window size")
    ap.add_argument("--aa", default="taps", choices=list(gen_shader.AA_MODES))
    ap.add_argument("--smooth", type=float, default=1.0, help="scale all smoothing times (0 = off)")
    ap.add_argument("--max-source", type=int, default=2048, help="downscale sources larger than this")
    ap.add_argument("--no-vsync", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--duration", type=float, help="quit after this many seconds (for tests)")
    a = ap.parse_args(argv)
    if not a.source and a.camera is None:
        ap.error("give an image/video file or --camera N")

    import glfw
    import moderngl

    p = gen_shader.build_params(a.preset, a.look, a.set)
    aa = gen_shader.AA_MODES[a.aa]
    controls = Controls(gen_shader.control_defaults(p) | {"time_scale": 1.0, "warp_phase": 0.0}, a.smooth)
    src = Source(a.source, a.camera, a.max_source)
    osc = start_osc(controls, a.port, a.verbose)

    if not glfw.init():
        raise SystemExit("glfw init failed (no display? try DISPLAY=:0)")
    glfw.window_hint(glfw.CONTEXT_VERSION_MAJOR, 3)
    glfw.window_hint(glfw.CONTEXT_VERSION_MINOR, 3)
    glfw.window_hint(glfw.OPENGL_PROFILE, glfw.OPENGL_CORE_PROFILE)
    glfw.window_hint(glfw.OPENGL_FORWARD_COMPAT, True)
    ww, wh = (int(x) for x in a.size.split("x"))
    monitors = glfw.get_monitors()
    mon = monitors[min(a.monitor, len(monitors) - 1)] if a.fullscreen else None
    if mon:
        mode = glfw.get_video_mode(mon)
        ww, wh = mode.size.width, mode.size.height
    win = glfw.create_window(ww, wh, "kaleido live", mon, None)
    if not win:
        raise SystemExit("could not open a GL 3.3 window")
    glfw.make_context_current(win)
    glfw.swap_interval(0 if a.no_vsync else 1)
    ctx = moderngl.create_context(require=330)

    def build():
        text = gen_shader.shader(p, target="vimix", aa=aa, seed=a.seed, srgb_texture=True)
        return compile_program(ctx, text)

    def mtimes():
        return [f.stat().st_mtime for f in (HERE / "kaleido.glsl", HERE / "spec.py")]

    prog = build()
    stamp = mtimes()
    vbo = ctx.buffer(np.array([-1, -1, 3, -1, -1, 3], dtype="f4").tobytes())
    vao = ctx.vertex_array(prog, [(vbo, "2f", "in_pos")])
    tex = None
    state = {"fullscreen": bool(mon), "windowed": (100, 100, ww, wh), "saved_mix": 1.0, "snap": False,
             "follow": False, "drag": False}

    def hub_to(w, mx, my):
        """Put the fold's hub under the cursor. fold_cx/fold_cy are in frame heights from the frame
        centre, y down (the shader's convention), so window coordinates map straight across."""
        ww_, wh_ = glfw.get_window_size(w)
        if wh_ <= 0:
            return
        for name, v in (("fold_cx", (mx - 0.5 * ww_) / wh_), ("fold_cy", (my - 0.5 * wh_) / wh_)):
            c = spec.BY_GLSL[name]
            controls.set(name, min(max(v, c.lo), c.hi))

    def on_mouse(w, button, action, mods):
        if button == glfw.MOUSE_BUTTON_LEFT:
            state["drag"] = action == glfw.PRESS
            if state["drag"]:
                hub_to(w, *glfw.get_cursor_pos(w))
        elif button == glfw.MOUSE_BUTTON_RIGHT and action == glfw.PRESS:
            controls.set("fold_cx", 0.0)
            controls.set("fold_cy", 0.0)

    def on_cursor(w, mx, my):
        if state["drag"] or state["follow"]:
            hub_to(w, mx, my)

    def on_scroll(w, dx, dy):
        c = spec.BY_GLSL["view_logzoom"]
        controls.set("view_logzoom", min(max(controls.target["view_logzoom"] + 0.1 * dy, c.lo), c.hi))

    glfw.set_mouse_button_callback(win, on_mouse)
    glfw.set_cursor_pos_callback(win, on_cursor)
    glfw.set_scroll_callback(win, on_scroll)

    def toggle_fullscreen(w):
        if state["fullscreen"]:
            x, y, w_, h_ = state["windowed"]
            glfw.set_window_monitor(w, None, x, y, w_, h_, 0)
        else:
            x, y = 100, 100
            if glfw.get_platform() != glfw.PLATFORM_WAYLAND:  # Wayland has no window positions
                x, y = glfw.get_window_pos(w)
            state["windowed"] = (x, y, *glfw.get_window_size(w))
            ms = glfw.get_monitors()
            m = ms[min(a.monitor, len(ms) - 1)]
            vm = glfw.get_video_mode(m)
            glfw.set_window_monitor(w, m, 0, 0, vm.size.width, vm.size.height, vm.refresh_rate)
        state["fullscreen"] = not state["fullscreen"]

    def on_key(w, key, sc, action, mods):
        if action != glfw.PRESS:
            return
        if key in (glfw.KEY_ESCAPE, glfw.KEY_Q):
            glfw.set_window_should_close(w, True)
        elif key == glfw.KEY_SPACE:
            src.paused = not src.paused
        elif key == glfw.KEY_M:
            cur = controls.target["fold_mix"]
            controls.set("fold_mix", 0.0 if cur > 0.5 else 1.0)
        elif glfw.KEY_0 <= key <= glfw.KEY_3:
            controls.set("mix_shape", float(key - glfw.KEY_0))
        elif key == glfw.KEY_R:
            controls.reset()
        elif key == glfw.KEY_S:
            state["snap"] = True
        elif key == glfw.KEY_LEFT_BRACKET:
            controls.set("fold_n", max(2.0, round(controls.target["fold_n"]) - 1))
        elif key == glfw.KEY_RIGHT_BRACKET:
            controls.set("fold_n", min(12.0, round(controls.target["fold_n"]) + 1))
        elif key == glfw.KEY_C:
            state["follow"] = not state["follow"]
            print(f"hub follows the mouse: {'on' if state['follow'] else 'off'}", file=sys.stderr)
        elif key == glfw.KEY_H:
            print({k: round(v, 4) for k, v in controls.target.items()})
        elif key == glfw.KEY_F:
            toggle_fullscreen(w)

    glfw.set_key_callback(win, on_key)
    print(f"kaleido live: OSC on udp/{a.port}  ({ctx.info['GL_RENDERER']})", file=sys.stderr)

    t0 = last = time.perf_counter()
    frames, fps_t, fps_n, gpu_ms = 0, t0, 0, 0.0
    query = ctx.query(time=True)
    while not glfw.window_should_close(win):
        now = time.perf_counter()
        if a.duration and now - t0 > a.duration:
            break
        dt = min(now - last, 1.0 / 30.0)  # a stall must not jolt the noise (design §8)
        last = now

        if now - fps_t > 0.5 and mtimes() != stamp:
            stamp = mtimes()
            try:
                import importlib
                importlib.reload(spec)
                new = build()
                prog.release()
                prog = new
                vao = ctx.vertex_array(prog, [(vbo, "2f", "in_pos")])
                print("shader reloaded", file=sys.stderr)
            except Exception as e:  # keep running the old one
                print(f"shader reload failed:\n{e}", file=sys.stderr)

        frame = src.get()
        if frame is not None:
            h, w = frame.shape[:2]
            if tex is None or tex.size != (w, h):
                if tex is not None:
                    tex.release()
                tex = ctx.texture((w, h), 3, alignment=1, internal_format=0x8C41)  # GL_SRGB8
                tex.repeat_x = tex.repeat_y = False
                tex.filter = (moderngl.LINEAR_MIPMAP_LINEAR, moderngl.LINEAR) if aa == 1 else (moderngl.LINEAR, moderngl.LINEAR)
            tex.write(frame.tobytes(), alignment=1)
            if aa == 1:
                tex.build_mipmaps()

        fw, fh = glfw.get_framebuffer_size(win)
        if tex is not None and fw > 0 and fh > 0:
            u = controls.step(dt)
            for name, value in (("iResolution", (float(fw), float(fh), 1.0)), ("iTime", now - t0),
                                ("iTimeDelta", dt), ("iFrame", frames), ("iChannel0", 0)):
                if name in prog:
                    prog[name].value = value
            if "iTransform" in prog:  # the window is y-up; the shader works y-down like a Vimix buffer
                prog["iTransform"].write(FLIP_Y.tobytes())
            for k, v in u.items():
                if k in prog:
                    prog[k].value = v
            ctx.screen.use()
            ctx.viewport = (0, 0, fw, fh)
            tex.use(0)
            with query:
                vao.render(moderngl.TRIANGLES)
            gpu_ms = 0.9 * gpu_ms + 0.1 * query.elapsed / 1e6 if frames > 2 else query.elapsed / 1e6
            if controls.fullscreen:
                controls.fullscreen = False
                toggle_fullscreen(win)
            if state["snap"] or controls.snap:
                req = controls.snap
                state["snap"] = controls.snap = False
                img = np.frombuffer(ctx.screen.read(viewport=(0, 0, fw, fh), components=3, alignment=1), np.uint8).reshape(fh, fw, 3)[::-1]
                out = Path(req if isinstance(req, str) else f"kaleido_live_{time.strftime('%Y%m%d_%H%M%S')}.png")
                cv2.imwrite(str(out), cv2.cvtColor(img, cv2.COLOR_RGB2BGR))
                print(f"saved {out}", file=sys.stderr)
        glfw.swap_buffers(win)
        glfw.poll_events()
        frames += 1
        if now - fps_t >= 2.0:
            fps = (frames - fps_n) / (now - fps_t)
            fps_n = frames
            drops = getattr(src, "drops", 0)
            glfw.set_window_title(win, f"kaleido live  {fw}x{fh}  shader {gpu_ms:.1f} ms  ~{fps:.0f} fps  drops {drops}  osc:{a.port}")
            fps_t = now
    el = time.perf_counter() - t0
    print(f"{frames} frames in {el:.1f} s ({frames / max(el, 1e-6):.1f} fps), shader {gpu_ms:.2f} ms/frame, "
          f"source drops {getattr(src, 'drops', 0)}", file=sys.stderr)
    src.close()
    osc.shutdown()
    glfw.terminate()


if __name__ == "__main__":
    main()
