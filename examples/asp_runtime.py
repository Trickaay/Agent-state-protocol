import sys
import json
import time
import threading
from http.server import HTTPServer, BaseHTTPRequestHandler
from pathlib import Path

BASE_DIR = Path(sys.argv[1]).parent
COMMANDS_FILE = BASE_DIR / "commands.jsonl"
TELEMETRY_FILE = BASE_DIR / "telemetry.jsonl"
LATEST_TELEMETRY = {"status": "waiting_for_browser"}
CMD_COUNTER = 0

def push_sim_command(action: str, args: dict) -> dict:
    global CMD_COUNTER
    CMD_COUNTER += 1
    cmd = {"id": CMD_COUNTER, "ts": time.time(), "action": action, "args": args}
    with COMMANDS_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(cmd) + "\n")
    return {"queued_command": cmd, "latest_telemetry": LATEST_TELEMETRY}

def exec_domain_tool(name: str, args: dict) -> dict:
    if name == "read_telemetry":
        return LATEST_TELEMETRY
    return push_sim_command(name, args)

class BridgeHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass  # Keep stdio clean for MCP JSON-RPC

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        # Browser polls /commands?after=<id> for new JSONL commands
        if self.path.startswith("/commands"):
            after = int(self.path.split("after=")[-1]) if "after=" in self.path else 0
            cmds = []
            if COMMANDS_FILE.exists():
                for line in COMMANDS_FILE.read_text(encoding="utf-8").splitlines():
                    obj = json.loads(line)
                    if obj["id"] > after:
                        cmds.append(obj)
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(cmds).encode("utf-8"))

    def do_POST(self):
        # Browser posts live telemetry frames to /telemetry
        if self.path == "/telemetry":
            global LATEST_TELEMETRY
            length = int(self.headers.get("Content-Length", 0))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            body["ts"] = time.time()
            LATEST_TELEMETRY = body
            with TELEMETRY_FILE.open("a", encoding="utf-8") as f:
                f.write(json.dumps(body) + "\n")
            self.send_response(200)
            self._cors()
            self.end_headers()
            self.wfile.write(b'{"ok":true}')

def start_bridge_server():
    server = HTTPServer(("127.0.0.1", 8765), BridgeHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()

class ASPRuntime:
    def __init__(self, manifest_path: str):
        self.manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
        self.trace_file = Path(manifest_path).parent / "asp_trace.jsonl"
        COMMANDS_FILE.write_text("", encoding="utf-8")
        self.reset()

    def reset(self):
        self.seq = 0
        self.current_state = self.manifest["initial_state"]
        self.context = {k: None for k in self.manifest.get("context_schema", {})}
        self._log("init", self.get_frame())

    def _log(self, event_type: str, payload: dict):
        entry = {"ts": time.time(), "event": event_type, "payload": payload}
        with self.trace_file.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")

    def get_frame(self) -> dict:
        state_def = self.manifest["states"][self.current_state]
        return {
            "asp": "0.1",
            "type": "frame",
            "seq": self.seq,
            "agent_role": self.manifest["agent_role"],
            "current_state": self.current_state,
            "goal": state_def["goal"],
            "context": self.context,
            "live_telemetry": LATEST_TELEMETRY,
            "allowed_tools": state_def.get("allowed_tools", []),
            "available_transitions": state_def.get("transitions", []),
            "is_terminal": state_def.get("is_terminal", False),
        }

    def step(self, context_patch: dict = None, tool_call: dict = None, transition_to: str = None) -> dict:
        state_def = self.manifest["states"][self.current_state]
        errors = []
        tool_output = None

        if context_patch:
            for k, v in context_patch.items():
                if k in self.context:
                    self.context[k] = v
                else:
                    errors.append(f"Invalid context key '{k}'.")

        if tool_call:
            t_name = tool_call.get("name")
            if t_name not in state_def.get("allowed_tools", []):
                errors.append(f"GUARD_VIOLATION: '{t_name}' disallowed in '{self.current_state}'.")
            else:
                tool_output = exec_domain_tool(t_name, tool_call.get("args", {}))

        if transition_to and not errors:
            valid_targets = [t["target"] for t in state_def.get("transitions", [])]
            if transition_to not in valid_targets:
                errors.append(f"GUARD_VIOLATION: Cannot transition to '{transition_to}'. Valid: {valid_targets}")
            else:
                self.current_state = transition_to
                # Notify browser of state mode changes (e.g. entering Free flight or Descend)
                push_sim_command("mode_transition", {"state": transition_to})

        self.seq += 1
        result = {
            "status": "error" if errors else "ok",
            "errors": errors,
            "tool_output": tool_output,
            "next_frame": self.get_frame()
        }
        self._log("step", {"input": {"context_patch": context_patch, "tool_call": tool_call, "transition_to": transition_to}, "result": result})
        return result

def serve_stdio(runtime: ASPRuntime):
    tools_schema = [
        {
            "name": "asp_get_frame",
            "description": "Get the current ASP state frame and live spacecraft telemetry.",
            "inputSchema": {"type": "object", "properties": {}}
        },
        {
            "name": "asp_step",
            "description": "Advance the ASP state machine: update context, execute an allowed spacecraft/lab tool, or transition states.",
            "inputSchema": {
                "type": "object",
                "properties": {
                    "context_patch": {"type": "object"},
                    "tool_call": {
                        "type": "object",
                        "properties": {"name": {"type": "string"}, "args": {"type": "object"}},
                        "required": ["name", "args"]
                    },
                    "transition_to": {"type": "string"}
                }
            }
        }
    ]

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        req_id = req.get("id")
        method = req.get("method")

        if method == "initialize":
            res = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "asp-relativity", "version": "0.1.0"}}
        elif method == "tools/list":
            res = {"tools": tools_schema}
        elif method == "tools/call":
            t_name = req["params"]["name"]
            args = req["params"].get("arguments", {})
            payload = runtime.get_frame() if t_name == "asp_get_frame" else runtime.step(**args)
            res = {"content": [{"type": "text", "text": json.dumps(payload, indent=2)}]}
        elif req_id is None:
            continue
        else:
            res = {}

        sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": req_id, "result": res}) + "\n")
        sys.stdout.flush()

if __name__ == "__main__":
    start_bridge_server()
    runtime = ASPRuntime(sys.argv[1])
    serve_stdio(runtime)
