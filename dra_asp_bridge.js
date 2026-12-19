/**
 * DRA + TVT-Core + ASP Browser Runtime (Zero Backend)
 * Evaluates X_{i, beta} -> Y_{j, alpha} = sum T_{j,alpha,i,beta} X_{i,beta}
 * Enforces Closure onto {-1, 0, +1}, retains witnesses, and dispatches ASP steps.
 */
class DRAHypergraphEngine {
  constructor(spec) {
    this.spec = spec;
    this.fields = Object.keys(spec.fields);
    this.lexicon = spec.equivalence_lexicon;
    this.transitions = spec.tvt_transitions;
    this.seq = 0;
    this.currentAspState = "listening";
  }

  // DRA Closure Law: projects accumulated integer values back onto {-1, 0, +1}
  closureSign(val) {
    if (val > 0) return 1;
    if (val < 0) return -1;
    return 0;
  }

  // Representation Map (rho: D -> R) with Witness Retention
  representationMap(rawText) {
    const X = {};
    const witnesses = {};
    const unknownTokens = [];

    const rawTokens = rawText.match(/[A-Za-z0-9_-]+/g) || [];
    for (const tok of rawTokens) {
      const key = tok.toLowerCase();
      if (Object.prototype.hasOwnProperty.call(this.lexicon, key)) {
        const entry = this.lexicon[key];
        const slot = entry.slot;
        if (!X[slot]) {
          X[slot] = Object.fromEntries(this.fields.map((f) => [f, 0]));
        }
        for (const [fieldName, tauVal] of Object.entries(entry.bindings)) {
          X[slot][fieldName] = this.closureSign(X[slot][fieldName] + tauVal);
        }
        witnesses[slot] = { surface: tok, canonical: entry.canonical };
      } else {
        unknownTokens.push(tok);
      }
    }
    return { X, witnesses, unknownTokens };
  }

  // TVT-Core Tensor Contraction: Y_{j,alpha} = sum_{i,beta} T_{j,alpha,i,beta} * X_{i,beta}
  contractTVT(X, tEntries) {
    const rawY = {};
    for (const edge of tEntries) {
      const { target_node: j, alpha, source_node: i, beta, weight } = edge;
      if (!rawY[j]) {
        rawY[j] = Object.fromEntries(this.fields.map((f) => [f, 0]));
      }
      const xVal = X[i]?.[beta] ?? 0;
      rawY[j][alpha] += weight * xVal;
    }

    const Y = {};
    for (const [j, fieldMap] of Object.entries(rawY)) {
      Y[j] = {};
      for (const [alpha, val] of Object.entries(fieldMap)) {
        Y[j][alpha] = this.closureSign(val);
      }
    }
    return Y;
  }

  // Advance ASP state machine by one step and dispatch to canvas
  step(rawUserInput) {
    this.seq += 1;
    const { X, witnesses, unknownTokens } = this.representationMap(rawUserInput);

    let matchedOp = null;
    let activeY = {};

    for (const op of this.transitions) {
      const Y = this.contractTVT(X, op.T_entries);
      const { target_node: tNode, alpha, required_sign, exact_intent } = op.guard_condition;

      if ((Y[tNode]?.[alpha] ?? 0) === required_sign) {
        if (exact_intent !== undefined && (Y[tNode]?.intent ?? 0) !== exact_intent) {
          continue;
        }
        matchedOp = op;
        activeY = Y;
        break;
      }
    }

    if (!matchedOp) {
      return {
        asp: "0.1",
        type: "step",
        seq: this.seq,
        status: "open_witness_gap",
        current_state: this.currentAspState,
        X_tensor: X,
        witnesses,
        unknown_tokens: unknownTokens,
        transition_to: null,
        tool_call: null
      };
    }

    const emit = matchedOp.emit;
    const missingWitnesses = emit.requires_witness.filter((w) => !(w in witnesses));
    if (missingWitnesses.length > 0) {
      return {
        asp: "0.1",
        type: "step",
        seq: this.seq,
        status: "missing_witness",
        missing: missingWitnesses,
        X_tensor: X,
        Y_tensor: activeY,
        transition_to: null,
        tool_call: null
      };
    }

    const toolArgs = {};
    if (witnesses.entity_slot) {
      tool_args_assign(toolArgs, "target", witnesses.entity_slot.canonical);
      tool_args_assign(toolArgs, "label", witnesses.entity_slot.surface);
    }
    if (witnesses.modifier_slot) {
      tool_args_assign(toolArgs, "rate", witnesses.modifier_slot.canonical);
    }

    this.currentAspState = emit.transition_to;
    const packet = {
      asp: "0.1",
      type: "step",
      seq: this.seq,
      status: "ok",
      operator_id: matchedOp.id,
      X_tensor: X,
      Y_tensor: activeY,
      witnesses,
      tool_call: { name: emit.tool_name, args: toolArgs },
      transition_to: this.currentAspState
    };

    // Emit DOM event for your 2D/3D canvas renderer to execute immediately
    window.dispatchEvent(new CustomEvent("asp:step", { detail: packet }));
    return packet;
  }
}

function tool_args_assign(obj, k, v) {
  obj[k] = v;
}

// Bootstrap directly from dra_hypergraph.json in the same folder
(async () => {
  const res = await fetch("./dra_hypergraph.json");
  const spec = await res.json();
  window.DRA_ASP = new DRAHypergraphEngine(spec);
  console.log("[DRA-ASP] Browser runtime ready. Try: window.DRA_ASP.step('Animate Saturn fast')");
})();
Use code with caution.
To hook your 2D/3D canvas up to it, listen for the asp:step event anywhere in your simulation code:
javascript
window.addEventListener("asp:step", (e) => {
  const { tool_call, transition_to } = e.detail;
  console.log("Canvas executing:", tool_call.name, tool_call.args, "-> state:", transition_to);
});
