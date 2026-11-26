"""Write a known-good ~/.Chataigne/Chataigne.settings for the kaleido rig (drop-in after a crash or on a
new machine). Close Chataigne first: it rewrites this file from memory when it quits.

    uv run python tools/chataigne_settings.py            # install (backs up the old file to .bak)
    uv run python tools/chataigne_settings.py --print    # show it, write nothing
    uv run python tools/chataigne_settings.py --no-mcp   # show settings: the MCP listener stays off

What it sets (everything else stays at Chataigne's defaults):
  MCP           enabled on 127.0.0.1:42002 (the token/client list lives separately, in
                ~/.config/Chataigne/MCP/clients.json, and is not touched)
  startup       reopen chataigne/kaleido.noisette; no update or help download (offline at a venue)
  save          human-readable .noisette (diffs in git), auto-save on
Chataigne merges this over its defaults on start and writes its full settings back on a clean exit.
The same file without the machine-specific project path is committed as chataigne/Chataigne.settings.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent
TARGET = Path.home() / ".Chataigne" / "Chataigne.settings"
PROJECT = ROOT / "chataigne" / "kaleido.noisette"


def quoteattr(s: str) -> str:  # double quotes with &quot;, as Chataigne writes it
    return '"' + escape(s, {'"': "&quot;"}) + '"'


def p(address: str, value) -> dict:
    return {"value": value, "controlAddress": address}


def settings(mcp: bool = True, project: Path | None = PROJECT, port: int = 42002) -> str:
    gs = {"containers": {
        "mcp": {"parameters": [p("/enabled", mcp), p("/port", port)]},
        "startupAndUpdate": {"parameters": [
            p("/checkUpdatesOnStartup", False),
            p("/updateHelpOnStartup", False),
            p("/loadLastNoisetteOnStartup", project is not None),
        ]},
        "saveAndLoad": {"parameters": [p("/compressFile", False), p("/enableAuto_save", True)]},
    }}
    rows = [f'  <VALUE name="globalSettings" val={quoteattr(json.dumps(gs))}/>']
    if project is not None:
        rows.append(f'  <VALUE name="recentFiles" val={quoteattr(str(project))}/>')
    return '<?xml version="1.0" encoding="UTF-8"?>\n\n<PROPERTIES>\n' + "\n".join(rows) + "\n</PROPERTIES>\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--print", action="store_true", help="print the file instead of installing it")
    ap.add_argument("--no-mcp", action="store_true", help="leave the MCP listener off (for a show)")
    ap.add_argument("--committed", action="store_true", help="regenerate chataigne/Chataigne.settings (no project path)")
    a = ap.parse_args()
    if a.committed:
        (ROOT / "chataigne" / "Chataigne.settings").write_text(settings(not a.no_mcp, None))
        print("wrote chataigne/Chataigne.settings")
        return
    text = settings(not a.no_mcp)
    if a.print:
        print(text, end="")
        return
    if subprocess.run(["pgrep", "-x", "Chataigne"], capture_output=True).returncode == 0:
        raise SystemExit("Chataigne is running: quit it first (it overwrites this file when it exits)")
    TARGET.parent.mkdir(exist_ok=True)
    if TARGET.exists():
        shutil.copy2(TARGET, TARGET.with_suffix(".settings.bak"))
        print(f"backed up the old file to {TARGET.with_suffix('.settings.bak')}")
    TARGET.write_text(text)
    print(f"wrote {TARGET}")


if __name__ == "__main__":
    main()
