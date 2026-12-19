# Agent State Protocol (ASP)

**A tiny JSON protocol that puts a state machine between an agent and its tools.**
The current state defines, at once, *what the agent can see* and *what it is
allowed to do*. The state machine is both the capability boundary and the
attention budget.

ASP does not replace MCP — it rides it. **MCP is the transport; ASP is the
control flow.** The runtime is an MCP server exposing just two verbs:

- `asp_get_frame` — the agent's whole situation *right now*: the goal, the
  context, and only the tools and transitions legal in the current state.
- `asp_step` — the agent's one move: patch context, call one allowed tool,
  and/or transition. Illegal moves are rejected with a coded guard and change
  nothing.

## The idea

A normal tool-calling setup shows the model every tool, every turn, and trusts
it to behave. ASP inverts that: the model sees a **frame** — a small, digestible
slice of a state machine — and the server *enforces* the boundary. A tool that
isn't allowed in this state can't be called; a transition that isn't offered
can't be taken.

Two documents carry it:

| Document | Direction | Role |
|---|---|---|
| **frame** | host → agent | current state, goal, context, the legal tools + transitions |
| **step**  | agent → host | one move: context patch, tool call, transition, message |

Both are slices of one authored document — the **manifest** — which is the whole
state graph (states, goals, allowed tools, transitions). A frame is simply the
manifest evaluated at the current state.

## Guards

Every step is validated against the current frame before anything mutates. Each
rejection carries a coded diagnostic:

- `ASP_GUARD_TOOL` — tool not allowed in this state
- `ASP_GUARD_TRANSITION` — transition not available from this state
- `ASP_CONTEXT_KEY` — context patch touched an undeclared key
- `ASP_TERMINAL` — attempted to transition out of a terminal state
- `ASP_ROLE_TOOL` / `ASP_ROLE_TRANSITION` — the acting role may not do this

## Roles (optional)

Tools and transitions may declare `roles`. A machine with no `roles` anywhere is
ungated (every role may do everything). When roles are declared, the frame is
*role-scoped*: a worker sees only its tools, an orchestrator sees the
transitions it may drive. See [`manifest_roles.json`](manifest_roles.json).

> Note: a role is **self-asserted** today — this is policy, not security, until
> client authentication binds a token to a role.

## Two variants

- **LLM-driven** — transition conditions are natural language the model judges;
  the runtime enforces only legality. See [`manifest.json`](manifest.json).
- **DRA-driven** — a deterministic, invertible variant: input maps to a ternary
  `{-1, 0, +1}` tensor (a "traffic-light grid"), operators contract it, and
  guards are machine-checkable. See [`dra_hypergraph.json`](dra_hypergraph.json)
  and the `asp-hypergraph` schema.

## Schemas

JSON Schema (Draft 2020-12) for every document type, in [`schemas/`](schemas/):
`asp-manifest`, `asp-frame`, `asp-step`, `asp-hypergraph`. Validate with any
Draft 2020-12 validator.

## Specification & integration

- **[SPEC.md](SPEC.md)** — the provider-neutral protocol specification: the
  document types, the guards, the MCP transport binding, and conformance.
- **[PROVIDERS.md](PROVIDERS.md)** — how to connect ASP to Claude Code, OpenAI
  Codex, Gemini CLI, OpenCode, or any MCP client.
- **[CONFORMANCE.md](CONFORMANCE.md)** — the black-box harness that certifies any
  ASP server (`core` / `roles` / `dra` / `http` levels), in any language.

## Runtime

- [`asp_server.py`](asp_server.py) — a shared, multi-client runtime: one process
  holds one state machine; any number of clients coordinate through shared state
  over HTTP (`/frame`, `/step`, `/grid`, `/workbench`, `/trace`). Tool execution
  goes through a pluggable `ToolProvider`.
- [`asp_mcp.py`](asp_mcp.py) — the same runtime exposed as an MCP stdio server,
  so any MCP client can drive it.

## Quick start

```sh
# run the reference state machine as an MCP server
python asp_mcp.py manifest.json

# or as a shared HTTP server
python asp_server.py manifest.json --port 8765
```

Tests (standard library only, no dependencies):

```sh
python test_two_agents.py    # two clients coordinating over shared state
python test_mcp_stdio.py     # the MCP stdio surface
python test_role_gating.py   # per-role gating
```

## Status

Experimental. The runtime is a working sketch: localhost, no auth, in-memory
state, stub tool execution. The protocol (frame / step / manifest / hypergraph)
is the stable part.

## License

MIT — see [LICENSE](LICENSE).

A Cross Dynamics project by Richard Cross.
