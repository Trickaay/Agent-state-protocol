"""
Headless two-agent test for the ASP shared runtime (asp_server.py).

No live LLMs: both "agents" are scripted HTTP clients. The point is to prove,
over real HTTP against ONE shared runtime, that:

  1. two independent clients see the SAME state  (shared-state coordination)
  2. the server's guards REJECT illegal moves and mutate nothing
     (ASP_GUARD_TOOL / ASP_GUARD_TRANSITION / ASP_CONTEXT_KEY / ASP_TERMINAL)
  3. a legal run drives the machine to its terminal state and the status
     board (the traffic-light grid) shows both agents.

The scenario is driven from what each frame offers, so editing manifest.json
won't break it. Only the ILLEGAL moves are hard-coded -- they use names that
cannot exist in any manifest.

Run:  python test_two_agents.py        (exit 0 = all pass, 1 = a failure)
"""

from __future__ import annotations

import json
import os
import threading
import urllib.request

import asp_server


MANIFEST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "manifest.json")


# --------------------------------------------------------------------------- #
# Tiny HTTP client (stdlib only)                                              #
# --------------------------------------------------------------------------- #

class Agent:
    """A scripted client with a role label; talks to the shared runtime."""

    def __init__(self, base: str, role: str):
        self.base = base
        self.role = role

    def _req(self, method: str, path: str, body=None) -> dict:
        url = f"{self.base}{path}"
        sep = "&" if "?" in path else "?"
        url = f"{url}{sep}agent={self.role}"
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            url, data=data, method=method,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def frame(self) -> dict:
        return self._req("GET", "/frame")

    def step(self, *, context_patch=None, tool_call=None, transition_to=None) -> dict:
        packet = {
            "asp": "0.1", "type": "step",
            "context_patch": context_patch,
            "tool_call": tool_call,
            "transition_to": transition_to,
        }
        return self._req("POST", "/step", packet)


# --------------------------------------------------------------------------- #
# Test harness                                                                #
# --------------------------------------------------------------------------- #

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    mark = "PASS" if ok else "FAIL"
    line = f"  [{mark}] {name}"
    if detail:
        line += f"  -- {detail}"
    print(line)


def first_tool(frame: dict):
    tools = frame.get("allowed_tools") or []
    if not tools:
        return None
    t = tools[0]
    return t if isinstance(t, str) else t.get("name")


def first_target(frame: dict):
    trans = frame.get("available_transitions") or []
    return trans[0]["target"] if trans else None


def run() -> int:
    manifest = asp_server.load_manifest(MANIFEST)

    # Port 0 -> OS assigns a free port; read it back (no race).
    httpd = asp_server.build_server(manifest, host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{port}"

    try:
        orch = Agent(base, "orchestrator")
        worker = Agent(base, "worker")

        # --- 1. both clients see the same initial state ------------------ #
        f0 = orch.frame()
        check("initial frame is the manifest's initial_state",
              f0["current_state"] == manifest["initial_state"], f0["current_state"])
        check("initial seq is 0", f0["seq"] == 0, f"seq={f0['seq']}")

        start_target = first_target(f0)
        check("initial state offers a transition", start_target is not None,
              f"-> {start_target}")

        # --- 2. orchestrator advances; worker SEES it (shared state) ----- #
        r1 = orch.step(transition_to=start_target)
        check("orchestrator's legal transition is accepted",
              r1["status"] == "ok", r1["status"])
        check("state advanced", r1["next_frame"]["current_state"] == start_target,
              r1["next_frame"]["current_state"])

        wf = worker.frame()  # a DIFFERENT client, independent request
        check("worker sees the advanced state (SHARED STATE)",
              wf["current_state"] == start_target, wf["current_state"])
        check("worker sees the bumped seq", wf["seq"] == 1, f"seq={wf['seq']}")

        seq_before_guards = wf["seq"]

        # --- 3. guards reject illegal moves and mutate nothing ----------- #
        g_tool = worker.step(tool_call={"name": "__ghost_tool__", "args": {}})
        check("illegal tool rejected",
              g_tool["status"] == "rejected"
              and any(e["code"] == "ASP_GUARD_TOOL" for e in g_tool["errors"]),
              str([e["code"] for e in g_tool["errors"]]))

        g_trans = worker.step(transition_to="__nowhere__")
        check("illegal transition rejected",
              g_trans["status"] == "rejected"
              and any(e["code"] == "ASP_GUARD_TRANSITION" for e in g_trans["errors"]),
              str([e["code"] for e in g_trans["errors"]]))

        g_ctx = worker.step(context_patch={"__undeclared__": 1})
        check("undeclared context key rejected",
              g_ctx["status"] == "rejected"
              and any(e["code"] == "ASP_CONTEXT_KEY" for e in g_ctx["errors"]),
              str([e["code"] for e in g_ctx["errors"]]))

        check("rejections did not change state",
              worker.frame()["seq"] == seq_before_guards,
              f"seq still {seq_before_guards}")

        # --- 4. a worker may call a legal tool without transitioning ----- #
        vf = worker.frame()
        tool = first_tool(vf)
        if tool is not None:
            r_tool = worker.step(tool_call={"name": tool, "args": {"probe": True}})
            check("legal tool call accepted",
                  r_tool["status"] == "ok" and r_tool["tool_output"] is not None,
                  f"{tool} -> {r_tool['tool_output']}")
            check("tool-only step bumped seq but kept state",
                  r_tool["next_frame"]["current_state"] == vf["current_state"]
                  and r_tool["next_frame"]["seq"] == vf["seq"] + 1,
                  f"seq {vf['seq']} -> {r_tool['next_frame']['seq']}")

        # --- 5. orchestrator drives to a terminal state ------------------ #
        hops = 0
        frame = orch.frame()
        while not frame.get("is_terminal") and hops < 10:
            t = first_tool(frame)
            tgt = first_target(frame)
            r = orch.step(
                tool_call=({"name": t, "args": {}} if t else None),
                transition_to=tgt,
            )
            check(f"drive hop {hops} ({frame['current_state']} -> {tgt})",
                  r["status"] == "ok", r["status"])
            frame = r["next_frame"]
            hops += 1
        check("reached a terminal state", frame.get("is_terminal") is True,
              frame["current_state"])

        # --- 6. terminal is terminal ------------------------------------- #
        g_term = orch.step(transition_to="anything")
        check("transition from terminal rejected",
              g_term["status"] == "rejected"
              and any(e["code"] in ("ASP_TERMINAL", "ASP_GUARD_TRANSITION")
                      for e in g_term["errors"]),
              str([e["code"] for e in g_term["errors"]]))

        # --- 7. the status board (traffic-light grid) sees both agents --- #
        grid = Agent(base, "observer")._req("GET", "/grid")
        check("grid shows both acting agents",
              "orchestrator" in grid["agents"] and "worker" in grid["agents"],
              str(list(grid["agents"])))
        check("grid current_state is terminal",
              grid["current_state"] == frame["current_state"],
              grid["current_state"])

        # --- 8. the trace retained both ok and rejected moves ------------ #
        trace = Agent(base, "observer")._req("GET", "/trace")["trace"]
        statuses = {e["status"] for e in trace}
        check("trace retained ok and rejected entries",
              {"ok", "rejected"} <= statuses, str(sorted(statuses)))

    finally:
        httpd.shutdown()

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    total = len(RESULTS)
    print(f"\n{passed}/{total} checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(run())
