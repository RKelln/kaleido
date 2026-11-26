"""Drive kaleido over OSC without a controller: slow sweeps of every control, at a fixed rate.

    uv run python -m gpu.osc_drive                          # Vimix on 127.0.0.1:7000, clone 'kaleido'
    uv run python -m gpu.osc_drive --port 9000              # kaleido-live (same message form)
    uv run python -m gpu.osc_drive --only fold_n warp_amp --rate 50 --seconds 60
    uv run python -m gpu.osc_drive --set fold_n=7 warp_amp=1.2   # one-shot values, then exit

Each control moves on its own slow sine inside the middle of its range (so the picture stays
recognisable), which is a fair stand-in for a person turning knobs: G2 in live-kaleido.md §10 asks for
18+ uniforms at 50 Hz for 60 s while Vimix holds 55+ fps. With --stats it asks the patched Vimix
for its frame rate every few seconds (shown in Vimix's log: `--verbose`).
"""

from __future__ import annotations

import argparse
import math
import time

from pythonosc.udp_client import SimpleUDPClient

from . import spec


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=7000)
    ap.add_argument("--clone", default="kaleido", help="Vimix source name (the OSC target)")
    ap.add_argument("--rate", type=float, default=50.0, help="messages per second per control")
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--only", nargs="*", help="GLSL names to drive (default: all continuous controls)")
    ap.add_argument("--set", nargs="*", metavar="name=value", help="send these values once and exit")
    ap.add_argument("--stats", action="store_true", help="ask (patched) Vimix to log its fps every 5 s")
    ap.add_argument("--depth", type=float, default=0.3, help="sweep amplitude as a fraction of the range")
    a = ap.parse_args(argv)
    c = SimpleUDPClient(a.host, a.port)
    addr = f"/vimix/{a.clone}/uniform"

    if a.set:
        for kv in a.set:
            k, v = kv.split("=")
            c.send_message(addr, [k, float(v)])
        return

    ctls = [x for x in spec.CONTROLS if x.curve != "step" and x.glsl != "fold_mix"]
    if a.only:
        ctls = [x for x in spec.CONTROLS if x.glsl in a.only]
    period = 1.0 / a.rate
    t0 = time.perf_counter()
    sent, next_t, next_stats = 0, t0, t0
    print(f"driving {len(ctls)} uniforms at {a.rate:g} Hz for {a.seconds:g} s -> {a.host}:{a.port}{addr}")
    while (now := time.perf_counter()) - t0 < a.seconds:
        t = now - t0
        for i, x in enumerate(ctls):
            mid = 0.5 * (x.lo + x.hi)
            half = 0.5 * (x.hi - x.lo) * a.depth
            v = mid + half * math.sin(2 * math.pi * t / (7.0 + 3.1 * i) + i)
            c.send_message(addr, [x.glsl, float(v)])
            sent += 1
        if a.stats and now >= next_stats:
            c.send_message("/vimix/output/stats", [])
            next_stats += 5.0
        next_t += period
        time.sleep(max(0.0, next_t - time.perf_counter()))
    el = time.perf_counter() - t0
    print(f"sent {sent} messages in {el:.1f} s ({sent / el:.0f} msg/s)")


if __name__ == "__main__":
    main()
