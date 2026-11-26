"""Run Chataigne without a window, for driving it over MCP. Linux; Python 3.8+, standard library only.

    python3 chataigne_headless.py start [PROJECT.noisette]   # launch, wait for MCP, open the project
    python3 chataigne_headless.py status                     # running? MCP answering? which project?
    python3 chataigne_headless.py stop                       # quit it (SIGTERM, then SIGKILL after 10 s)

Why a launcher: `Chataigne -headless file.noisette` starts without a window but does NOT load the file
given on the command line (1.10.5b14), so this opens it over MCP (`chataigne_open`) once MCP answers.
Only one Chataigne runs at a time unless "Allow multiple instances" is on: a second launch hands its
command line to the running one and exits, so `start` refuses if one is already running.

Needs the MCP listener enabled in Chataigne's settings (it persists in ~/.Chataigne/Chataigne.settings)
and a client token (see SKILL.md). Finds Chataigne via $CHATAIGNE_BIN, then `chataigne`/`Chataigne` on
PATH, then ~/Applications/Chataigne*/AppRun. Log: $XDG_STATE_HOME/chataigne-headless.log.
"""

from __future__ import annotations

import glob
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from chataigne_mcp import URL, Client  # noqa: E402

STATE = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local" / "state"))
LOG = STATE / "chataigne-headless.log"


def find_bin() -> str:
    for cand in (os.environ.get("CHATAIGNE_BIN"), shutil.which("chataigne"), shutil.which("Chataigne")):
        if cand:
            return cand
    apps = sorted(glob.glob(str(Path.home() / "Applications" / "Chataigne*" / "AppRun")))
    if apps:
        return apps[-1]
    raise SystemExit("Chataigne not found: set CHATAIGNE_BIN to its binary or AppRun")


def pids() -> list[int]:
    r = subprocess.run(["pgrep", "-x", "Chataigne"], capture_output=True, text=True)
    return [int(p) for p in r.stdout.split()]


def client(wait: float = 0.0) -> Client | None:
    end = time.time() + wait
    while True:
        try:
            return Client()
        except Exception:  # noqa: BLE001  (refused / not up yet)
            if time.time() >= end:
                return None
            time.sleep(0.5)


def start(project: str | None) -> None:
    if pids():
        raise SystemExit(f"Chataigne is already running (pid {pids()}): `stop` it first")
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    STATE.mkdir(parents=True, exist_ok=True)
    with open(LOG, "ab") as log:
        p = subprocess.Popen([find_bin(), "-headless"], env=env, stdout=log, stderr=log,
                             stdin=subprocess.DEVNULL, start_new_session=True)
    print(f"started pid {p.pid}, log {LOG}")
    c = client(wait=30)
    if c is None:
        raise SystemExit(f"MCP did not answer at {URL} within 30 s: is the MCP listener enabled? see {LOG}")
    print(f"MCP up: {c.server}")
    if project:
        path = str(Path(project).expanduser().resolve())
        c.call("chataigne_open", {"path": path, "discardChanges": True})
        for _ in range(60):  # loading is asynchronous
            pr = c.call("chataigne_project")
            if pr.get("file") == path:
                break
            time.sleep(0.5)
        else:
            raise SystemExit(f"opened {path} but the project did not report it; check `status`")
        print(f"project: {path}")


def status() -> None:
    ps = pids()
    print(f"running: {ps or 'no'}")
    c = client() if ps else None
    if c is None:
        print(f"MCP: no answer at {URL}")
        return
    pr = c.call("chataigne_project")
    print(f"MCP: {c.server}\nproject: {pr.get('name')} {pr.get('file') or '(unsaved)'}"
          f"{' (modified)' if pr.get('modified') else ''}")


def stop() -> None:
    ps = pids()
    if not ps:
        print("not running")
        return
    for p in ps:
        os.kill(p, signal.SIGTERM)
    for _ in range(20):
        if not pids():
            print("stopped")
            return
        time.sleep(0.5)
    for p in pids():
        os.kill(p, signal.SIGKILL)
    print("killed (did not quit within 10 s)")


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "start":
        start(sys.argv[2] if len(sys.argv) > 2 else None)
    elif cmd == "status":
        status()
    elif cmd == "stop":
        stop()
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
