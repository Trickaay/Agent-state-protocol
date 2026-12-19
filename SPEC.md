# Agent State Protocol (ASP) — Specification

**Version 0.1 · experimental**

ASP puts a small state machine between an agent and its tools. At any moment the
agent is handed a **frame** — the current goal, the current context, and *only*
the tools and transitions that are legal right now — and it replies with a
**step**. The state machine is therefore two things at once: the **capability
boundary** (the host rejects anything the current state doesn't allow) and the
**attention budget** (the agent never sees more than the current state exposes).

ASP is transport-neutral. Its reference binding is **MCP** (Model Context
Protocol): the host is an MCP server exposing a tiny, fixed set of verbs, and any
MCP-capable agent — on any provider — can drive it. Nothing in the protocol is
specific to a vendor or model.

> Conformance keywords MUST / SHOULD / MAY are used in the usual sense.

---

## 1. Actors

- **Host** — owns the manifest and the live state; builds frames; validates and
  applies steps; enforces the guards. The host is the only authority.
- **Agent** — receives a frame, decides one move, sends a step. An agent may be
  any LLM-driven or programmatic client.
- **Shared host** — one host MAY serve many agents against one state machine;
  they coordinate through the shared state. State is per-machine, not per-agent.

---

## 2. Transport binding (MCP)

A conforming MCP host MUST expose two tools:

- **`asp_get_frame`** — returns the current frame. Input: optional `agent_role`.
- **`asp_step`** — applies one step. Input: the step's action fields (below).

It SHOULD expose:

- **`asp_workbench`** — the tool catalogue with a reachability signal per tool
  (see §7). Input: optional `agent_role`.

The reference transport is newline-delimited JSON-RPC 2.0 over stdio, with the
methods `initialize`, `tools/list`, `tools/call`. The capability surface a client
should reason about is the **frame**, not `tools/list`: `tools/list` stays small
and constant (the verbs above); what the agent may actually *do* is whatever the
current frame exposes.

Other transports (e.g. streamable HTTP) MAY be used; the reference
implementation also serves the same operations over plain HTTP
(`/frame`, `/step`, `/workbench`, `/grid`, `/trace`).

---

## 3. Documents

All documents are JSON. Packets carry `"asp": "0.1"`; the manifest SHOULD carry
`"asp_version": "0.1"` (optional but recommended — when present it must be
`"0.1"`; the runtime ignores it). JSON Schemas (Draft 2020-12) for every type are
in [`schemas/`](schemas/).

### 3.1 Manifest — the machine (host-authored)

```
{
  "asp_version": "0.1",
  "agent_role": "<role the agent plays>",
  "initial_state": "<state name>",
  "roles": ["<role>", ...],                      // optional; see §6
  "context_schema": { "<key>": "<type descriptor>", ... },
  "states": {
    "<name>": {
      "goal": "<what to achieve here>",
      "allowed_tools": [ "<tool>" | {"name","description?","params?","roles?"} ],
      "transitions": [ {"target","condition","roles?"} ],
      "is_terminal": false
    }
  }
}
```

- `context_schema` values are human-readable type descriptors in 0.1 (e.g.
  `"string | null"`).
- A tool entry MAY be a bare string (name only) or an object.
- `is_terminal: true` states MUST NOT declare transitions.
- `initial_state` and every transition `target` MUST be keys of `states`
  (a host-level check, not expressible in JSON Schema).

### 3.2 Frame — host → agent

```
{
  "asp": "0.1", "type": "frame", "seq": <int>,
  "agent_role": "<role>",
  "current_state": "<name>",
  "goal": "<goal of current state>",
  "context": { ... },                 // current values of declared keys
  "allowed_tools": [ ... ],           // legal here (role-scoped if gated)
  "available_transitions": [ ... ],   // legal here (role-scoped if gated)
  "is_terminal": false,
  "mode": "dra"                       // present only for the DRA variant (§5)
}
```

### 3.3 Step — agent → host

```
{
  "asp": "0.1", "type": "step", "seq": <int>,
  "context_patch": { ... } | null,    // partial context update
  "tool_call": {"name","args"} | null,
  "transition_to": "<name>" | null,
  "message_to_user": "<text>" | null,
  "input": "<text>"                   // DRA machines only (§5)
}
```

Any action field MAY be null/absent. A step MAY do several things at once
(patch context, call a tool, transition).

### 3.4 Step-result — host → agent

```
{
  "status": "ok" | "rejected" | "open_witness_gap" | "missing_witness",
  "errors": [ {"code","message"}, ... ],
  "tool_output": <any> | null,
  "next_frame": { ...frame... },
  "dra": { ... }                      // DRA detail, DRA variant only (§5)
}
```

---

## 4. Guards

Every step is validated against the **current** frame before anything changes.
If any guard fails the step is **rejected and nothing is mutated** — the guard is
the capability boundary. Each error carries a stable code:

| Code | Meaning |
|---|---|
| `ASP_GUARD_TOOL` | tool not allowed in the current state |
| `ASP_GUARD_TRANSITION` | transition not available from the current state |
| `ASP_CONTEXT_KEY` | a `context_patch` key is not in `context_schema` |
| `ASP_TERMINAL` | attempted to transition out of a terminal state |
| `ASP_ROLE_TOOL` | the acting role may not call this tool (§6) |
| `ASP_ROLE_TRANSITION` | the acting role may not make this transition (§6) |
| `ASP_MISSING_WITNESS` | DRA: a required witness was absent (§5) |
| `ASP_OPEN_WITNESS_GAP` | DRA: no operator fired for the input (§5) |

The following are host-level (cross-document) checks beyond JSON Schema and MUST
be enforced by the host: `initial_state` and transition targets exist; a
`context_patch` key is declared; a `tool_call.name` is in the current frame's
`allowed_tools`; a `transition_to` is one of the current frame's
`available_transitions`.

---

## 5. Two runtime kinds

Both present the **same** frame/step surface, so a client cannot tell (and need
not care) which backs a given machine.

- **LLM-driven** — transition `condition`s are natural language the agent judges;
  the host enforces only legality. (`asp-manifest` document.)
- **DRA-driven** — deterministic and invertible. The agent sends `input`; the
  host maps it to a ternary `{-1, 0, +1}` state tensor, contracts it against each
  operator's tensor (`Y = Σ T·X`, projected back onto the carrier), and fires the
  one operator whose guard's `required_sign` matches. The emitted transition and
  tool call are determined by the algebra, with tool arguments reconstructed from
  retained **witnesses** (which make the mapping invertible). (`asp-hypergraph`
  document.) Frames carry `"mode": "dra"`; step-results carry a `dra` block with
  the `operator_id`, the `X`/`Y` tensors, the witnesses, and any gap.

The DRA ternary grid is a "traffic-light" grid: the carrier `[-1, 0, +1]` is
stop / caution / go, each field is a column, and the live `X`/`Y` tensors are the
grid lit up.

---

## 6. Roles (optional)

A machine with no `roles` declared anywhere is **ungated**: every role may do
everything. When tools or transitions declare `roles`:

- a `tool_call` by a role not listed on that tool → `ASP_ROLE_TOOL`;
- a `transition_to` by a role not listed on that transition → `ASP_ROLE_TRANSITION`;
- the **frame is role-scoped**: a role is shown only the tools and transitions it
  may use. (This is how one host runs an "orchestrator" that may drive
  transitions alongside "workers" that may only call tools.)

The acting role is supplied by the client (`agent_role`). In 0.1 the role is
**self-asserted**: gating is policy, not security, until a transport binds a role
to an authenticated identity.

---

## 7. Workbench

`asp_workbench` returns every tool a host's tool provider offers, with a
reachability signal:

- `go` — allowed in the current state (call it now);
- `caution` — granted by another state / fireable by an operator (reach it by
  transitioning);
- `stop` — offered by the provider but no state grants it (needs wiring).

With an `agent_role` each row also reports `role_allowed`. Tool execution is
delegated to a pluggable **tool provider**, so a host MAY source tools from any
backend without changing the protocol.

---

## 8. Sequence & coordination

`seq` is the machine's **state version**, not a message counter. It increments on
each legal step; a rejected step does **not** advance it. Because state is shared
per-machine, concurrent agents observe one monotonic `seq`, and a rejected
attempt is visible in the trace at the version it was attempted against.

---

## 9. Conformance

A conforming **host** MUST: expose `asp_get_frame` and `asp_step`; enforce every
guard in §4; leave state unchanged on any rejection; and ensure a frame exposes
only tools and transitions legal in the current state (role-scoped when gated).

A conforming **client** MUST: treat the frame as its whole capability surface —
only call tools present in `allowed_tools` and only request transitions present
in `available_transitions` — and carry `"asp": "0.1"` on every step.

---

## 10. Versioning

`0.1` is experimental; breaking changes are expected before `1.0`. A host SHOULD
reject a document whose major/minor version it does not understand. Clients
SHOULD send the version they target.
