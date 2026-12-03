# gtao-agent — External GTA V Agent Framework (Phases 1–3)

An **external-only** agent framework for GTA V. It sees the game only through screen
capture (DXGI desktop duplication or a capture card) and acts only through a pluggable
input backend. It never reads or writes game memory, injects DLLs, hooks the process or
modifies game files.

This repository contains **Phase 1** of the v3.0 specification (core architecture, safety
layer, actuation abstraction, capture, HUD perception, UI macro primitives, Codex + MCP
integration, a minimal desktop dashboard and an offline CI test suite). It also contains
**Phase 2**:

* a GPS-route driving controller with stuck recovery;
* a helicopter controller that takes off, cruises, approaches and lands on a blip;
* the Cayo Perico fingerprint-cloner solver;
* analog output through a virtual gamepad, or proportional key pulsing on keyboard.

Every Phase 2 piece is tested in closed loop against small simulators.

**Phase 3** connects these into one runnable workflow for **The Cluckin' Bell Farm
Raid**: wait for the contact's call, travel to the mission start, accept the job
lobby, follow every setup mission's on-screen objectives, then the finale, and
accept the results screen. The runner reacts to what the screen shows, saves its
progress after every step, never relaunches a completed mission on resume, and
hands control to a human when it does not recognise a screen or an objective. It is
tested end to end against a mission simulator only: **a simulated raid is not an
in-game raid.**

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
gtao-agent selftest --phase2     # drive / helicopter / fingerprint solver against their simulators
gtao-agent selftest --phase3     # the whole Cluckin' Bell workflow in the mission simulator
gtao-agent heist cluckin_bell --sim            # same, with options (--limit N, --keyboard, --fresh, --db)
gtao-agent heist cluckin_bell --live --config agent.toml   # real game (read the ToS warning first)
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

## Performance

Measured with `gtao-agent bench` and the simulators (1080p frames, CPU only):

| | before | now |
|---|---|---|
| HUD perception per frame | 3.9 ms | 3.0 ms |
| Interaction Menu read (Tesseract, 10 rows + title) | 1384 ms | ~200 ms first read, ~6 ms cached |
| Eat-snack macro (game time) | 1.44 s | 0.42 s |
| Invite-Only navigation, excluding load (game time) | 1.57 s | 0.37 s |
| Fingerprint cloner (game time, mean of 6) | 7.9 s | 2.2 s |
| Demo drive (sim) | 27.9 s | 22.3 s |
| Helicopter flight + landing (sim) | 60.0 s | 47.7 s |

Where the speed comes from:

* **Batched OCR.** All menu rows and the title go to Tesseract in one call, and
  results are cached by the binarised pixels.
* **Screen-reactive presses (`MacroContext.tap_and_watch`).** After each press the
  macro continues as soon as the watched screen region redraws, instead of waiting
  a fixed 180 ms.
* **Look-ahead throttle.** Driving runs at full throttle on straights and slows for
  bends it sees further along the GPS route.
* **Faster flight.** The helicopter climbs while it flies, and descends fast with a
  PID position hold that cancels wind drift.

Run `gtao-agent bench --config agent.toml` on your PC to measure your real capture
path. Game-time numbers on the real game also depend on how fast GTA redraws.

## Layout

```
src/gtao_agent/
  core/          Blackboard (thread-safe world state), injectable clocks
  safety/        SafetyGovernor (E-Stop latch, pause reasons, focus loss, manual takeover),
                 focus watchdog, global hotkey, human-input monitor
  actuation/     ActuatorBackend ABC, GuardedActuator (safety gate + dead-man), dry-run,
                 Windows SendInput scan-code backend, virtual gamepad (vgamepad/ViGEm),
                 ControlOutput (analog axes or sigma-delta key pulses), analog shaping
  capture/       FrameSource ABC, fixture replay, DXGI (dxcam) and capture-card sources
  perception/    HudLayout profiles, bar/wanted/spinner/GPS/screen detectors, list-menu parser,
                 OCR backends, PerceptionEngine, Session & network watchdog,
                 minimap: objective blip, aircraft altimeter, map motion
  macros/        closed-loop menu navigation, Interaction-Menu actions, snack/armor policy,
                 Invite-Only session flow
  memory/        SQLite: properties, cooldown ledger, attempt history, income ledger
  controllers/   PID helpers, GPS driving controller, helicopter flight controller,
                 on-foot movement, police evasion, lock-on combat (NPCs, Invite-Only only)
  minigames/     Cayo Perico fingerprint cloner solver
  missions/      heist definitions, objective-text rules, persisted progress,
                 HeistRunner (observe → stage → act, resume-safe)
  orchestrator/  Codex CLI client, GoalContract (+ strict JSON schema), Strategist loop
  mcp_server/    SkillFacade (pure Python) + MCP server binding (official `mcp` SDK)
  dashboard/     view-model (tested) + Tkinter UI (en-US / zh-TW)
  sim/           SYNTHETIC renderer, SimulatedGame, simulator OCR oracle,
                 driving / helicopter / fingerprint-minigame simulators,
                 MissionWorld (phone call, lobby, objectives, PASSED/FAILED, results)
```

See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and [docs/CODEX_SETUP.md](docs/CODEX_SETUP.md).
繁體中文文件：[docs/zh-TW/](docs/zh-TW/)（使用指南、報告、效能基準、已知限制）。

## Roadmap

| Phase | Scope | Status |
|---|---|---|
| 1 | Core, safety, actuation, capture, HUD perception, UI macros, Codex/MCP, dashboard, CI | **this repo** (see limitations) |
| 2 | Driving, helicopter flight, minigame solvers (Cayo fingerprint) | **done; checked against simulators only** (see limitations). Casino fingerprint, keypad and plasma cutter are still stubs |
| 3 | The Cluckin' Bell Farm Raid end to end (6 missions) + failure recovery | **done; checked against the mission simulator only.** Live-game runs: 未驗證 / unverified |
| 4 | Rotation scheduler, co-op lobby layer, installer | not started |
