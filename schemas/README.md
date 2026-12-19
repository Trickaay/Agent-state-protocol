# ASP JSON Schemas (v0.1)

JSON Schema (Draft 2020-12) for the three Agent State Protocol document types.

| Schema | Document | Direction | Role |
|---|---|---|---|
| `asp-manifest.schema.json` | the state machine | authored / loaded by host | the authoritative control graph: role, context schema, states, their goals, allowed tools and transitions |
| `asp-frame.schema.json` | a **frame** | host → agent | the agent's whole visible world for one turn: current state, goal, context, and only the tools/transitions legal here |
| `asp-step.schema.json` | a **step** | agent → host | the agent's one move: context patch, one tool call, chosen transition, message to user |
| `asp-hypergraph.schema.json` | the **DRA hypergraph** | authored / loaded by host | the deterministic variant: ternary carrier (traffic-light signals), semantic fields (grid columns), equivalence lexicon (representation map + witnesses), TVT operators (hard, machine-checkable guards) |

## Design decisions (so you can veto them)

These schemas are **faithful to the current prototype** — they validate your existing files — rather than an idealised redesign. Choices worth knowing:

1. **Version field is kept as-is per document.** The manifest uses `asp_version`; the frame/step packets use `asp`. Both are pinned to the constant `"0.1"`. (See *Harmonisations* for unifying these.)
2. **Tools accept two forms.** `allowed_tools` items may be a bare **string** (just the name, as in `manifest.json`) *or* an **object** `{ "name", "description?", "params?" }` (as in your `asp.frame packet` example). `params` maps an argument name to a type-descriptor string, e.g. `{"order_id": "string"}`. This resolves the shape mismatch between your runtime and your hand-written example without forcing a change.
3. **Context types are free-form strings in 0.1.** `context_schema` values are human-readable descriptors (`"string | null"`, `"refund | status | cancel | null"`). The schema checks they're strings, not that a context value matches the descriptor — that's a runtime/validator job for now.
4. **Transition `condition` is documented as a *soft* guard** — a natural-language condition the agent judges. The runtime enforces only that the chosen target is legal.
5. **Terminal states can't have transitions.** Enforced in the manifest schema (`is_terminal: true` ⇒ `transitions` must be empty/absent).
6. **`additionalProperties: false`** everywhere, so typos and stray keys are caught. Loosen a specific object if you want it open.

## What JSON Schema can't check (keep these in the runtime)

These are cross-field / cross-document and already live in your `ASPRuntime` — don't expect the schema to catch them:

- `initial_state` is a key of `states`.
- every transition `target` is a key of `states`.
- a step's `context_patch` keys are all declared in `context_schema`.
- a step's `tool_call.name` is in the **current** frame's `allowed_tools`.
- a step's `transition_to` is one of the **current** frame's `available_transitions` targets.

## Validate

With [`check-jsonschema`](https://github.com/python-jsonschema/check-jsonschema):

```
check-jsonschema --schemafile schemas/asp-manifest.schema.json manifest.json
```

Or in Python:

```python
import json
from jsonschema import Draft202012Validator

schema = json.load(open("schemas/asp-frame.schema.json"))
Draft202012Validator.check_schema(schema)              # the schema is well-formed
Draft202012Validator(schema).validate(json.load(open("frame.json")))  # the doc conforms
```

> **Heads-up (parse bug):** `manifest.json`, `asp.frame packet` and `asp.step packet` currently begin with a stray language-tag line (`json` / `jsonl`) above the `{`. That makes them invalid JSON — strip that first line before validating (or run them through a tool that tolerates it).

## Harmonisations (optional — your call, not applied here)

In rough priority:

1. **Unify the version key** to `asp` across all three documents (one field, one meaning).
2. **Pick one `allowed_tools` shape** — the object form `{name, params}` is richer (the agent sees per-state arg schemas). The schema already accepts both; narrowing to objects later is a one-line change.
3. **Add an optional hard `guard`** beside `condition` on a transition — a machine-checkable predicate (the DRA/TVT route), so a transition can be *soft* (model-judged) or *hard* (code-judged).
4. **Code the diagnostics** — replace ad-hoc `GUARD_VIOLATION` strings with structured codes (`ASP_GUARD_TOOL`, `ASP_GUARD_TRANSITION`, `ASP_CONTEXT_KEY`, `ASP_CONTEXT_TYPE`), matching your DRA/VisiLang diagnostic style.
5. **Type the context for real** — replace the string descriptor with a JSON subschema per key, and validate patch *values*.

## The traffic-light grid

The hypergraph schema names it explicitly. `carrier: [-1, 0, 1]` are the three signals (stop / caution / go); each `field` is a column of the grid with a meaning per signal; a node's signals are a row. The live `X` / `Y` tensors of a DRA step are the grid lit up — the `signalGrid` `$def` in `asp-hypergraph.schema.json` is that type (`node → field → signal`), defined for reuse. The same grid generalises into a cross-agent/process/tool status bus: rows for agents or tools, cells for go/caution/stop.

## Candidate future schemas

- **`asp-step-result`** — the host's reply to a step (`status`, `errors`, `tool_output`, `next_frame`), which your runtime already returns.
- **`asp-dra-step`** — the DRA engine's *live* step packet (`X_tensor`, `Y_tensor`, `witnesses`, `operator_id`): a populated traffic-light grid. (The grid type is already defined as `signalGrid` in `asp-hypergraph.schema.json`.)
