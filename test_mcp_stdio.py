"""
Headless test for the ASP MCP stdio server (asp_mcp.py).

Spawns asp_mcp.py as a subprocess and speaks newline-delimited JSON-RPC to it
over stdin/stdout -- exactly what a real MCP client (Claude Code, Codex, Gemini)
would do -- with no live LLM involved. Proves:

  1. initialize / tools/list expose the ASP verbs (asp_get_frame, asp_step,
     asp_workbench) and nothing else -- the tiny, constant tool surface.
  2. state PERSISTS across separate MCP calls (shared state within the session).
  3. the guards reject illegal moves with coded diagnostics.
  4. the workbench gives each tool a go/caution/stop signal relative to the
     current state (the tool-grid).

Run:  python test_mcp_stdio.py       (exit 0 = all pass, 1 = a failure)
"""

from __future__ import annotations

import json
import os
import subprocess
import sys


HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS: list[bool] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(bool(ok))
    mark = "PASS" if ok else "FAIL"
    line = f"  [{mark}] {name}"
    if detail:
        line += f"  -- {detail}"
    print(line)


def main() -> int:
    proc = subprocess.Popen(
        [sys.executable, os.path.join(HERE, "asp_mcp.py"), "manifest.json"],
        cwd=HERE,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )

    def send(obj: dict, expect_response: bool = True):
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()
        if not expect_response:
            return None
        line = proc.stdout.readline()
        if not line:
            err = proc.stderr.read()
            raise RuntimeError(f"server gave no response; stderr:\n{err}")
        return json.loads(line)

    def send_raw(text: str):
        proc.stdin.write(text + "\n")
        proc.stdin.flush()
        out = proc.stdout.readline()
        if not out:
            raise RuntimeError(f"server gave no response; stderr:\n{proc.stderr.read()}")
        return json.loads(out)

    def tool_call(cid: int, name: str, args: dict) -> dict:
        r = send({"jsonrpc": "2.0", "id": cid, "method": "tools/call",
                  "params": {"name": name, "arguments": args}})
        return json.loads(r["result"]["content"][0]["text"])

    try:
        init = send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        check("initialize handshake",
              init["result"]["protocolVersion"] == "2024-11-05",
              init["result"]["serverInfo"]["name"])

        # A notification carries no id and must draw no response.
        send({"jsonrpc": "2.0", "method": "notifications/initialized"},
             expect_response=False)

        tl = send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        names = {t["name"] for t in tl["result"]["tools"]}
        check("tools/list exposes exactly the ASP verbs",
              names == {"asp_get_frame", "asp_step", "asp_workbench"}, str(sorted(names)))

        f0 = tool_call(3, "asp_get_frame", {})
        check("frame starts at the initial state", f0["current_state"] == "triage",
              f0["current_state"])

        r1 = tool_call(4, "asp_step", {"transition_to": "verify_order"})
        check("legal transition accepted",
              r1["status"] == "ok"
              and r1["next_frame"]["current_state"] == "verify_order",
              r1["status"])

        f1 = tool_call(5, "asp_get_frame", {})
        check("state persisted across separate MCP calls",
              f1["current_state"] == "verify_order", f1["current_state"])

        g = tool_call(6, "asp_step", {"tool_call": {"name": "__ghost__", "args": {}}})
        check("illegal tool rejected with coded guard",
              g["status"] == "rejected"
              and any(e["code"] == "ASP_GUARD_TOOL" for e in g["errors"]),
              str([e["code"] for e in g["errors"]]))

        wb = tool_call(7, "asp_workbench", {})
        signal = {t["name"]: t["signal"] for t in wb["tools"]}
        check("workbench: current-state tool reads 'go'",
              signal.get("get_order_details") == "go", str(signal))
        check("workbench: tool from another state reads 'caution'",
              signal.get("issue_refund") == "caution", str(signal))

        # --- hardened MCP surface ---------------------------------------- #
        p = send({"jsonrpc": "2.0", "id": 10, "method": "ping", "params": {}})
        check("ping returns an empty result", p.get("result") == {}, str(p.get("result")))

        um = send({"jsonrpc": "2.0", "id": 11, "method": "no_such_method", "params": {}})
        check("unknown method -> JSON-RPC error -32601",
              um.get("error", {}).get("code") == -32601, str(um.get("error")))

        ut = send({"jsonrpc": "2.0", "id": 12, "method": "tools/call",
                   "params": {"name": "no_such_tool", "arguments": {}}})
        check("unknown tool -> in-band isError result",
              ut["result"].get("isError") is True,
              str(ut["result"].get("content")))

        sc = send({"jsonrpc": "2.0", "id": 13, "method": "tools/call",
                   "params": {"name": "asp_get_frame", "arguments": {}}})
        check("tools/call includes structuredContent",
              isinstance(sc["result"].get("structuredContent"), dict)
              and sc["result"]["structuredContent"].get("type") == "frame",
              str(type(sc["result"].get("structuredContent"))))

        bad = send_raw("this is not json")
        check("malformed line -> JSON-RPC parse error -32700",
              bad.get("error", {}).get("code") == -32700, str(bad.get("error")))

    finally:
        try:
            proc.stdin.close()
        except Exception:
            pass
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except Exception:
            proc.kill()

    passed = sum(RESULTS)
    total = len(RESULTS)
    print(f"\n{passed}/{total} checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
