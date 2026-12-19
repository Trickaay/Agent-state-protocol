# Running ASP with any provider

ASP's reference host (`asp_mcp.py`) is a standard **MCP server over stdio**. Any
MCP-capable agent can drive it — the state machine, the guards and the frames are
identical whichever provider connects. This page gives the registration snippet
for the common ones.

## The server command

Every provider launches the same thing:

```
python asp_mcp.py <manifest-or-hypergraph>.json
```

- Requirements: **Python 3.8+** and a checkout of this repo. No third-party
  dependencies.
- Use **absolute paths** in the snippets below (the examples use
  `/path/to/Agent-state-protocol/`). `asp_mcp.py` resolves its own imports from
  its folder, but it reads the manifest relative to the working directory — an
  absolute path avoids surprises. On Windows, either use forward slashes
  (`C:/Users/you/Agent-state-protocol/asp_mcp.py`) or escaped backslashes in JSON.
- Point it at `manifest.json` (LLM-driven) or `dra_hypergraph.json` (the
  deterministic DRA variant) — the server picks the right runtime automatically.

The server exposes three tools: `asp_get_frame`, `asp_step`, `asp_workbench`.

---

## Claude Code

CLI:

```
claude mcp add asp -- python /path/to/Agent-state-protocol/asp_mcp.py /path/to/Agent-state-protocol/manifest.json
```

or project-scoped `.mcp.json` at the repo root:

```json
{
  "mcpServers": {
    "asp": {
      "command": "python",
      "args": [
        "/path/to/Agent-state-protocol/asp_mcp.py",
        "/path/to/Agent-state-protocol/manifest.json"
      ]
    }
  }
}
```

Docs: <https://code.claude.com/docs/en/mcp>

---

## OpenAI Codex CLI

In `~/.codex/config.toml` (or a project `.codex/config.toml` in a trusted
project). The table key must be `mcp_servers` (underscore):

```toml
[mcp_servers.asp]
command = "python"
args = ["/path/to/Agent-state-protocol/asp_mcp.py", "/path/to/Agent-state-protocol/manifest.json"]
```

or `codex mcp add asp -- python /path/to/asp_mcp.py /path/to/manifest.json`.
List with `codex mcp list`. Codex shares this file with its IDE extension, so a
TOML syntax error breaks both — keep it valid.

Docs: <https://developers.openai.com/codex/mcp>

---

## Gemini CLI

In `~/.gemini/settings.json`, under `mcpServers`:

```json
{
  "mcpServers": {
    "asp": {
      "command": "python",
      "args": [
        "/path/to/Agent-state-protocol/asp_mcp.py",
        "/path/to/Agent-state-protocol/manifest.json"
      ],
      "cwd": "/path/to/Agent-state-protocol"
    }
  }
}
```

List with `gemini mcp list`; inside a session `/mcp` shows the registered tools.

Docs: <https://google-gemini.github.io/gemini-cli/docs/tools/mcp-server.html>

---

## OpenCode

In `opencode.json`. Note OpenCode takes a single `command` **array** (executable
+ args together) and marks local servers with `"type": "local"`:

```json
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "asp": {
      "type": "local",
      "command": [
        "python",
        "/path/to/Agent-state-protocol/asp_mcp.py",
        "/path/to/Agent-state-protocol/manifest.json"
      ],
      "enabled": true
    }
  }
}
```

Docs: <https://opencode.ai/docs/mcp-servers>

---

## Any other MCP client

The pattern is the same everywhere: register a **local/stdio** MCP server whose
command is `python` and whose arguments are `asp_mcp.py` followed by a manifest
path. If a client speaks MCP, it can drive ASP.

---

## Verify the connection

- After registering, start the client and confirm the `asp_*` tools appear
  (most clients list MCP tools with a `/mcp` command).
- Or run the repo's headless conformance check, which speaks JSON-RPC to the
  server exactly as a client would:

  ```
  python test_mcp_stdio.py
  ```

## Caveats

- MCP support and config formats differ in maturity across these tools and change
  fairly often — if a snippet doesn't take, check the provider's own docs linked
  above for the current syntax.
- ASP 0.1's reference server is a minimal MCP subset (stdio; `initialize` /
  `tools/list` / `tools/call`). It's enough to drive a machine; richer clients
  that expect more of the MCP spec may surface gaps as ASP hardens toward 1.0.
