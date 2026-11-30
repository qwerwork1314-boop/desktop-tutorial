# Verification status & known limitations (Phase 1)

Status legend:

* **SYNTHETIC_VERIFIED**: automated tests pass on frames drawn by `gtao_agent.sim`.
  This proves the algorithms and the plumbing. It says nothing about accuracy on
  real GTA V frames, because the synthetic HUD was drawn using the same layout the
  detectors read.
* **UNVERIFIED**: the logic is tested, but its assumptions about the real game have
  not been checked. That covers menu labels, colours, positions, timings and
  Windows-only APIs.
* **STUB**: an interface only. It returns `outcome: "stub"`.

No component is `CAPTURE_VERIFIED` yet: no real recorded captures were available
while this was built.

| Component | Status | Notes |
|---|---|---|
| Blackboard, clocks, i18n (en-US / zh-TW) | SYNTHETIC_VERIFIED | Pure logic. Catalog parity is enforced by a test. |
| SafetyGovernor (E-Stop latch, pause, focus, takeover) | SYNTHETIC_VERIFIED | Pure logic, fully tested with a fake clock. |
| Global E-Stop hotkey (`RegisterHotKey`) | UNVERIFIED | Windows-only. Not run in this build environment. |
| Focus watchdog: Windows provider (`GetForegroundWindow`) | UNVERIFIED | Windows-only. The matching logic is tested. |
| Manual-takeover monitor (pynput, `injected` flag) | UNVERIFIED | Needs pynput ≥ 1.8 on Windows. |
| GuardedActuator + DryRunActuator | SYNTHETIC_VERIFIED | |
| WindowsSendInputActuator (scan codes) | UNVERIFIED | Keyboard only, no analog axes. Phase 2 needs a virtual-gamepad backend for analog control. |
| DXGI capture (dxcam), capture-card capture | UNVERIFIED | |
| Fixture replay + manifest (`origin` mandatory) | SYNTHETIC_VERIFIED | |
| HUD layout defaults (16:9) | UNVERIFIED | Approximate positions and colours. Run `gtao-agent calibrate` on your own screenshots. Other aspect ratios need their own profile. |
| Health/armor bars, wanted stars, spinner, GPS heading, black-screen detector | SYNTHETIC_VERIFIED | Real GTA HUD art (flashing stars, translucency, HDR, the low-health pulse) is untested. |
| List-menu parser (rows, selection, title counter) | SYNTHETIC_VERIFIED | Assumes dark rows, a white highlight and a dark title bar. |
| Tesseract OCR path | SYNTHETIC_VERIFIED | Tested with OpenCV Hershey fonts, not GTA's fonts. It takes about 80 ms per call, so menu reads take about 1 s. |
| Interaction-menu action paths (`data/menu_paths.json`) | UNVERIFIED | Labels come from public knowledge of the game. Edit them for your game version and language. |
| `ensure_invite_only_session` | UNVERIFIED | Pause-menu tab, list and alert flow are tested only against the simulator. The session type is *inferred* from the macro's success, not read from the screen. |
| Snack/armor policy + execution | SYNTHETIC_VERIFIED / UNVERIFIED | The policy is tested. Execution depends on the menu paths above. Snack count is parsed from the row text (`12/30`), and that format is unverified. |
| Session & network watchdog | SYNTHETIC_VERIFIED | Only detects and pauses. Rockstar error-screen text classification is not implemented. The AFK detector only *warns*; it does not keep you in the session. |
| SQLite memory | SYNTHETIC_VERIFIED | Default cooldown values are configurable and may be out of date. |
| Codex CLI integration (`codex exec --json`) | UNVERIFIED | Flags and event names follow the Codex CLI docs, but were not run against a real Codex install here. A fake CLI tests the subprocess path. |
| MCP server (official `mcp` SDK 2.x) | SYNTHETIC_VERIFIED | Tools and resources are exercised in-process. Not yet exercised from a real Codex client. |
| Dashboard view-model | SYNTHETIC_VERIFIED | |
| Tkinter dashboard | SYNTHETIC_VERIFIED | Built and refreshed under Xvfb on Linux. Not yet run on Windows. |
| `navigate_to_objective`, `solve_minigame` | STUB | Phase 2 |
| `execute_combat_or_stealth` | STUB | Only its `auto_snacks` flag works (it toggles the snack/armor policy). Phase 3. |
| `configure_heist_board`, `handle_mission_failure` | STUB | Phase 3 |
| Phone actions (`call_mechanic`, `claim_mmi`) | STUB | Phase 2 |

## Deliberately not implemented

* Hardware HID "isolation" bridges and randomised humanisation or timing jitter.
  Their only purpose would be to hide automation from anti-cheat. See the README.
* Keeping the player from being kicked for AFK. The watchdog warns and does nothing
  else.

## Known gaps to close before Phase 2

1. Record real captures (1080p, 1440p, 21:9) with ground-truth labels. Save them as
   `origin: "recorded"` fixture sets, recalibrate `HudLayout`, and promote detectors to
   CAPTURE_VERIFIED.
2. Batch the menu OCR, for example by reading only the newly revealed row while
   scrolling.
3. Add a virtual-gamepad backend for analog steering and flight.
4. Classify alert and error screens (Rockstar services, transaction failures) with OCR.
