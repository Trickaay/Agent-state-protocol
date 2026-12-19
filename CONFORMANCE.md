# ASP conformance

A server is "ASP" if it passes the conformance harness. The harness
([`conformance/run_conformance.py`](conformance/run_conformance.py)) is a
**black-box client**: it launches your server, talks to it only over the wire,
and checks each SPEC v0.1 MUST-clause. It imports nothing from the reference
implementation, so a conforming server in any language passes the same way ours
does. That is the whole cross-provider guarantee — "passes the harness" means
"any ASP client can trust it," whoever wrote it.

## Levels

A server may claim any subset of these. Each has a fixed **canonical fixture**
(in [`conformance/`](conformance/)) that your server must load, so the checks
have a precise, shared meaning.

| Level | Transport | Fixture | Checks |
|---|---|---|---|
| `core` | MCP stdio | `asp_conformance_manifest.json` | the two verbs, the initial frame, state persistence, `seq` monotonicity, the four guards |
| `roles` | MCP stdio | `asp_conformance_roles.json` | role-scoped frames, `ASP_ROLE_TOOL`, `ASP_ROLE_TRANSITION`, open (ungated) tools |
| `dra` | MCP stdio | `asp_conformance_hypergraph.json` | DRA mode + ternary fields, deterministic operator firing, witness-reconstructed args, `missing_witness` / `open_witness_gap` |
| `http` | ASP-HTTP | `asp_conformance_manifest.json` | the same frame/step contract over `GET /frame` + `POST /step` |

`core` is the floor. A minimal stdio server that implements only the two verbs
and the guards is conformant at `core` without roles, DRA, or HTTP.

## Running it

```sh
# Reference pass: our own servers + the canonical fixtures, every level.
python conformance/run_conformance.py

# One level.
python conformance/run_conformance.py --level roles

# A machine-readable report and a CI exit code (0 = conformant at every level run).
python conformance/run_conformance.py --report report.json
```

## Testing your own server

The launch command after `--` is a **template**: `{fixture}` is replaced with the
absolute path of each level's fixture (and `{port}` for the HTTP level). Your
server must load the fixture it is handed.

```sh
# An MCP stdio server written in another language.
python conformance/run_conformance.py --level core -- node my_asp_server.js {fixture}

# Claim the roles and DRA levels too.
python conformance/run_conformance.py --level roles -- node my_asp_server.js {fixture}
python conformance/run_conformance.py --level dra   -- node my_asp_server.js {fixture}
```

The `http` level is skipped for a custom stdio command unless your template
carries a `{port}` placeholder (i.e. your server also speaks the ASP-HTTP
binding).

## What the report means

The JSON report records, per level, `passed` / `total` and a `conformant`
boolean, plus every individual check with its SPEC clause id. `conformant: true`
overall means the server passed every clause at every level that was run — it is
**not** a safety or security certification (role gating, in particular, is
policy, not authentication; see [SPEC.md](SPEC.md) §6).

## Limitations

- Stdio reads are blocking: a server that never answers will hang the harness
  rather than time out. (Timeout hardening is planned.)
- The `http` level exercises the reference HTTP binding, which is outside the MCP
  transport the rest of the levels use.
