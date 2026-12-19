"""
Role-gating test for the ASP shared runtime (asp_server.py).

Uses manifest_roles.json: a role-gated machine where a 'worker' calls tools and
an 'orchestrator' commits transitions. Proves, in-process (gating is runtime
logic, transport-independent -- the HTTP/MCP paths are already covered):

  - the frame is ROLE-SCOPED: each role sees only the tools/transitions it may use
  - a tool call by the wrong role is rejected (ASP_ROLE_TOOL) and mutates nothing
  - a transition by the wrong role is rejected (ASP_ROLE_TRANSITION)
  - a tool with no declared roles is open to any role
  - the workbench reports role_allowed per tool

Run:  python test_role_gating.py        (exit 0 = all pass, 1 = a failure)
"""

from __future__ import annotations

import os

from asp_server import SharedASPRuntime, load_manifest


HERE = os.path.dirname(os.path.abspath(__file__))
RESULTS: list[bool] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append(bool(ok))
    mark = "PASS" if ok else "FAIL"
    line = f"  [{mark}] {name}"
    if detail:
        line += f"  -- {detail}"
    print(line)


def tool_names(frame: dict) -> set:
    return {t if isinstance(t, str) else t["name"] for t in frame["allowed_tools"]}


def targets(frame: dict) -> set:
    return {t["target"] for t in frame["available_transitions"]}


def run() -> int:
    rt = SharedASPRuntime(load_manifest(os.path.join(HERE, "manifest_roles.json")))

    # --- 1. role-scoped frames (no mutation) ------------------------------ #
    fw = rt.get_frame("worker")
    check("worker frame shows its tools (+ the open 'ping')",
          tool_names(fw) == {"gather_data", "ping"}, str(tool_names(fw)))
    check("worker frame hides transitions (orchestrator-only)",
          targets(fw) == set(), str(targets(fw)))

    fo = rt.get_frame("orchestrator")
    check("orchestrator frame hides worker-only tools",
          tool_names(fo) == {"ping"}, str(tool_names(fo)))
    check("orchestrator frame shows the transition",
          targets(fo) == {"processing"}, str(targets(fo)))

    # --- 2. wrong-role moves rejected, state untouched -------------------- #
    r = rt.step({"tool_call": {"name": "gather_data", "args": {}}}, "orchestrator")
    check("orchestrator calling a worker tool -> ASP_ROLE_TOOL",
          r["status"] == "rejected"
          and any(e["code"] == "ASP_ROLE_TOOL" for e in r["errors"]),
          str([e["code"] for e in r["errors"]]))

    r = rt.step({"transition_to": "processing"}, "worker")
    check("worker committing a transition -> ASP_ROLE_TRANSITION",
          r["status"] == "rejected"
          and any(e["code"] == "ASP_ROLE_TRANSITION" for e in r["errors"]),
          str([e["code"] for e in r["errors"]]))

    check("rejections kept state at 'collecting'",
          rt.current_state == "collecting", rt.current_state)

    # --- 3. right-role moves + open tool ---------------------------------- #
    r = rt.step({"tool_call": {"name": "gather_data", "args": {"source": "db"}}},
                "worker")
    check("worker calling its own tool accepted", r["status"] == "ok", r["status"])

    r = rt.step({"tool_call": {"name": "ping", "args": {}}}, "orchestrator")
    check("open tool (no roles) callable by any role", r["status"] == "ok", r["status"])

    # --- 4. workbench role_allowed ---------------------------------------- #
    wb_w = {t["name"]: t for t in rt.workbench("worker")["tools"]}
    check("workbench: worker IS allowed gather_data",
          wb_w["gather_data"].get("role_allowed") is True, str(wb_w["gather_data"]))
    wb_o = {t["name"]: t for t in rt.workbench("orchestrator")["tools"]}
    check("workbench: orchestrator is NOT allowed gather_data",
          wb_o["gather_data"].get("role_allowed") is False, str(wb_o["gather_data"]))

    # --- 5. orchestrator drives through to terminal ----------------------- #
    r = rt.step({"transition_to": "processing"}, "orchestrator")
    check("orchestrator transition accepted -> processing",
          r["status"] == "ok" and rt.current_state == "processing", rt.current_state)

    check("worker sees only 'compute' in processing",
          tool_names(rt.get_frame("worker")) == {"compute"},
          str(tool_names(rt.get_frame("worker"))))

    r = rt.step({"transition_to": "done"}, "orchestrator")
    check("orchestrator reaches terminal 'done'",
          r["status"] == "ok" and rt.current_state == "done", rt.current_state)

    passed = sum(RESULTS)
    total = len(RESULTS)
    print(f"\n{passed}/{total} checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(run())
