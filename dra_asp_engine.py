import json
import re
from pathlib import Path
from collections import defaultdict

def closure_sign(val: int) -> int:
    """DRA Closure Law: projects integer accumulation back onto ternary carrier {-1, 0, +1}."""
    if val > 0:
        return 1
    if val < 0:
        return -1
    return 0

class DRAHypergraphEngine:
    def __init__(self, hypergraph_path: str):
        self.spec = json.loads(Path(hypergraph_path).read_text(encoding="utf-8"))
        self.fields = list(self.spec["fields"].keys())
        self.lexicon = self.spec["equivalence_lexicon"]
        self.transitions = self.spec["tvt_transitions"]
        self.seq = 0
        self.current_asp_state = "listening"

    def representation_map(self, raw_text: str) -> tuple[dict, dict, list]:
        """
        rho: D -> R
        Maps raw surface text into:
          - X[node][field] in {-1, 0, +1} (ternary state tensor)
          - witnesses[slot] (lossless surface/canonical data retained for invertibility)
          - unknown_tokens (open witness gaps for optional fallback extraction)
        """
        X = defaultdict(lambda: {f: 0 for f in self.fields})
        witnesses = {}
        unknown_tokens = []

        # Normalize raw byte stream into lexical probes while retaining original case in witnesses
        raw_tokens = re.findall(r"[A-Za-z0-9_-]+", raw_text)
        for tok in raw_tokens:
            key = tok.lower()
            if key in self.lexicon:
                entry = self.lexicon[key]
                slot = entry["slot"]
                for field_name, tau_val in entry["bindings"].items():
                    # Apply closure on each field binding
                    X[slot][field_name] = closure_sign(X[slot][field_name] + tau_val)
                witnesses[slot] = {
                    "surface": tok,
                    "canonical": entry["canonical"]
                }
            else:
                unknown_tokens.append(tok)

        return dict(X), witnesses, unknown_tokens

    def contract_tvt(self, X: dict, T_entries: list) -> dict:
        """
        Evaluates Y_{j, alpha} = sum_{i, beta} T_{j, alpha, i, beta} * X_{i, beta}
        followed by DRA Closure onto {-1, 0, +1}.
        """
        raw_Y = defaultdict(lambda: {f: 0 for f in self.fields})
        for edge in T_entries:
            j = edge["target_node"]
            alpha = edge["alpha"]
            i = edge["source_node"]
            beta = edge["beta"]
            weight = edge["weight"]

            x_val = X.get(i, {}).get(beta, 0)
            raw_Y[j][alpha] += weight * x_val

        # Enforce Closure law across all target nodes and fields
        Y = {}
        for j, field_map in raw_Y.items():
            Y[j] = {alpha: closure_sign(val) for alpha, val in field_map.items()}
        return Y

    def step(self, raw_user_input: str) -> dict:
        self.seq += 1
        X, witnesses, unknown_tokens = self.representation_map(raw_user_input)

        matched_op = None
        Y_active = {}

        # Evaluate candidate TVT operators against current X_{i, beta}
        for op in self.transitions:
            Y = self.contract_tvt(X, op["T_entries"])
            guard = op["guard_condition"]
            t_node = guard["target_node"]
            alpha = guard["alpha"]

            if Y.get(t_node, {}).get(alpha, 0) == guard["required_sign"]:
                if "exact_intent" in guard and Y.get(t_node, {}).get("intent", 0) != guard["exact_intent"]:
                    continue
                matched_op = op
                Y_active = Y
                break

        # Build ASP Step Packet
        if not matched_op:
            return {
                "asp": "0.1",
                "type": "step",
                "seq": self.seq,
                "status": "open_witness_gap",
                "current_state": self.current_asp_state,
                "X_tensor": X,
                "witnesses": witnesses,
                "unknown_tokens": unknown_tokens,
                "transition_to": None,
                "tool_call": None
            }

        emit = matched_op["emit"]
        # Verify required witnesses are present (Identity / Invertibility check)
        missing_witnesses = [w for w in emit["requires_witness"] if w not in witnesses]
        if missing_witnesses:
            return {
                "asp": "0.1",
                "type": "step",
                "seq": self.seq,
                "status": "missing_witness",
                "missing": missing_witnesses,
                "X_tensor": X,
                "Y_tensor": Y_active,
                "transition_to": None,
                "tool_call": None
            }

        # Construct deterministic tool call using retained witnesses
        tool_args = {}
        if "entity_slot" in witnesses:
            tool_args["target"] = witnesses["entity_slot"]["canonical"]
            tool_args["label"] = witnesses["entity_slot"]["surface"]
        if "modifier_slot" in witnesses:
            tool_args["rate"] = witnesses["modifier_slot"]["canonical"]

        self.current_asp_state = emit["transition_to"]

        return {
            "asp": "0.1",
            "type": "step",
            "seq": self.seq,
            "status": "ok",
            "operator_id": matched_op["id"],
            "X_tensor": X,
            "Y_tensor": Y_active,
            "witnesses": witnesses,
            "tool_call": {
                "name": emit["tool_name"],
                "args": tool_args
            },
            "transition_to": self.current_asp_state
        }


if __name__ == "__main__":
    engine = DRAHypergraphEngine("dra_hypergraph.json")

    test_prompts = [
        "Explain how the leapfrog integrator works",
        "Animate Saturn fast",
        "Fly to Artemis",
        "Clear the board"
    ]

    for prompt in test_prompts:
        print(f"\nINPUT: {prompt!r}")
        asp_packet = engine.step(prompt)
        print(json.dumps(asp_packet, indent=2))
