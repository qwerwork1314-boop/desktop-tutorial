# Connecting OpenAI Codex

Only the documented Codex entry points are used: the Codex CLI, its MCP client
configuration, and your own `codex login`. This project never reads Codex credentials.

1. Install the Codex CLI and sign in: `codex login`.
2. Start the agent with the MCP server over HTTP:
   `gtao-agent dashboard --mcp --config agent.toml`
3. Register the server with Codex. Print the snippet with `gtao-agent codex-config`
   and paste it into `~/.codex/config.toml`:

   ```toml
   [mcp_servers.gtao]
   url = "http://127.0.0.1:8765/mcp"
   ```

   Alternatively, let Codex spawn a headless runtime over stdio
   (`command = "gtao-agent"`, `args = ["mcp", "--transport", "stdio"]`).
4. Parse goals with Codex structured output:
   `gtao-agent goal --codex "Run a full Cayo Perico stealth solo"`.
   Without `--codex`, a deterministic rule-based parser is used.

`orchestrator/codex.py` runs:

```
codex exec --json --skip-git-repo-check --sandbox read-only \
  --output-last-message <tmp> [--output-schema <schema.json>] \
  -c mcp_servers.gtao.url="http://127.0.0.1:8765/mcp" -
```

These flags were written from the Codex CLI documentation and have **not** been run
against a real install (UNVERIFIED). If your CLI version differs, add flags through
`[codex] extra_args` in the config.

## Phase 3 tools

Codex can run the whole Cluckin' Bell Farm Raid with the `run_heist` tool
(`{"heist_id": "cluckin_bell", "resume": true}`) and read progress from the
`gtao://heist/progress/cluckin_bell` resource. The runtime still starts paused, so
`run_heist` returns `blocked` until a human presses Resume. When the runner hands
off (unknown screen, minigame, unmatched objective), it pauses with reason
`heist_handoff`; only a human can resume. `handle_mission_failure` with
`action="replan"` reads a MISSION FAILED screen without pressing anything.
