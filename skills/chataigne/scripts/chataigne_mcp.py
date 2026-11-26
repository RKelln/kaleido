"""Minimal client for Chataigne's MCP server (tested on 1.10.5b14). Python 3.8+, standard library only.

    python3 chataigne_mcp.py tools                        # list tool names
    python3 chataigne_mcp.py schema organic_batch         # one tool's description and input schema
    python3 chataigne_mcp.py call chataigne_project '{}'  # call a tool with JSON args, print the result
    python3 chataigne_mcp.py read organic://usage         # read a resource
    python3 chataigne_mcp.py ping                         # exit 0 if the server answers (for scripts)

As a library:  from chataigne_mcp import Client;  c = Client();  c.call("chataigne_project")

Token: ~/.config/chataigne-mcp-token (or $CHATAIGNE_MCP_TOKEN); never printed. Endpoint:
$CHATAIGNE_MCP_URL or http://127.0.0.1:42002/mcp. Uses the 2025-11-25 session transport, which
Chataigne logs as "legacy request" — harmless.
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

URL = os.environ.get("CHATAIGNE_MCP_URL", "http://127.0.0.1:42002/mcp")
PROTO = "2025-11-25"
CLIENT_NAME = os.environ.get("CHATAIGNE_MCP_CLIENT", "chataigne-mcp-client")


def _token() -> str:
    t = os.environ.get("CHATAIGNE_MCP_TOKEN")
    if not t:
        t = (Path.home() / ".config" / "chataigne-mcp-token").read_text()
    return t.strip()


class Client:
    def __init__(self, url: str = URL):
        self.url = url
        self.session = None
        self._id = 0
        r, headers = self._post({"jsonrpc": "2.0", "id": self._next(), "method": "initialize",
                                 "params": {"protocolVersion": PROTO, "capabilities": {},
                                            "clientInfo": {"name": CLIENT_NAME, "version": "1"}}})
        self.session = headers.get("Mcp-Session-Id")
        self.server = r["result"]["serverInfo"]
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"}, expect=False)

    def _next(self) -> int:
        self._id += 1
        return self._id

    def _post(self, body: dict, expect: bool = True):
        h = {"Authorization": f"Bearer {_token()}", "Content-Type": "application/json",
             "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": PROTO}
        if self.session:
            h["Mcp-Session-Id"] = self.session
        req = urllib.request.Request(self.url, data=json.dumps(body).encode(), headers=h, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                raw = resp.read().decode()
                headers = dict(resp.headers)
        except urllib.error.HTTPError as e:
            raise RuntimeError(f"HTTP {e.code}: {e.read().decode()[:2000]}") from None
        if not expect or not raw.strip():
            return None, headers
        if raw.lstrip().startswith("event:") or raw.lstrip().startswith("data:"):  # SSE framing
            raw = "\n".join(l[5:] for l in raw.splitlines() if l.startswith("data:"))
        return json.loads(raw), headers

    def rpc(self, method: str, params: dict | None = None) -> dict:
        r, _ = self._post({"jsonrpc": "2.0", "id": self._next(), "method": method, "params": params or {}})
        if "error" in r:
            raise RuntimeError(f"{method}: {r['error']}")
        return r["result"]

    def tools(self) -> list[dict]:
        return self.rpc("tools/list")["tools"]

    def call(self, name: str, args: dict | None = None):
        """Returns the structured content if present, else the text content (parsed as JSON if it is)."""
        r = self.rpc("tools/call", {"name": name, "arguments": args or {}})
        if r.get("isError"):
            raise RuntimeError(f"{name}: {json.dumps(r.get('content'))[:2000]}")
        if "structuredContent" in r:
            return r["structuredContent"]
        texts = [c.get("text", "") for c in r.get("content", []) if c.get("type") == "text"]
        out = "\n".join(texts)
        try:
            return json.loads(out)
        except json.JSONDecodeError:
            return out

    def read(self, uri: str):
        return self.rpc("resources/read", {"uri": uri})


def main() -> None:
    cmd = sys.argv[1] if len(sys.argv) > 1 else "tools"
    if cmd == "ping":
        try:
            Client()
        except Exception as e:  # noqa: BLE001
            raise SystemExit(f"no answer from {URL}: {e}")
        return
    c = Client()
    if cmd == "tools":
        print(c.server)
        for t in c.tools():
            print(f"{t['name']:32s} {t.get('description', '')[:110]}")
    elif cmd == "schema":
        t = next(t for t in c.tools() if t["name"] == sys.argv[2])
        print(t.get("description", ""))
        print(json.dumps(t["inputSchema"], indent=1))
    elif cmd == "call":
        print(json.dumps(c.call(sys.argv[2], json.loads(sys.argv[3]) if len(sys.argv) > 3 else {}), indent=1))
    elif cmd == "read":
        for item in c.read(sys.argv[2]).get("contents", []):
            print(item.get("text", item))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
