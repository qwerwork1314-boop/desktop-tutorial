# Architecture (Phase 1)

```
           ┌──────────────── System 2 (≤0.1 Hz) ────────────────┐
 operator ─┤ Strategist ── codex exec --json ──► Codex ──MCP──┐ │
 commands  │ GoalContract (strict JSON schema / rule fallback) │ │
           └───────────────────────────────────────────────────┼─┘
                                                               ▼
                    MCP server (gtao://… resources, macro tools only)
                                        │  SkillFacade (single skill slot)
           ┌──────────────── System 1 (30–60 Hz) ───────────────┐
 screen ──►│ FrameSource ─► PerceptionEngine ─► Blackboard ◄── Dashboard
 (DXGI /   │      │              │  Session watchdog  ▲          │
  capture) │      │              └─► SurvivalPolicy ──┤          │
           │      └──────────► Macros (menu nav, session, survival)
           │                          │
           │                 GuardedActuator ◄── SafetyGovernor ◄── E-Stop hotkey,
           │                          │           focus watchdog, human-input monitor
           └──────────────────────────▼──────────────────────────┘
                            ActuatorBackend (dry-run / SendInput)
```

## Key invariants

* **Every key press passes through `GuardedActuator`.** It asks the `SafetyGovernor`
  for a permit before each primitive and checks again during holds. Releasing a key
  is always allowed. An E-Stop, a pause or a manual takeover calls `release_all()`.
* **The E-Stop is latched.** Codex can trip it but cannot reset it, and cannot resume
  a pause either. The runtime starts paused.
* **Macros are closed-loop.** After each action they wait for a *fresh* frame and
  check the expected visual state, such as the highlighted menu row or a page
  title change. They return a structured `MacroResult` instead of raising.
* **Only one skill runs at a time.** Concurrent requests get `outcome: "busy"`.
* **Codex never sees per-frame control.** The MCP server exposes only resources and
  macro-level tools. The Codex sandbox defaults to `read-only`, and there is a local
  rate floor (`min_interval_s`).
* **Honest status.** Every tool result includes a `verification` field, and stubs
  say they are stubs.

## Threads

| Thread | Rate | Work |
|---|---|---|
| `system1-tick` | `tick_hz` (30) | grab → perceive → blackboard → watchdog → dead-man → survival decision |
| skill worker | on demand | one macro at a time (MCP tool calls run via `anyio.to_thread`) |
| `focus-watchdog` | 10 Hz | foreground-window check → governor |
| `estop-hotkey` | event | `RegisterHotKey` message loop |
| MCP server | async | stdio or streamable HTTP |
| Tk main loop | 4 Hz refresh | view-model → widgets, downscaled preview |

## Testing strategy

* `sim/synthetic.py` draws a GTA-*like* HUD at the layout's positions. The tests
  sweep health and armor fills, 0–5 stars, GPS angles, menu scroll positions and
  dark backgrounds.
* `sim/game.py` is a small state machine for the Interaction Menu, the pause-menu
  session flow, the confirmation alert and the loading screen. It reacts to
  dry-run key presses, so macros run end to end in milliseconds using `FakeClock`.
* `OracleOcr` lets macro-logic tests skip Tesseract. Separate tests run the same
  flows through real Tesseract when it is installed.
* Real-capture fixture sets (`origin: "recorded"`) plug into `ReplayFrameSource`
  without code changes.

## Phase 2 controllers

```
frame ─► minimap crop ─┬─ gps_heading (route ring)  ─► PD steer ───┐
                       ├─ objective blip (bearing, distance, pinned)  ├─► ControlOutput ─► GuardedActuator
                       ├─ altimeter marker (aircraft)  ─► PI altitude ┤     (analog axes, or
                       └─ map motion (lagged frame diff) ─► stuck det ┘      sigma-delta key pulses)
```

* The controllers run as ordinary macros (`run_macro`) inside the single skill slot.
  The safety gate, E-Stop and cancel therefore apply on every control tick, and
  every channel is released to neutral on exit.
* `ControlOutput` keeps controllers backend-agnostic. A virtual gamepad gets real
  analog values. A keyboard gets a deterministic pulse train whose average equals
  the command.
* The simulators (`sim/vehicle_sim.py`, `sim/fingerprint_sim.py`) integrate physics
  up to the current time *before* every input change, through
  `DryRunActuator.pre_change`. A sequence of inputs between two frames is therefore
  simulated faithfully.
