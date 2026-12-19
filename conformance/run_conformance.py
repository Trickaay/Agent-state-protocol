#!/usr/bin/env python3
"""
ASP conformance harness -- a black-box test client.

Point it at ANY ASP server and it reports, per SPEC v0.1 MUST-clause, whether the
server conforms. It talks to the server ONLY over the wire -- it imports nothing
from the reference implementation -- so a conforming server written in any
language passes exactly the same way ours does.

Capability levels (a server may claim any subset):

    core    MCP stdio: the two verbs, the frame, state persistence, seq
            monotonicity, and the four guards.
    roles   MCP stdio: role-scoped frames and the two role guards.
    dra     MCP stdio: the deterministic DRA variant (ternary algebra, witness
            reconstruction, witness-gap statuses).
    http    the ASP-HTTP transport binding (GET /frame, POST /step) -- the SAME
            frame/step contract over a second transport.

Each level has its own canonical fixture (shipped beside this file); the server
under test must load that level's fixture, so "conformant" has a precise, shared
meaning.

Usage
-----
    # Reference pass: our own servers + the canonical fixtures (all levels).
    python conformance/run_conformance.py

    # One level:
    python conformance/run_conformance.py --level roles

    # Another MCP stdio server. The command is a TEMPLATE: {fixture} is replaced
    # with the absolute path of each level's fixture. The server MUST load it.
    python conformance/run_conformance.py --level core -- node my_server.js {fixture}

    # Machine-readable report + CI exit code (0 = conformant at every level run).
    python conformance/run_conformance.py --report report.json

Scope note: stdio reads are blocking, so a server that never answers will hang
rather than time out (timeout hardening is a later slice).

Python 3.8+, standard library only.
"""

from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

FIXTURE_CORE = HERE / "asp_conformance_manifest.json"
FIXTURE_ROLES = HERE / "asp_conformance_roles.json"
FIXTURE_DRA = HERE / "asp_conformance_hypergraph.json"

# Command templates. {fixture} / {port} are substituted per level.
DEFAULT_STDIO_CMD = [sys.executable, str(REPO / "asp_mcp.py"), "{fixture}"]
DEFAULT_HTTP_CMD = [sys.executable, str(REPO / "asp_server.py"), "{fixture}",
                    "--port", "{port}"]


# --------------------------------------------------------------------------- #
# Clients                                                                     #
# --------------------------------------------------------------------------- #

class MCPClient:
    """Speaks the MCP stdio binding to a subprocess: initialize, tools/list,
    tools/call. One JSON object per line, in and out."""

    def __init__(self, cmd):
        self.cmd = cmd
        self.proc = None
        self._id = 0

    def start(self):
        self.proc = subprocess.Popen(
            self.cmd, cwd=str(REPO),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, bufsize=1,
        )

    def _next_id(self):
        self._id += 1
        return self._id

    def rpc(self, method, params=None):
        rid = self._next_id()
        self.proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "id": rid, "method": method,
                        "params": params or {}}) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            raise RuntimeError(
                f"server gave no response to {method}; "
                f"stderr:\n{self.proc.stderr.read()}")
        return json.loads(line)

    def notify(self, method, params=None):
        self.proc.stdin.write(
            json.dumps({"jsonrpc": "2.0", "method": method,
                        "params": params or {}}) + "\n")
        self.proc.stdin.flush()

    def call_verb(self, name, arguments=None):
        """Call an ASP verb via tools/call and return the ASP payload.

        Prefers structuredContent (an MCP extension some servers send) and falls
        back to parsing the text content, so neither is required of the server.
        """
        resp = self.rpc("tools/call", {"name": name, "arguments": arguments or {}})
        result = resp.get("result", {})
        if isinstance(result.get("structuredContent"), dict):
            return result["structuredContent"]
        return json.loads(result["content"][0]["text"])

    def close(self):
        if self.proc is None:
            return
        try:
            self.proc.stdin.close()
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


class HTTPClient:
    """Drives the ASP-HTTP transport: launches the server and calls GET /frame,
    POST /step over HTTP."""

    def __init__(self, cmd, port):
        self.cmd = cmd
        self.port = port
        self.proc = None

    @property
    def base(self):
        return f"http://127.0.0.1:{self.port}"

    def start(self):
        self.proc = subprocess.Popen(
            self.cmd, cwd=str(REPO),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        for _ in range(50):  # ~5s readiness poll
            if self.proc.poll() is not None:
                raise RuntimeError(
                    f"http server exited early; stderr:\n{self.proc.stderr.read()}")
            try:
                self.get("/health")
                return
            except Exception:
                time.sleep(0.1)
        raise RuntimeError("http server did not become ready within 5s")

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))

    def post(self, path, body):
        req = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode("utf-8"),
            method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))

    def close(self):
        if self.proc is None:
            return
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


# --------------------------------------------------------------------------- #
# Report                                                                      #
# --------------------------------------------------------------------------- #

class Report:
    def __init__(self):
        self.checks = []
        self.level = "core"

    def check(self, clause, name, ok, detail=""):
        self.checks.append({"level": self.level, "clause": clause,
                            "name": name, "ok": bool(ok), "detail": str(detail)})
        mark = "PASS" if ok else "FAIL"
        print(f"  [{mark}] {clause:<18} {name}" + (f"  -- {detail}" if detail else ""))
        return ok

    def for_level(self, level):
        return [c for c in self.checks if c["level"] == level]

    def all_ok(self):
        return all(c["ok"] for c in self.checks)

    def as_dict(self, server_name, levels):
        per_level = {}
        for lvl in levels:
            cs = self.for_level(lvl)
            per_level[lvl] = {
                "passed": sum(1 for c in cs if c["ok"]),
                "total": len(cs),
                "conformant": bool(cs) and all(c["ok"] for c in cs),
            }
        return {
            "asp_conformance": "0.1",
            "server": server_name,
            "levels": per_level,
            "passed": sum(1 for c in self.checks if c["ok"]),
            "total": len(self.checks),
            "conformant": self.all_ok(),
            "checks": self.checks,
        }


# --------------------------------------------------------------------------- #
# Reading the wire shapes                                                     #
# --------------------------------------------------------------------------- #

def tool_names(frame):
    out = set()
    for t in frame.get("allowed_tools", []) or []:
        out.add(t if isinstance(t, str) else t.get("name"))
    return out


def transition_targets(frame):
    return {tr.get("target") for tr in frame.get("available_transitions", []) or []}


def codes(step_result):
    return [e.get("code") for e in step_result.get("errors", []) or []]


# --------------------------------------------------------------------------- #
# core (MCP stdio)                                                            #
# --------------------------------------------------------------------------- #

def run_core(mc: MCPClient, rep: Report):
    init = mc.rpc("initialize", {"protocolVersion": "2024-11-05",
                                 "capabilities": {}, "clientInfo":
                                 {"name": "asp-conformance", "version": "0.1"}})
    ir = init.get("result", {})
    rep.check("MCP-INIT", "initialize returns protocolVersion + serverInfo",
              bool(ir.get("protocolVersion")) and bool(ir.get("serverInfo")),
              ir.get("serverInfo", {}).get("name", "?"))
    mc.notify("notifications/initialized")

    listed = mc.rpc("tools/list").get("result", {}).get("tools", [])
    names = {t.get("name") for t in listed}
    rep.check("HOST-VERBS", "tools/list exposes asp_get_frame + asp_step",
              {"asp_get_frame", "asp_step"} <= names, sorted(names))

    frame = mc.call_verb("asp_get_frame")
    rep.check("FRAME-INITIAL", "frame starts at the fixture's initial_state",
              frame.get("current_state") == "start"
              and frame.get("type") == "frame"
              and frame.get("is_terminal") is False,
              frame.get("current_state"))
    rep.check("FRAME-SCOPE", "frame shows only the current state's tools",
              tool_names(frame) == {"noop"}, f"tools={sorted(tool_names(frame))}")
    start_seq = frame.get("seq")

    s1 = mc.call_verb("asp_step", {"transition_to": "working"})
    rep.check("STEP-LEGAL", "legal transition start -> working accepted",
              s1.get("status") == "ok", s1.get("status"))

    frame2 = mc.call_verb("asp_get_frame")
    rep.check("STATE-PERSIST", "new state persists across separate calls",
              frame2.get("current_state") == "working", frame2.get("current_state"))
    rep.check("SEQ-MONOTONIC", "seq advanced on the legal step",
              isinstance(frame2.get("seq"), int) and frame2["seq"] == start_seq + 1,
              f"{start_seq} -> {frame2.get('seq')}")
    working_seq = frame2.get("seq")

    g_tool = mc.call_verb("asp_step", {"tool_call": {"name": "noop", "args": {}}})
    rep.check("GUARD-TOOL", "tool not allowed here -> ASP_GUARD_TOOL",
              g_tool.get("status") == "rejected" and "ASP_GUARD_TOOL" in codes(g_tool),
              codes(g_tool))

    g_trans = mc.call_verb("asp_step", {"transition_to": "start"})
    rep.check("GUARD-TRANSITION", "transition not available -> ASP_GUARD_TRANSITION",
              g_trans.get("status") == "rejected"
              and "ASP_GUARD_TRANSITION" in codes(g_trans), codes(g_trans))

    g_ctx = mc.call_verb("asp_step", {"context_patch": {"undeclared_key": 1}})
    rep.check("GUARD-CONTEXT", "undeclared context key -> ASP_CONTEXT_KEY",
              g_ctx.get("status") == "rejected" and "ASP_CONTEXT_KEY" in codes(g_ctx),
              codes(g_ctx))

    frame3 = mc.call_verb("asp_get_frame")
    rep.check("REJECT-NO-MUTATE", "rejections changed neither state nor seq",
              frame3.get("current_state") == "working"
              and frame3.get("seq") == working_seq,
              f"state={frame3.get('current_state')}, seq={frame3.get('seq')}")

    s_tool = mc.call_verb("asp_step", {
        "tool_call": {"name": "record_result", "args": {"value": "ok"}},
        "context_patch": {"result": "ok"}})
    rep.check("STEP-TOOL", "allowed tool + declared context patch accepted",
              s_tool.get("status") == "ok", s_tool.get("status"))

    s_done = mc.call_verb("asp_step", {"transition_to": "done"})
    frame4 = mc.call_verb("asp_get_frame")
    rep.check("TERMINAL-REACH", "reached the terminal state",
              s_done.get("status") == "ok" and frame4.get("is_terminal") is True,
              frame4.get("current_state"))

    g_term = mc.call_verb("asp_step", {"transition_to": "working"})
    rep.check("GUARD-TERMINAL", "transition out of terminal -> ASP_TERMINAL",
              g_term.get("status") == "rejected" and "ASP_TERMINAL" in codes(g_term),
              codes(g_term))


# --------------------------------------------------------------------------- #
# roles (MCP stdio)                                                           #
# --------------------------------------------------------------------------- #

def run_roles(mc: MCPClient, rep: Report):
    mc.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}})
    mc.notify("notifications/initialized")

    worker = mc.call_verb("asp_get_frame", {"agent_role": "worker"})
    rep.check("ROLE-FRAME-TOOLS", "worker frame shows its tools + the open tool",
              tool_names(worker) == {"gather_data", "ping"},
              f"tools={sorted(tool_names(worker))}")
    rep.check("ROLE-FRAME-TRANS", "worker frame hides the orchestrator-only transition",
              transition_targets(worker) == set(),
              f"transitions={sorted(transition_targets(worker))}")

    orch = mc.call_verb("asp_get_frame", {"agent_role": "orchestrator"})
    rep.check("ROLE-FRAME-SCOPE", "orchestrator frame shows the transition it owns",
              transition_targets(orch) == {"processing"},
              f"transitions={sorted(transition_targets(orch))}")

    deny_tool = mc.call_verb("asp_step", {
        "tool_call": {"name": "gather_data", "args": {}}, "agent_role": "orchestrator"})
    rep.check("ROLE-TOOL", "wrong role calling a gated tool -> ASP_ROLE_TOOL",
              deny_tool.get("status") == "rejected"
              and "ASP_ROLE_TOOL" in codes(deny_tool), codes(deny_tool))

    deny_trans = mc.call_verb("asp_step", {
        "transition_to": "processing", "agent_role": "worker"})
    rep.check("ROLE-TRANSITION", "wrong role driving a transition -> ASP_ROLE_TRANSITION",
              deny_trans.get("status") == "rejected"
              and "ASP_ROLE_TRANSITION" in codes(deny_trans), codes(deny_trans))

    frame = mc.call_verb("asp_get_frame", {"agent_role": "worker"})
    rep.check("ROLE-NO-MUTATE", "role rejections did not change state",
              frame.get("current_state") == "collecting", frame.get("current_state"))

    open_tool = mc.call_verb("asp_step", {
        "tool_call": {"name": "ping", "args": {}}, "agent_role": "orchestrator"})
    rep.check("ROLE-OPEN-TOOL", "an ungated tool is callable by any role",
              open_tool.get("status") == "ok", open_tool.get("status"))

    allow_tool = mc.call_verb("asp_step", {
        "tool_call": {"name": "gather_data", "args": {}}, "agent_role": "worker"})
    rep.check("ROLE-TOOL-ALLOW", "the right role may call its gated tool",
              allow_tool.get("status") == "ok", allow_tool.get("status"))


# --------------------------------------------------------------------------- #
# dra (MCP stdio)                                                             #
# --------------------------------------------------------------------------- #

def run_dra(mc: MCPClient, rep: Report):
    mc.rpc("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}})
    mc.notify("notifications/initialized")

    frame = mc.call_verb("asp_get_frame")
    fields = (frame.get("context") or {}).get("fields") or {}
    rep.check("DRA-MODE", "frame advertises DRA mode + the ternary fields",
              frame.get("mode") == "dra"
              and set(fields) == {"syntactic", "temporal", "intent"},
              f"mode={frame.get('mode')}, fields={sorted(fields)}")
    rep.check("DRA-TOOLS", "frame advertises the emittable tools",
              tool_names(frame) == {"play_2d_animation", "render_workflow", "clear_canvas"},
              f"tools={sorted(tool_names(frame))}")

    r = mc.call_verb("asp_step", {"input": "Explain the leapfrog integrator"})
    dra = r.get("dra") or {}
    rep.check("DRA-RENDER", "'explain ...' deterministically fires op_render_diagram",
              r.get("status") == "ok" and dra.get("operator_id") == "op_render_diagram"
              and (dra.get("tool_call") or {}).get("name") == "render_workflow"
              and (dra.get("tool_call") or {}).get("args", {}).get("target")
              == "Leapfrog Integrator",
              dra.get("operator_id"))

    r = mc.call_verb("asp_step", {"input": "Clear the board"})
    dra = r.get("dra") or {}
    rep.check("DRA-CLEAR", "'clear ...' fires op_clear_stage -> clear_canvas",
              r.get("status") == "ok" and dra.get("operator_id") == "op_clear_stage"
              and (dra.get("tool_call") or {}).get("name") == "clear_canvas",
              dra.get("operator_id"))

    r1 = mc.call_verb("asp_step", {"input": "Animate Saturn fast"})
    dra1 = r1.get("dra") or {}
    args1 = (dra1.get("tool_call") or {}).get("args", {})
    rep.check("DRA-WITNESS-ARGS", "witness-reconstructed args (target + rate)",
              r1.get("status") == "ok" and dra1.get("operator_id") == "op_animate_entity"
              and args1.get("target") == "Saturn" and args1.get("rate") == "HIGH_RATE",
              str(args1))

    r2 = mc.call_verb("asp_step", {"input": "Animate Saturn fast"})
    rep.check("DRA-DETERMINISM", "same input -> same operator",
              (r2.get("dra") or {}).get("operator_id") == dra1.get("operator_id"),
              (r2.get("dra") or {}).get("operator_id"))

    r = mc.call_verb("asp_step", {"input": "animate fast"})
    dra = r.get("dra") or {}
    rep.check("DRA-MISSING-WITNESS", "missing entity witness -> missing_witness",
              r.get("status") == "missing_witness"
              and "entity_slot" in (dra.get("missing") or []),
              str(dra.get("missing")))

    r = mc.call_verb("asp_step", {"input": "qwerty zzz nothinghere"})
    dra = r.get("dra") or {}
    rep.check("DRA-OPEN-GAP", "no operator fires -> open_witness_gap",
              r.get("status") == "open_witness_gap" and dra.get("tool_call") is None,
              str(dra.get("unknown_tokens")))


# --------------------------------------------------------------------------- #
# http (ASP-HTTP transport)                                                   #
# --------------------------------------------------------------------------- #

def run_http(hc: HTTPClient, rep: Report):
    health = hc.get("/health")
    rep.check("HTTP-HEALTH", "GET /health responds ok", health.get("ok") is True,
              str(health))

    frame = hc.get("/frame")
    rep.check("HTTP-FRAME-INITIAL", "GET /frame starts at the initial_state",
              frame.get("current_state") == "start", frame.get("current_state"))

    s1 = hc.post("/step", {"transition_to": "working"})
    rep.check("HTTP-STEP-LEGAL", "POST /step accepts a legal transition",
              s1.get("status") == "ok", s1.get("status"))

    frame2 = hc.get("/frame")
    rep.check("HTTP-STATE-PERSIST", "state persists across HTTP requests",
              frame2.get("current_state") == "working", frame2.get("current_state"))

    g = hc.post("/step", {"tool_call": {"name": "noop", "args": {}}})
    rep.check("HTTP-GUARD", "the same guard rejects over HTTP -> ASP_GUARD_TOOL",
              g.get("status") == "rejected" and "ASP_GUARD_TOOL" in codes(g), codes(g))


# --------------------------------------------------------------------------- #
# Level registry + entry point                                               #
# --------------------------------------------------------------------------- #

LEVELS = {
    "core":  {"fixture": FIXTURE_CORE,  "transport": "stdio", "run": run_core},
    "roles": {"fixture": FIXTURE_ROLES, "transport": "stdio", "run": run_roles},
    "dra":   {"fixture": FIXTURE_DRA,   "transport": "stdio", "run": run_dra},
    "http":  {"fixture": FIXTURE_CORE,  "transport": "http",  "run": run_http},
}
ORDER = ["core", "roles", "dra", "http"]


def resolve(template, fixture, port=None):
    out = []
    for arg in template:
        arg = arg.replace("{fixture}", str(fixture))
        if port is not None:
            arg = arg.replace("{port}", str(port))
        out.append(arg)
    return out


def free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="ASP v0.1 conformance harness.")
    ap.add_argument("--level", choices=ORDER + ["all"], default="all")
    ap.add_argument("--report", default=None,
                    help="write a machine-readable JSON report to this path")
    ap.add_argument("cmd", nargs=argparse.REMAINDER,
                    help="server launch TEMPLATE after `--` ({fixture}/{port} are "
                         "substituted); default: the reference servers")
    args = ap.parse_args(argv)

    custom = args.cmd[1:] if (args.cmd and args.cmd[0] == "--") else args.cmd
    levels = ORDER if args.level == "all" else [args.level]
    server_name = " ".join(custom) if custom else "reference"

    print(f"ASP conformance harness -- levels: {', '.join(levels)}")
    print(f"server: {server_name}\n")

    rep = Report()
    run_levels = []
    for lvl in levels:
        spec = LEVELS[lvl]
        rep.level = lvl
        print(f"--- level: {lvl} ({spec['transport']}) ---")

        if spec["transport"] == "stdio":
            template = custom or DEFAULT_STDIO_CMD
            client = MCPClient(resolve(template, spec["fixture"]))
            try:
                client.start()
                spec["run"](client, rep)
            finally:
                client.close()
            run_levels.append(lvl)
        else:  # http
            template = custom or DEFAULT_HTTP_CMD
            if custom and not any("{port}" in a for a in custom):
                print("  (skipped: http level needs an HTTP server command with "
                      "a {port} placeholder)")
                print()
                continue
            port = free_port()
            client = HTTPClient(resolve(template, spec["fixture"], port), port)
            try:
                client.start()
                spec["run"](client, rep)
            finally:
                client.close()
            run_levels.append(lvl)
        print()

    print(f"{'level':<8} result")
    for lvl in run_levels:
        cs = rep.for_level(lvl)
        ok = cs and all(c["ok"] for c in cs)
        print(f"{lvl:<8} {sum(1 for c in cs if c['ok'])}/{len(cs)} "
              f"{'CONFORMANT' if ok else 'NON-CONFORMANT'}")
    verdict = "CONFORMANT" if rep.all_ok() else "NON-CONFORMANT"
    print(f"\noverall: {sum(1 for c in rep.checks if c['ok'])}/{len(rep.checks)} "
          f"({verdict} at levels: {', '.join(run_levels)})")

    if args.report:
        Path(args.report).write_text(
            json.dumps(rep.as_dict(server_name, run_levels), indent=2),
            encoding="utf-8")
        print(f"report written to {args.report}")

    return 0 if rep.all_ok() else 1


if __name__ == "__main__":
    sys.exit(main())
