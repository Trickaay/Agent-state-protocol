"""
Test for the DRA hypergraph runtime variant (asp_dra.py) over dra_hypergraph.json.

The DRA variant is DETERMINISTIC: the agent supplies input text, and the ternary
algebra (representation map -> TVT contraction -> closure -> guard) decides the
move. Proves:

  - the frame advertises DRA mode, the ternary fields, and the operators
  - a known input fires the right operator and emits the right tool + witness-
    reconstructed args, deterministically (same input -> same operator)
  - witness/invertibility gaps surface (missing_witness / open_witness_gap)
  - make_runtime() routes a hypergraph -> DRA runtime, a states-manifest ->
    SharedASPRuntime (one wire protocol, two runtime kinds)
  - asp_server serves the DRA runtime over HTTP, unchanged

Run:  python test_dra_variant.py        (exit 0 = all pass, 1 = a failure)
"""

from __future__ import annotations

import json
import os
import threading
import urllib.request

import asp_server
from asp_dra import DRAHypergraphRuntime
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


def run() -> int:
    spec = load_manifest(os.path.join(HERE, "dra_hypergraph.json"))
    rt = DRAHypergraphRuntime(spec)

    # --- 1. the frame advertises the DRA machine ------------------------- #
    f = rt.get_frame()
    check("frame is in DRA mode", f.get("mode") == "dra", f.get("mode"))
    check("frame starts at 'listening'", f["current_state"] == "listening",
          f["current_state"])
    check("frame exposes the ternary fields",
          set(f["context"]["fields"]) == {"syntactic", "temporal", "intent"},
          str(list(f["context"]["fields"])))
    check("frame advertises the emittable tools",
          set(f["allowed_tools"]) == {"play_2d_animation", "render_workflow", "clear_canvas"},
          str(set(f["allowed_tools"])))

    # --- 2. deterministic firing: known inputs -> known operators -------- #
    r = rt.step({"input": "Explain the leapfrog integrator"})
    check("'explain ...' fires op_render_diagram",
          r["status"] == "ok" and r["dra"]["operator_id"] == "op_render_diagram",
          r["dra"]["operator_id"])
    check("render emits render_workflow with the entity witness",
          r["dra"]["tool_call"]["name"] == "render_workflow"
          and r["dra"]["tool_call"]["args"].get("target") == "Leapfrog Integrator",
          str(r["dra"]["tool_call"]))
    check("render transitions to building_visual",
          r["next_frame"]["current_state"] == "building_visual",
          r["next_frame"]["current_state"])

    r = rt.step({"input": "Clear the board"})
    check("'clear ...' fires op_clear_stage -> clear_canvas -> listening",
          r["status"] == "ok" and r["dra"]["operator_id"] == "op_clear_stage"
          and r["dra"]["tool_call"]["name"] == "clear_canvas"
          and rt.engine.current_asp_state == "listening",
          r["dra"]["operator_id"])

    r1 = rt.step({"input": "Animate Saturn fast"})
    check("'animate Saturn fast' fires op_animate_entity -> play_2d_animation",
          r1["status"] == "ok" and r1["dra"]["operator_id"] == "op_animate_entity"
          and r1["dra"]["tool_call"]["name"] == "play_2d_animation",
          r1["dra"]["operator_id"])
    check("args reconstructed from witnesses (target + rate)",
          r1["dra"]["tool_call"]["args"].get("target") == "Saturn"
          and r1["dra"]["tool_call"]["args"].get("rate") == "HIGH_RATE",
          str(r1["dra"]["tool_call"]["args"]))
    check("the Y tensor (lit grid) is present on an ok step",
          bool(r1["dra"]["Y_tensor"]), str(r1["dra"]["Y_tensor"]))

    # determinism: same input -> same operator
    r2 = rt.step({"input": "Animate Saturn fast"})
    check("determinism: same input -> same operator",
          r2["dra"]["operator_id"] == r1["dra"]["operator_id"],
          f'{r1["dra"]["operator_id"]} == {r2["dra"]["operator_id"]}')

    # --- 3. witness / invertibility gaps --------------------------------- #
    r = rt.step({"input": "animate fast"})   # verb fires, but no entity witness
    check("missing entity witness -> missing_witness",
          r["status"] == "missing_witness"
          and "entity_slot" in (r["dra"]["missing"] or []),
          str(r["dra"]["missing"]))

    r = rt.step({"input": "qwerty zzz nothinghere"})  # no known tokens
    check("no operator fires -> open_witness_gap",
          r["status"] == "open_witness_gap" and r["dra"]["tool_call"] is None,
          str(r["dra"]["unknown_tokens"]))

    # --- 4. the grid (traffic-light) ------------------------------------- #
    g = rt.grid()
    check("grid carries carrier + fields + last lit tensor",
          g["carrier"] == [-1, 0, 1] and "syntactic" in g["fields"],
          str(g["carrier"]))

    # --- 5. make_runtime() routes by document shape ---------------------- #
    check("make_runtime(hypergraph) -> DRA runtime",
          isinstance(asp_server.make_runtime(spec), DRAHypergraphRuntime), "")
    manifest = load_manifest(os.path.join(HERE, "manifest.json"))
    check("make_runtime(states-manifest) -> SharedASPRuntime",
          isinstance(asp_server.make_runtime(manifest), SharedASPRuntime), "")

    # --- 6. asp_server serves the DRA runtime over HTTP ------------------ #
    httpd = asp_server.build_server(spec, host="127.0.0.1", port=0)
    port = httpd.server_address[1]
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/step?agent=caller",
            data=json.dumps({"input": "Clear the board"}).encode("utf-8"),
            method="POST", headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req) as resp:
            result = json.loads(resp.read().decode("utf-8"))
        check("HTTP /step drives the DRA machine",
              result["status"] == "ok"
              and result["dra"]["operator_id"] == "op_clear_stage",
              result["dra"]["operator_id"])
    finally:
        httpd.shutdown()

    passed = sum(RESULTS)
    total = len(RESULTS)
    print(f"\n{passed}/{total} checks passed")
    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(run())
