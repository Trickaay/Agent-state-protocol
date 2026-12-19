"""
DRA hypergraph runtime: the deterministic, invertible ASP variant.

Where SharedASPRuntime lets the agent CHOOSE a tool/transition and only checks
legality, the DRA runtime removes the choice: the agent supplies input text, and
the ternary algebra decides. The pipeline (from dra_asp_engine.DRAHypergraphEngine):

    input --represention_map--> X  (ternary {-1,0,+1} state tensor + witnesses)
          --contract_tvt------> Y  (Y = sum(T*X), projected back onto the carrier)
          --guard-------------> the one operator whose required_sign matches fires
          --emit--------------> a DETERMINISTIC transition + tool call, with args
                                reconstructed from the retained witnesses

It presents the SAME surface as SharedASPRuntime (get_frame / step / workbench /
grid / recent_trace), so asp_server and asp_mcp serve it identically -- see
asp_server.make_runtime(). Tool execution still goes through a ToolProvider, so
the DAEMON tool engine plugs in here too.

The ternary grid IS the traffic-light grid: carrier [-1,0,+1] = stop/caution/go,
each field a column, the live X/Y tensors the grid lit up (see grid()).

Python 3.8+, standard library + dra_asp_engine only.
"""

from __future__ import annotations

import threading
import time

from dra_asp_engine import DRAHypergraphEngine
from asp_server import ToolProvider


ASP_VERSION = "0.1"


class HypergraphToolProvider(ToolProvider):
    """Catalogue = every tool an operator can emit; execution stubbed unless a
    real function is registered (the DAEMON engine would register here)."""

    def __init__(self, spec: dict):
        self._overrides: dict = {}
        self._catalog: dict = {}
        for op in spec.get("tvt_transitions", []) or []:
            name = (op.get("emit") or {}).get("tool_name")
            if name:
                self._catalog.setdefault(
                    name, {"name": name, "kind": "tool",
                           "description": op.get("description", "")})

    def catalog(self) -> list:
        return list(self._catalog.values())

    def register(self, name: str, fn) -> None:
        self._overrides[name] = fn
        self._catalog.setdefault(name, {"name": name, "kind": "tool", "description": ""})

    def execute(self, name: str, args: dict) -> dict:
        fn = self._overrides.get(name)
        if fn is None:
            return {"stub": True, "tool": name, "args": args}
        return fn(args)


def _engine_from_spec(spec: dict) -> DRAHypergraphEngine:
    """Build the engine from an in-memory spec, reusing its math (representation_map,
    contract_tvt, step) without its file-reading __init__."""
    eng = DRAHypergraphEngine.__new__(DRAHypergraphEngine)
    eng.spec = spec
    eng.fields = list(spec["fields"].keys())
    eng.lexicon = spec["equivalence_lexicon"]
    eng.transitions = spec["tvt_transitions"]
    eng.seq = 0
    eng.current_asp_state = spec.get("initial_state", "listening")
    return eng


def _dra_errors(dra: dict, status: str) -> list:
    if status == "missing_witness":
        return [{"code": "ASP_MISSING_WITNESS",
                 "message": f"missing required witnesses: {dra.get('missing')}"}]
    if status == "open_witness_gap":
        return [{"code": "ASP_OPEN_WITNESS_GAP",
                 "message": f"no operator fired; unknown tokens: {dra.get('unknown_tokens')}"}]
    return []


class DRAHypergraphRuntime:
    """A shared, deterministic ASP runtime backed by a DRA ternary hypergraph."""

    def __init__(self, spec: dict, tool_provider: "ToolProvider | None" = None):
        self.spec = spec
        self.engine = _engine_from_spec(spec)
        self.carrier = spec.get("carrier", [-1, 0, 1])
        self.fields = spec["fields"]
        self.provider: ToolProvider = tool_provider or HypergraphToolProvider(spec)
        self.trace: list[dict] = []
        self.agents: dict[str, dict] = {}
        self.last: dict = {"X": {}, "Y": {}, "witnesses": {}, "operator_id": None}
        self._lock = threading.RLock()

    # -- shared surface ---------------------------------------------------- #

    def register_tool(self, name: str, fn) -> None:
        self.provider.register(name, fn)

    def _operators_as_transitions(self) -> list:
        out = []
        for op in self.spec["tvt_transitions"]:
            emit = op.get("emit") or {}
            out.append({
                "target": emit.get("transition_to"),
                "condition": op.get("description", ""),
                "operator_id": op.get("id"),
                "guard": op.get("guard_condition"),
                "tool_name": emit.get("tool_name"),
                "requires_witness": emit.get("requires_witness", []),
            })
        return out

    def _emittable_tools(self) -> list:
        names = []
        for op in self.spec["tvt_transitions"]:
            n = (op.get("emit") or {}).get("tool_name")
            if n and n not in names:
                names.append(n)
        return names

    def get_frame(self, agent_role: str | None = None) -> dict:
        with self._lock:
            return {
                "asp": ASP_VERSION,
                "type": "frame",
                "seq": self.engine.seq,
                "agent_role": agent_role or self.spec.get("agent_role", "DRA Agent"),
                "current_state": self.engine.current_asp_state,
                "goal": "Supply the next input; the ternary algebra determines "
                        "the action deterministically.",
                "context": {"carrier": self.carrier, "fields": self.fields},
                "allowed_tools": self._emittable_tools(),
                "available_transitions": self._operators_as_transitions(),
                "is_terminal": False,
                "mode": "dra",
            }

    def step(self, packet: dict, agent_role: str | None = None) -> dict:
        role = (agent_role
                or (packet.get("agent_role") if isinstance(packet, dict) else None)
                or "anonymous")
        raw = ""
        if isinstance(packet, dict):
            raw = packet.get("input") or packet.get("raw_input") or ""
        with self._lock:
            state_before = self.engine.current_asp_state
            dra = self.engine.step(raw)          # deterministic ASP step packet
            status = dra["status"]
            tool_call = dra.get("tool_call")
            tool_output = None
            if status == "ok" and tool_call:
                tool_output = self.provider.execute(tool_call["name"],
                                                    tool_call.get("args", {}))
            self.last = {
                "X": dra.get("X_tensor", {}),
                "Y": dra.get("Y_tensor", {}),
                "witnesses": dra.get("witnesses", {}),
                "operator_id": dra.get("operator_id"),
            }
            self._record(role, state_before, self.engine.current_asp_state,
                         tool_call, status)
            return {
                "status": status,
                "errors": _dra_errors(dra, status),
                "tool_output": tool_output,
                "dra": {
                    "operator_id": dra.get("operator_id"),
                    "X_tensor": dra.get("X_tensor"),
                    "Y_tensor": dra.get("Y_tensor"),
                    "witnesses": dra.get("witnesses"),
                    "unknown_tokens": dra.get("unknown_tokens"),
                    "missing": dra.get("missing"),
                    "tool_call": tool_call,
                },
                "next_frame": self.get_frame(role),
            }

    def workbench(self, agent_role: str | None = None) -> dict:
        with self._lock:
            rows = []
            for item in self.provider.catalog():
                name = item["name"]
                emitted_by = [op.get("id") for op in self.spec["tvt_transitions"]
                              if (op.get("emit") or {}).get("tool_name") == name]
                rows.append({
                    "name": name,
                    "kind": item.get("kind", "tool"),
                    "description": item.get("description", ""),
                    "emitted_by": emitted_by,
                    # Reachability is input-driven (an operator must fire), not
                    # state-gated: 'caution' = fireable, 'stop' = orphaned.
                    "signal": "caution" if emitted_by else "stop",
                    "roles": None,
                })
            return {
                "seq": self.engine.seq,
                "current_state": self.engine.current_asp_state,
                "agent_role": agent_role,
                "tools": rows,
            }

    def grid(self) -> dict:
        """The traffic-light grid: the carrier, the field columns, and the last
        lit X / Y tensors (node -> field -> signal)."""
        with self._lock:
            return {
                "seq": self.engine.seq,
                "current_state": self.engine.current_asp_state,
                "carrier": self.carrier,
                "fields": self.fields,
                "last_X": self.last["X"],
                "last_Y": self.last["Y"],
                "last_operator": self.last["operator_id"],
                "agents": {r: dict(v) for r, v in self.agents.items()},
            }

    def recent_trace(self, limit: int = 50) -> list:
        with self._lock:
            return list(self.trace[-limit:])

    def _record(self, role, before, after, tool_call, status) -> None:
        self.trace.append({
            "seq": self.engine.seq,
            "agent": role,
            "state_before": before,
            "state_after": after,
            "tool": (tool_call or {}).get("name"),
            "status": status,
            "ts": round(time.time(), 3),
        })
        self.agents[role] = {
            "last_seq": self.engine.seq,
            "state": after,
            "status": status,
            "last_tool": (tool_call or {}).get("name"),
        }
