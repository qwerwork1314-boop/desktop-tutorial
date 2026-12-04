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

## Phase 3: heist workflow

```
              ┌──────────── HeistRunner loop (one skill slot) ────────────┐
 frame ─► MissionPerception.read ─► _reconcile(progress) ─► select_stage ─► stage_<name>
              │  screen kind, objective,       ▲  resume safety          │   acts via controllers /
              │  shard, menus, payout,         │                         │   press_until (non-idempotent)
              │  radar blips, reticle          └── save_progress ◄───────┘
              └─ UNKNOWN / unmatched objective / minigame ─► HandoffRequired ─► governor pause "heist_handoff"
```

* **Data, not code, describes the heist.** `data/heists/cluckin_bell.json` lists the
  six missions in order. `data/objective_rules.json` maps objective text to an
  action. Neither scripts mission content: the runner acts on whatever objective
  line the screen shows, and hands off anything it does not recognise.
* **Stages** are chosen from the observed screen plus the persisted progress. Each
  stage has an observable entry condition, an observable success condition, a
  timeout and a recovery path (table in `missions/runner.py`). A key press or an
  elapsed timer never counts as progress.
* **Resume safety.** `HeistProgress` (SQLite key `heist:<id>:progress`) stores
  completed missions, whether the current mission was launched, whether MISSION
  PASSED was seen and whether its payout was recorded. It is saved before and after
  every non-repeatable action. A resumed run therefore never relaunches a completed
  mission, never re-accepts a lobby it already left, and never records income twice.
  After a handoff, "the mission is still running" is re-derived from the screen; if
  the human finished it, the next mission's lobby, title card or results screen
  credits it as `completed_inferred` (no payout is invented).
* **Failure recovery.** MISSION FAILED → quick restart (×2) → restart (×1) → quit
  and hand off. Every attempt is written to the attempt history with its failure
  reason.
* **Simulator.** `sim/mission_sim.py` (`MissionWorld`) composes the on-foot, car and
  helicopter bodies, draws every mission screen, reacts to dry-run inputs, and can
  inject faults: slow loading, unknown screens, dropped frames, lost key presses and
  forced failures.
