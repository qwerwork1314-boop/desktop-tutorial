# gtao-agent — External GTA V Agent Framework (Phase 1)

An **external-only** agent framework for GTA V. It sees the game only through screen
capture (DXGI desktop duplication or a capture card) and acts only through a pluggable
input backend. It never reads or writes game memory, injects DLLs, hooks the process or
modifies game files.

This repository contains **Phase 1** of the v3.0 specification: core architecture,
safety layer, actuation abstraction, capture, HUD perception, UI macro primitives, the
Codex + MCP integration, a minimal desktop dashboard, and an offline CI test suite.

> **Read [docs/LIMITATIONS.md](docs/LIMITATIONS.md) before using this on a real game.**
> Every component is tagged `SYNTHETIC_VERIFIED`, `UNVERIFIED` or `STUB`. Nothing here
> has been validated against real GTA V captures yet.

## Using it in GTA Online

Rockstar's terms of service prohibit automating GTA Online gameplay, and accounts can
be banned for it whatever technique is used. This framework does **not** try to hide
itself from anti-cheat:

* there is no "isolated" HID bridge;
* there is no randomised timing jitter or "humanisation";
* analog shaping (`actuation/shaping.py`) is deterministic and exists only so the
  controllers are stable.

The development target is Story Mode and the built-in simulator. If you point it at
GTA Online, the risk to your account is yours.

## Quick start

```bash
pip install -e ".[dev]"          # Python 3.12+; add ".[windows]" on Windows for DXGI capture
# optional, for real OCR: install the Tesseract binary (apt install tesseract-ocr / UB-Mannheim build on Windows)

gtao-agent selftest              # runs the macros against the built-in simulator (no game needed)
gtao-agent dashboard             # desktop dashboard on the simulator (config/agent.example.toml for options)
gtao-agent dashboard --mcp       # ...and serve the MCP server on http://127.0.0.1:8765/mcp
gtao-agent mcp --transport stdio # headless runtime + MCP over stdio (for Codex to spawn)
gtao-agent calibrate --image my_screenshot.png --out cal.png --dump-layout layout.json
gtao-agent goal "Maximize GTA$/hour for 3 hours rotating Cayo Perico and Cluckin' Bell"
gtao-agent codex-config          # prints the ~/.codex/config.toml snippet
pytest -q                        # offline test suite (synthetic fixtures + simulator)
```

The runtime **starts paused**. Nothing is pressed until a human clicks **Resume**.
**E-Stop** (dashboard button, `Ctrl+Shift+Backspace` on Windows, or the MCP
`emergency_stop` tool) is latched: only a human can reset it.

## Layout

```
src/gtao_agent/
  core/          Blackboard (thread-safe world state), injectable clocks
  safety/        SafetyGovernor (E-Stop latch, pause reasons, focus loss, manual takeover),
                 focus watchdog, global hotkey, human-input monitor
  actuation/     ActuatorBackend ABC, GuardedActuator (safety gate + dead-man), dry-run,
                 Windows SendInput scan-code backend, deterministic analog shaping
  capture/       FrameSource ABC, fixture replay, DXGI (dxcam) and capture-card sources
  perception/    HudLayout profiles, bar/wanted/spinner/GPS/screen detectors, list-menu parser,
                 OCR backends, PerceptionEngine, Session & network watchdog
  macros/        closed-loop menu navigation, Interaction-Menu actions, snack/armor policy,
                 Invite-Only session flow
  memory/        SQLite: properties, cooldown ledger, attempt history, income ledger
  orchestrator/  Codex CLI client, GoalContract (+ strict JSON schema), Strategist loop
  mcp_server/    SkillFacade (pure Python) + MCP server binding (official `mcp` SDK)
  dashboard/     view-model (tested) + Tkinter UI (en-US / zh-TW)
  sim/           SYNTHETIC renderer, SimulatedGame, simulator OCR oracle
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/CODEX_SETUP.md](docs/CODEX_SETUP.md).

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Core, safety, actuation, capture, HUD perception, UI macros, Codex/MCP, dashboard, CI | **this repo** (see limitations) |
| 2 | Driving, helicopter flight, minigame solvers (Cayo fingerprint) | not started; MCP tools return `stub` |
| 3 | First end-to-end heist slice + failure recovery | not started |
| 4 | Rotation scheduler, co-op lobby layer, installer | not started |
