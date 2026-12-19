# examples

Illustrative ASP machines and demos. None is required by the protocol, the
runtime, or the conformance harness — they show ASP driving a real UI. Several are
*ancestors* of the shipped code: each bundles things the clean
`asp_server` / `asp_mcp` / `asp_dra` keep separate.

## Manifests

- `visual_stage_manifest.json` — an LLM-driven "visual communicator"
  (`listening → building_visual → narrating`).
- `relativity_manifest.json` — an LLM-driven spacecraft pilot for the Relativity
  3D solar-system sim (`orbital_sandbox → free_flight → low_pass_surface`).

## Relativity embodied demo (a pair)

- `asp_runtime.py` — a self-contained ASP stdio server **for this demo** (not the
  protocol runtime): it also runs an HTTP bridge on `:8765` exposing `/commands`
  and `/telemetry`. Run:
  `python examples/asp_runtime.py examples/relativity_manifest.json`.
- `bridge.js` — a browser userscript that polls that bridge and relays ASP
  commands into clicks / keypresses in the sim, streaming a HUD excerpt back.

## DRA visual-stage app

- `asp_mcp_app.py` — an MCP-UI app: exposes `asp_step` and serves `stage.html` as
  an `mcp-app` resource, driven by the DRA engine. It reuses the repo-root
  `dra_asp_engine.py` + `dra_hypergraph.json` (it adds the repo root to `sys.path`).
- `stage.html` — the app's interactive 2D/3D canvas.
- `dra_asp_bridge.js` — a zero-backend browser build of the DRA engine; bootstraps
  from `../dra_hypergraph.json` and emits an `asp:step` DOM event per move.
