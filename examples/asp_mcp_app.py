import sys
import json
from pathlib import Path

# This demo lives in examples/ but reuses the engine + spec from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from dra_asp_engine import DRAHypergraphEngine

BASE_DIR = Path(__file__).parent
REPO_ROOT = BASE_DIR.parent
STAGE_HTML = BASE_DIR / "stage.html"
UI_URI = "ui://asp/stage"

engine = DRAHypergraphEngine(str(REPO_ROOT / "dra_hypergraph.json"))

TOOLS = [
    {
        "name": "asp_step",
        "description": "Evaluate an input through the DRA + TVT-Core ternary hypergraph and render the resulting visual action on the docked ASP Stage.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "user_input": {
                    "type": "string",
                    "description": "Natural language command or concept to map onto the ternary state matrix."
                },
                "custom_nodes": {
                    "type": "array",
                    "description": "Optional list of diagram/workflow node labels to display on the stage.",
                    "items": {"type": "string"}
                }
            },
            "required": ["user_input"]
        },
        "_meta": {
            "ui": {
                "resourceUri": UI_URI
            }
        }
    }
]

RESOURCES = [
    {
        "uri": UI_URI,
        "name": "ASP Embodied Visual Stage",
        "description": "Interactive 2D/3D canvas driven by DRA + TVT-Core + ASP state packets.",
        "mimeType": "text/html;profile=mcp-app"
    }
]

def serve():
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        req_id = req.get("id")
        method = req.get("method")

        if method == "initialize":
            res = {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "asp-stage-app", "version": "0.1.0"}
            }
        elif method == "tools/list":
            res = {"tools": TOOLS}
        elif method == "resources/list":
            res = {"resources": RESOURCES}
        elif method == "resources/read":
            uri = req.get("params", {}).get("uri")
            if uri == UI_URI:
                res = {
                    "contents": [{
                        "uri": UI_URI,
                        "mimeType": "text/html;profile=mcp-app",
                        "text": STAGE_HTML.read_text(encoding="utf-8")
                    }]
                }
            else:
                res = {"contents": []}
        elif method == "tools/call":
            args = req.get("params", {}).get("arguments", {})
            packet = engine.step(args.get("user_input", ""))
            if args.get("custom_nodes"):
                packet["custom_nodes"] = args["custom_nodes"]
            res = {
                "content": [{"type": "text", "text": json.dumps(packet, indent=2)}],
                "structuredContent": packet
            }
        elif req_id is None:
            continue
        else:
            res = {}

        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": res}) + "\n")
        sys.stdout.flush()

if __name__ == "__main__":
    serve()
