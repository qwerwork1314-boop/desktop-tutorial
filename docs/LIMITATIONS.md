# Verification status & known limitations (Phases 1–2)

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
| ControlOutput (analog axes / sigma-delta key pulses) | SYNTHETIC_VERIFIED | The average duty cycle matches the command. Key pulses switch at the control rate (15 Hz), so whether GTA's input smoothing makes keyboard steering acceptable is unverified. |
| Virtual gamepad backend (`vgamepad` / ViGEmBus) | UNVERIFIED | Windows plus a driver. Not run here. The button mapping for menus on a pad is an assumption. |
| Minimap objective blip, altimeter, map-motion detectors | SYNTHETIC_VERIFIED | Assumes a heading-up radar, a yellow or green round blip, and an altimeter bar with a white marker on the radar's left edge. All unverified. In the real game the radar zoom changes with speed and in aircraft, which changes what "distance" means. |
| Driving controller (`drive_to_objective`) | SYNTHETIC_VERIFIED in sim / UNVERIFIED in game | Follows the GPS route with PD steering, checks for arrival at the blip, and recovers from being stuck (no map motion while throttling → reverse with counter-steer). **No traffic, pedestrian or obstacle avoidance and no lane keeping:** it only follows the route line. The kinematic car model is not GTA's handling. |
| Helicopter controller (`fly_to_objective`) | SYNTHETIC_VERIFIED in sim / UNVERIFIED in game | Phases: takeoff, cruise, approach, descend, landed. Tested with keyboard and analog input and with wind. **No landing-zone safety check** (slopes, water, rooftops, trees) and no terrain or building avoidance: it flies straight to the blip at cruise altitude. |
| Cayo fingerprint solver (`solve_cayo_fingerprint`) | SYNTHETIC_VERIFIED in sim / UNVERIFIED in game | Uses normalised cross-correlation per strip, against blurred, noisy and shifted synthetic strips. Screen positions, the selected-strip marker, the key bindings and the submit key are assumptions about the real minigame. The real minigame also has a timer and limited attempts, which the solver does not model. |
| `navigate_to_objective` foot/swim, `stealth=true` | STUB | Phase 3 |
| `solve_minigame`: casino_fingerprint, keypad, plasma_cutter | STUB | Phase 3 |
| `execute_combat_or_stealth` | STUB | Only its `auto_snacks` flag works (it toggles the snack/armor policy). Phase 3. |
| `configure_heist_board`, `handle_mission_failure` | STUB | Phase 3 |
| Phone actions (`call_mechanic`, `claim_mmi`) | STUB | Phase 2 |

## Speed-path assumptions (unverified on the real game)

* `tap_and_watch` assumes that a visible change in the watched region means the
  press took effect. Animated menu backgrounds or flashing highlights could produce
  false "changed" signals. Every macro still re-reads and verifies the selection
  before confirming, so the cost of a false signal is a retry, not a wrong action.
* The OCR cache keys on binarised pixels. If two different labels binarised to
  identical pixels they would share a result. That is practically impossible for
  text, but the cache can be disabled by setting `_cache_size = 0`.
* The 1.0 throttle and the faster helicopter descent were tuned on the simulators.
  Expect to lower them for GTA's real handling.

## Deliberately not implemented

* Hardware HID "isolation" bridges and randomised humanisation or timing jitter.
  Their only purpose would be to hide automation from anti-cheat. See the README.
* Keeping the player from being kicked for AFK. The watchdog warns and does nothing
  else.

## Known gaps to close before Phase 3

1. Record real captures (1080p, 1440p, 21:9) with ground-truth labels. Save them as
   `origin: "recorded"` fixture sets, recalibrate `HudLayout`, and promote detectors to
   CAPTURE_VERIFIED.
2. Batch the menu OCR, for example by reading only the newly revealed row while
   scrolling.
3. Classify alert and error screens (Rockstar services, transaction failures) with OCR.
4. Record real drives, flights and fingerprint screens to tune the controller gains
   and the minigame layout. Every controller gain in this repository was tuned
   against the simulators only.
