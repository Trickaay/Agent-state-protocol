"""
ASP shared multi-client runtime (sketch).

One long-lived process holds ONE state machine instance. Any number of clients
(Claude Code, Codex, Gemini / Antigravity, or this host's own subagents) connect
over HTTP and coordinate through the SAME shared state. This is the piece the
stdio prototype lacks: asp_runtime.py keeps state in module-level globals, which
means one agent per process and no shared state to coordinate on.

Two layers, deliberately separable:

  - SharedASPRuntime : the core. Loads a manifest, holds the state + context +
                       trace under a lock, validates every step against the
                       CURRENT frame, and applies legal ones. No server needed
                       to use or test it.
  - build_server()   : a threaded HTTP layer over the core, exposing
                       /frame /step /grid /trace /health.

This is a design sketch, not hardened infrastructure: localhost only, no auth,
in-memory state, one machine per process. The cloud substrate later swaps this
backing (store + transport) while keeping the same frame/step contract.

Python 3.8+, standard library only.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs


ASP_VERSION = "0.1"


# --------------------------------------------------------------------------- #
# Core: the shared state machine                                              #
# --------------------------------------------------------------------------- #

class StepError(Exception):
    """A guard rejection, carrying a coded diagnostic."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message}


# --------------------------------------------------------------------------- #
# Tool providers: the seam the DAEMON tool engine plugs into                  #
# --------------------------------------------------------------------------- #

class ToolProvider:
    """Where tools come from. The runtime never hardcodes tools: it asks a
    provider what exists (catalog) and to run one (execute). A future backend
    such as the DAEMON tool engine / workbench implements this interface, so the
    agent neither writes nor directly calls tools -- it switches state to
    request them and the provider serves them.
    """

    def catalog(self) -> list:
        """Every tool/skill this provider offers: [{name, kind, description}]."""
        raise NotImplementedError

    def execute(self, name: str, args: dict) -> dict:
        raise NotImplementedError

    def register(self, name: str, fn) -> None:
        raise NotImplementedError("this provider does not support register()")


class ManifestToolProvider(ToolProvider):
    """Default provider: the catalogue is every tool named across the manifest's
    states; execution is a registered function if one exists, else a visible
    stub so the machine runs end-to-end without real backends wired in.
    """

    def __init__(self, manifest: dict):
        self._overrides: dict = {}
        self._catalog: dict = {}
        for st in manifest.get("states", {}).values():
            for t in st.get("allowed_tools", []) or []:
                if isinstance(t, str):
                    self._catalog.setdefault(
                        t, {"name": t, "kind": "tool", "description": ""})
                else:
                    self._catalog[t["name"]] = {
                        "name": t["name"],
                        "kind": t.get("kind", "tool"),
                        "description": t.get("description", ""),
                    }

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


class SharedASPRuntime:
    """One manifest, one live state, shared across every client that connects."""

    def __init__(self, manifest: dict, tool_provider: "ToolProvider | None" = None):
        self.manifest = manifest
        self.context_schema = manifest.get("context_schema", {})
        self.current_state = manifest["initial_state"]
        # Context starts with every declared key present and unset.
        self.context = {k: None for k in self.context_schema}
        self.seq = 0
        self.trace: list[dict] = []
        # The traffic-light / status board: one row per agent that has acted.
        self.agents: dict[str, dict] = {}
        # Tools come from a pluggable provider, NOT a hardcoded dict. The default
        # derives its catalogue from the manifest and stubs execution; a real
        # backend (e.g. the DAEMON tool engine / workbench) implements the same
        # ToolProvider interface and drops in here unchanged.
        self.provider: ToolProvider = tool_provider or ManifestToolProvider(manifest)
        # Optional role model. If no tool/transition declares `roles`, the machine
        # is ungated and every role may do everything (backward compatible).
        self.roles: list = list(manifest.get("roles", []))
        self._role_gated = self._compute_role_gated()
        # Re-entrant so get_frame() can be called while step() holds the lock.
        self._lock = threading.RLock()

    # -- tool registry ----------------------------------------------------- #

    def register_tool(self, name: str, fn) -> None:
        """Convenience: override one tool's execution on the default provider."""
        self.provider.register(name, fn)

    def _run_tool(self, name: str, args: dict) -> dict:
        return self.provider.execute(name, args)

    # -- manifest helpers -------------------------------------------------- #

    def _state(self, name: str) -> dict:
        return self.manifest["states"][name]

    @staticmethod
    def _tool_names(state: dict) -> set:
        """allowed_tools items may be bare strings or {name, ...} objects."""
        names = set()
        for t in state.get("allowed_tools", []) or []:
            names.add(t if isinstance(t, str) else t.get("name"))
        return names

    @staticmethod
    def _transition_targets(state: dict) -> set:
        return {t["target"] for t in state.get("transitions", []) or []}

    # -- role model -------------------------------------------------------- #

    def _compute_role_gated(self) -> bool:
        """True if any tool or transition anywhere declares `roles`."""
        for st in self.manifest.get("states", {}).values():
            for t in st.get("allowed_tools", []) or []:
                if isinstance(t, dict) and t.get("roles"):
                    return True
            for tr in st.get("transitions", []) or []:
                if tr.get("roles"):
                    return True
        return False

    @staticmethod
    def _entry_roles(entry):
        """Roles declared on a tool/transition entry; None means open to all."""
        if isinstance(entry, dict):
            return entry.get("roles")
        return None

    @staticmethod
    def _role_ok(allowed_roles, role) -> bool:
        return allowed_roles is None or role in (allowed_roles or [])

    def _tool_entry(self, state, name):
        for t in state.get("allowed_tools", []) or []:
            tn = t if isinstance(t, str) else t.get("name")
            if tn == name:
                return t
        return None

    def _tool_roles(self, state, name):
        return self._entry_roles(self._tool_entry(state, name))

    def _transition_entry(self, state, target):
        for tr in state.get("transitions", []) or []:
            if tr.get("target") == target:
                return tr
        return None

    def _transition_roles(self, state, target):
        tr = self._transition_entry(state, target)
        return tr.get("roles") if tr else None

    # -- frame (host -> agent) --------------------------------------------- #

    def get_frame(self, agent_role: str | None = None) -> dict:
        with self._lock:
            state = self._state(self.current_state)
            tools = state.get("allowed_tools", []) or []
            transitions = state.get("transitions", []) or []
            # Role-scope the frame: a gated machine shows a role ONLY the tools
            # and transitions it may use -- the attention budget, per role.
            if self._role_gated and agent_role:
                tools = [t for t in tools
                         if self._role_ok(self._entry_roles(t), agent_role)]
                transitions = [tr for tr in transitions
                               if self._role_ok(tr.get("roles"), agent_role)]
            return {
                "asp": ASP_VERSION,
                "type": "frame",
                "seq": self.seq,
                "agent_role": agent_role or self.manifest.get("agent_role"),
                "current_state": self.current_state,
                "goal": state["goal"],
                "context": dict(self.context),
                "allowed_tools": tools,
                "available_transitions": transitions,
                "is_terminal": bool(state.get("is_terminal", False)),
            }

    # -- step (agent -> host) ---------------------------------------------- #

    def step(self, packet: dict, agent_role: str | None = None) -> dict:
        """Validate a step against the current frame; apply it only if legal.

        Returns a step-result: {status, errors, tool_output, next_frame}.
        On rejection NOTHING is mutated — the guard is the capability boundary.
        """
        role = agent_role or packet.get("agent_role") or "anonymous"
        with self._lock:
            state = self._state(self.current_state)
            errors: list[dict] = []

            patch = packet.get("context_patch") or {}
            tool_call = packet.get("tool_call")
            transition_to = packet.get("transition_to")

            # Guard 1: context patch keys must be declared.
            for key in patch:
                if key not in self.context_schema:
                    errors.append(StepError(
                        "ASP_CONTEXT_KEY",
                        f"context key '{key}' is not in the manifest's context_schema",
                    ).as_dict())

            # Guard 2: a tool call must be legal in this state AND for this role.
            if tool_call is not None:
                name = tool_call.get("name")
                if name not in self._tool_names(state):
                    errors.append(StepError(
                        "ASP_GUARD_TOOL",
                        f"tool '{name}' is not allowed in state '{self.current_state}'",
                    ).as_dict())
                elif not self._role_ok(self._tool_roles(state, name), role):
                    errors.append(StepError(
                        "ASP_ROLE_TOOL",
                        f"role '{role}' may not call tool '{name}' "
                        f"in state '{self.current_state}'",
                    ).as_dict())

            # Guard 3: a transition must be legal from this state AND for this role.
            if transition_to is not None:
                if state.get("is_terminal"):
                    errors.append(StepError(
                        "ASP_TERMINAL",
                        f"state '{self.current_state}' is terminal; no transitions",
                    ).as_dict())
                elif transition_to not in self._transition_targets(state):
                    errors.append(StepError(
                        "ASP_GUARD_TRANSITION",
                        f"transition to '{transition_to}' is not available "
                        f"from state '{self.current_state}'",
                    ).as_dict())
                elif not self._role_ok(self._transition_roles(state, transition_to), role):
                    errors.append(StepError(
                        "ASP_ROLE_TRANSITION",
                        f"role '{role}' may not transition to '{transition_to}' "
                        f"from state '{self.current_state}'",
                    ).as_dict())

            if errors:
                self._record(role, self.current_state, self.current_state,
                             tool_call, "rejected", errors)
                return {
                    "status": "rejected",
                    "errors": errors,
                    "tool_output": None,
                    "next_frame": self.get_frame(role),
                }

            # --- legal: apply the move ---------------------------------- #
            state_before = self.current_state
            self.context.update(patch)

            tool_output = None
            if tool_call is not None:
                tool_output = self._run_tool(tool_call["name"],
                                             tool_call.get("args", {}))

            if transition_to is not None:
                self.current_state = transition_to

            self.seq += 1
            self._record(role, state_before, self.current_state,
                         tool_call, "ok", [])

            return {
                "status": "ok",
                "errors": [],
                "tool_output": tool_output,
                "next_frame": self.get_frame(role),
            }

    # -- observability ----------------------------------------------------- #

    def _record(self, role, before, after, tool_call, status, errors) -> None:
        entry = {
            "seq": self.seq,
            "agent": role,
            "state_before": before,
            "state_after": after,
            "tool": (tool_call or {}).get("name"),
            "status": status,
            "errors": errors,
            "ts": round(time.time(), 3),
        }
        self.trace.append(entry)
        # Update this agent's row on the status board.
        self.agents[role] = {
            "last_seq": self.seq,
            "state": after,
            "status": status,
            "last_tool": entry["tool"],
        }

    def grid(self) -> dict:
        """The cross-agent status board (the traffic-light grid's status form).

        For an LLM manifest like this, cells are a role's last state + status.
        With a DRA hypergraph manifest the same board carries ternary signals
        per (node, field) instead — same shape, richer cells.
        """
        with self._lock:
            return {
                "seq": self.seq,
                "current_state": self.current_state,
                "context": dict(self.context),
                "agents": {r: dict(v) for r, v in self.agents.items()},
            }

    def _states_granting(self, tool_name: str) -> list:
        return [
            name for name, st in self.manifest["states"].items()
            if tool_name in self._tool_names(st)
        ]

    def workbench(self, agent_role: str | None = None) -> dict:
        """The tool bench / workbench grid: every tool the provider offers, with
        which states grant it and whether it is reachable NOW.

            signal = "go"      -> allowed in the current state (call it now)
                     "caution" -> granted by another state (transition to request)
                     "stop"    -> on the bench but no state grants it (needs wiring)

        This is the hook for the DAEMON tool engine: the provider can advertise a
        whole bench of tools/skills; the state machine decides reachability, and
        the agent "requests" a tool by transitioning into the state that grants it.
        """
        with self._lock:
            state = self._state(self.current_state)
            current = self._tool_names(state)
            rows = []
            for item in self.provider.catalog():
                name = item["name"]
                granted_in = self._states_granting(name)
                if name in current:
                    signal = "go"
                elif granted_in:
                    signal = "caution"
                else:
                    signal = "stop"
                roles = self._tool_roles(state, name) if name in current else None
                row = {
                    "name": name,
                    "kind": item.get("kind", "tool"),
                    "description": item.get("description", ""),
                    "granted_in": granted_in,
                    "available_now": name in current,
                    "signal": signal,
                    "roles": roles,
                }
                if agent_role is not None and name in current:
                    row["role_allowed"] = self._role_ok(roles, agent_role)
                rows.append(row)
            return {
                "seq": self.seq,
                "current_state": self.current_state,
                "agent_role": agent_role,
                "tools": rows,
            }

    def recent_trace(self, limit: int = 50) -> list:
        with self._lock:
            return list(self.trace[-limit:])


# --------------------------------------------------------------------------- #
# HTTP layer                                                                  #
# --------------------------------------------------------------------------- #

class _Handler(BaseHTTPRequestHandler):

    # Silence the default per-request stderr logging; the test wants clean output.
    def log_message(self, *args):  # noqa: D401
        pass

    @property
    def runtime(self) -> SharedASPRuntime:
        return self.server.runtime  # type: ignore[attr-defined]

    def _send(self, code: int, payload: dict) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _agent(self, query: dict, body: dict | None = None) -> str | None:
        if "agent" in query:
            return query["agent"][0]
        if body:
            return body.get("agent_role")
        return None

    def do_GET(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        route = parsed.path.rstrip("/") or "/"
        if route == "/health":
            self._send(200, {"ok": True, "asp": ASP_VERSION})
        elif route == "/frame":
            self._send(200, self.runtime.get_frame(self._agent(query)))
        elif route == "/grid":
            self._send(200, self.runtime.grid())
        elif route == "/workbench":
            self._send(200, self.runtime.workbench(self._agent(query)))
        elif route == "/trace":
            limit = int(query.get("limit", ["50"])[0])
            self._send(200, {"trace": self.runtime.recent_trace(limit)})
        else:
            self._send(404, {"error": f"no route {route}"})

    def do_POST(self):
        parsed = urlparse(self.path)
        query = parse_qs(parsed.query)
        route = parsed.path.rstrip("/") or "/"
        length = int(self.headers.get("Content-Length", 0))
        raw = self.rfile.read(length) if length else b"{}"
        try:
            packet = json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError as exc:
            self._send(400, {"error": f"invalid JSON: {exc}"})
            return
        if route == "/step":
            result = self.runtime.step(packet, self._agent(query, packet))
            self._send(200, result)
        else:
            self._send(404, {"error": f"no route {route}"})


def load_manifest(path: str) -> dict:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def make_runtime(spec: dict):
    """Pick the runtime kind from the document shape: a DRA hypergraph (it has
    `tvt_transitions` / `carrier`) gets the deterministic DRAHypergraphRuntime;
    anything else is a states-manifest for SharedASPRuntime. Both present the
    same get_frame / step / workbench / grid surface, so the server and MCP
    layers serve either identically. Imported lazily to avoid a circular import.
    """
    if "tvt_transitions" in spec or "carrier" in spec:
        from asp_dra import DRAHypergraphRuntime
        return DRAHypergraphRuntime(spec)
    return SharedASPRuntime(spec)


def build_server(manifest: dict, host: str = "127.0.0.1", port: int = 8765):
    """Return a ThreadingHTTPServer with the right runtime attached.

    A ThreadingHTTPServer serves each request on its own thread; the runtime's
    RLock serialises all state access, so concurrent clients stay consistent.
    """
    httpd = ThreadingHTTPServer((host, port), _Handler)
    httpd.runtime = make_runtime(manifest)  # type: ignore[attr-defined]
    return httpd


def serve(manifest_path: str, host: str = "127.0.0.1", port: int = 8765) -> None:
    httpd = build_server(load_manifest(manifest_path), host, port)
    print(f"ASP shared runtime on http://{host}:{port}  "
          f"(manifest: {manifest_path}, initial_state: "
          f"{httpd.runtime.current_state})")  # type: ignore[attr-defined]
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        httpd.shutdown()


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="ASP shared multi-client runtime")
    ap.add_argument("manifest", nargs="?", default="manifest.json")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    args = ap.parse_args()
    serve(args.manifest, args.host, args.port)
