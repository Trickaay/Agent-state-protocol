"""
ASP over MCP (stdio): expose the ASP control verbs as MCP tools so ANY MCP client
(Claude Code, Codex, Gemini / Antigravity, or this host's own subagents) drives
ONE shared state machine.

The ASP bet, made concrete here: do NOT expose every domain tool as an MCP tool.
Expose the control verbs -- asp_get_frame, asp_step -- and let the state machine
gate the domain tools. The MCP tool surface stays tiny and constant; the
*capability* surface is whatever the current state allows, which the client reads
out of the frame. That is the capability boundary and the attention budget in one.

asp_workbench is the hook for the future DAEMON tool engine: it returns the whole
bench of tools/skills with a go/caution/stop signal each -- the tool-grid analogue
of the traffic-light grid. The agent "requests" a caution tool by transitioning
into the state that grants it. See asp_server.SharedASPRuntime.workbench().

Transport matches the repo convention (asp_runtime.serve_stdio): newline-delimited
JSON-RPC on stdio; methods initialize / tools/list / tools/call. Minimal subset,
no SDK, standard library only.

Run (as an MCP server a client launches):
    python asp_mcp.py manifest.json
"""

from __future__ import annotations

import json
import sys

from asp_server import SharedASPRuntime, load_manifest, ASP_VERSION


TOOLS = [
    {
        "name": "asp_get_frame",
        "description": "Get the current ASP frame: the goal, the context, and "
                       "ONLY the tools and transitions legal in the current state.",
        "inputSchema": {
            "type": "object",
            "properties": {"agent_role": {"type": "string"}},
        },
    },
    {
        "name": "asp_step",
        "description": "Advance the ASP machine: optionally patch context, call one "
                       "allowed tool, and/or transition. Illegal moves are rejected "
                       "with a coded guard (ASP_GUARD_*) and change nothing.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "context_patch": {"type": "object"},
                "tool_call": {
                    "type": "object",
                    "properties": {
                        "name": {"type": "string"},
                        "args": {"type": "object"},
                    },
                    "required": ["name", "args"],
                },
                "transition_to": {"type": "string"},
                "agent_role": {"type": "string"},
            },
        },
    },
    {
        "name": "asp_workbench",
        "description": "The tool bench: every tool/skill available, which states "
                       "grant it, and a go/caution/stop signal for whether it is "
                       "reachable from the current state. Pass agent_role to also "
                       "get role_allowed per tool.",
        "inputSchema": {"type": "object",
                        "properties": {"agent_role": {"type": "string"}}},
    },
]


def dispatch(runtime: SharedASPRuntime, name: str, args: dict) -> dict:
    if name == "asp_get_frame":
        return runtime.get_frame(args.get("agent_role"))
    if name == "asp_step":
        role = args.pop("agent_role", None)
        return runtime.step(args, role)
    if name == "asp_workbench":
        return runtime.workbench(args.get("agent_role"))
    return {"error": f"unknown tool '{name}'"}


def serve_stdio(runtime: SharedASPRuntime, infile=None, outfile=None) -> None:
    infile = infile or sys.stdin
    outfile = outfile or sys.stdout
    for line in infile:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        req_id = req.get("id")
        method = req.get("method")

        if method == "initialize":
            res = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "asp-shared", "version": "0.1.0",
                               "asp": ASP_VERSION},
            }
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "tools/call":
            t_name = req["params"]["name"]
            t_args = req["params"].get("arguments", {}) or {}
            payload = dispatch(runtime, t_name, dict(t_args))
            res = {"content": [{"type": "text", "text": json.dumps(payload)}]}
        elif req_id is None:
            # A notification (e.g. notifications/initialized) -- no reply.
            continue
        else:
            res = {}

        outfile.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": res}) + "\n")
        outfile.flush()


if __name__ == "__main__":
    manifest_path = sys.argv[1] if len(sys.argv) > 1 else "manifest.json"
    serve_stdio(SharedASPRuntime(load_manifest(manifest_path)))
