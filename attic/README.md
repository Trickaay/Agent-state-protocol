# attic — retired files

Not part of ASP. Kept for history only; safe to delete. Nothing in the protocol,
the runtime, the tests, or the docs references anything in here.

- `jsstate_machine_prototype.json` — an early [XState](https://stately.ai/docs)-style
  sketch (`on` / event transitions), predating the ASP manifest format. Superseded
  by [`../manifest.json`](../manifest.json) and [`../SPEC.md`](../SPEC.md).
- `mcp.json`, `plugin.json` — an early Claude-Code plugin packaging. Both are
  malformed (a stray `json` fence line; `plugin.json` also has pasted boilerplate)
  and point at the old single-agent `asp_runtime.py`. The current, correct MCP
  registration for every provider is in [`../PROVIDERS.md`](../PROVIDERS.md).
