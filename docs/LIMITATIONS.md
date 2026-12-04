# Verification status & known limitations (Phases 1–3)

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
| Mission-screen perception (`perception/mission.py`) | SYNTHETIC_VERIFIED / UNVERIFIED in game | Classifies loading, cutscene, phone call, job lobby, title card, MISSION PASSED / FAILED, gameplay and unknown. Reads the objective line, help text, shard text, lobby and failure menus, results lines and payout. Tested with the simulator oracle and with real Tesseract on synthetic frames. Every region, colour and keyword (`ScreenVocabulary`) is an assumption: GTA draws the MISSION PASSED shard in a display font that Tesseract has not been tested on, and a localised (non-English) game needs a new vocabulary. |
| Overlay-text OCR (`prepare_overlay_text`) | SYNTHETIC_VERIFIED | Keeps bright glyphs that touch a dark outline and skips OCR when none are found, so an empty region is read as "" instead of hallucinated text. Untested on real HDR frames and real subtitle fonts. |
| Radar threat blips, reticle lock-on, on-foot radar scale | SYNTHETIC_VERIFIED | Assumes blue police and red enemy blips, a red-tinted reticle when locked, and a fixed radar scale on foot. Real radar zoom and blip art are unverified. |
| Heist definition (`data/heists/cluckin_bell.json`) | UNVERIFIED | Six missions in order (Slush Fund → … → Scene of the Crime), taken from public guides. Not checked in game. The workflow does not script mission content: it follows the on-screen objective text. |
| Objective rules (`data/objective_rules.json`) | UNVERIFIED | Nine keyword rules map objective text to an action (travel, enter vehicle, interact, evade, combat, hold, wait, minigame). Anything unmatched is handed to a human. The real objective wording is unverified. |
| Heist runner (`missions/runner.py`) | SYNTHETIC_VERIFIED in sim / UNVERIFIED in game | Observe → stage → act loop. Every stage has an entry condition, a success condition, a timeout and a recovery path. Persists progress after each step, so a resumed run never relaunches a completed mission or presses a non-idempotent button twice. Tested end to end in `MissionWorld`, with slow loading, unknown screens, cancels at five points, E-Stop / pause / focus loss, mission failure, lost key presses, and a mission the human finished by hand during a handoff (credited as `completed_inferred`, no payout invented). **No simulator pass is an in-game raid.** |
| On-foot movement (`controllers/on_foot.py`) | SYNTHETIC_VERIFIED in sim / UNVERIFIED in game | Walks toward the radar blip. No obstacle, door or stair handling; a blocked path ends in a handoff after the attempt limit. |
| Evade (`controllers/evade.py`) | SYNTHETIC_VERIFIED in sim / UNVERIFIED in game | Drives away from police blips until the wanted level clears. The sim's police are a crude chaser; real GTA police roadblocks and helicopters are not modelled. |
| Combat (`controllers/combat.py`) | SYNTHETIC_VERIFIED in sim / UNVERIFIED in game | Uses only the game's own lock-on (aim → lock → fire) against NPC targets. Refuses (handoff) unless the session is INVITE_ONLY and the backend is a gamepad. No cover, no weapon choice, no healing beyond the snack policy. |
| `handle_mission_failure` (MCP tool) | SYNTHETIC_VERIFIED / UNVERIFIED in game | `replan` reads the failure reason and menu rows without pressing anything. `quick_restart` and `abort_to_freemode` choose the matching row and confirm. Failure-menu labels are assumed. |
| `run_heist` (MCP tool, `gtao-agent heist`) | SYNTHETIC_VERIFIED in sim / UNVERIFIED in game | Runs the heist runner in the skill slot. Its `verification` is `SYNTHETIC_VERIFIED` only when the frames come from the simulator, and `UNVERIFIED` otherwise. |
| `navigate_to_objective` foot/swim, `stealth=true` (MCP tool) | STUB | The MCP tool still stubs these modes. On-foot travel exists inside the heist runner. Swimming and stealth do not exist anywhere. |
| `solve_minigame`: casino_fingerprint, keypad, plasma_cutter | STUB | Inside the heist runner, an objective that looks like a minigame is handed to a human. |
| `execute_combat_or_stealth` (MCP tool) | STUB | Only its `auto_snacks` flag works. Combat exists inside the heist runner, under the restrictions above. |
| `configure_heist_board` | STUB | Public guides describe the Cluckin' Bell Farm Raid as a chain of contact missions with no planning board, so Phase 3 does not need it. |
| Phone actions (`call_mechanic`, `claim_mmi`) | STUB | Not implemented. The heist runner waits for the contact's call instead of dialling. |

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

## Phase 3: what the simulator does not prove

The mission simulator (`sim/mission_sim.py`) runs six invented scripts that use the
real mission names. Their steps, distances, timings and payouts are made up so the
workflow touches every action type. A clean simulated raid shows that the stage
logic, resume safety and recovery paths work. It does **not** show that the agent
can read the real game's screens, recognise its real objective wording, or survive
its real traffic, police and gunfights.

Live-game risks, roughly in the order they are likely to bite:

1. **Screen reading.** The shard, objective and results regions, the colours and the
   keywords are guesses. If the real screens do not match, the runner sees UNKNOWN
   and hands off after `unknown_grace_s` (it does not press anything blind).
2. **Objective wording.** Objectives that no rule matches are handed off. Expect
   several handoffs on a first live run until `data/objective_rules.json` is edited.
3. **Objective line persistence.** The runner assumes the objective line stays on
   screen during a mission. If the real game fades it out after a few seconds, the
   runner treats "in a mission, no objective" as a transition and hands off after
   `transition_timeout_s`. Only a real recording can settle this.
4. **Mission order.** Taken from public guides (unverified). If the real order
   differs, the runner hands off when it sees a lobby for a mission it already
   counted as done, instead of acting on it.
5. **Driving and flying.** No traffic or obstacle avoidance, no landing-zone check.
   Failures surface as "stuck" or timeouts and end in a retry, then a handoff.
6. **Combat.** Lock-on only, no cover. Expect deaths and mission failures; the runner
   quick-restarts twice, restarts once, then quits and hands off.
7. **Input.** SendInput is keyboard-only. Analog steering and combat need the
   virtual gamepad (`vgamepad` / ViGEmBus), which has not been run here.
8. **Account risk.** Automating GTA Online can violate Rockstar's terms. See the
   README.

## Known gaps

1. Record real captures (1080p, 1440p, 21:9) with ground-truth labels. Save them as
   `origin: "recorded"` fixture sets, recalibrate `HudLayout` and `MissionLayout`,
   and promote detectors to CAPTURE_VERIFIED.
2. Classify alert and error screens (Rockstar services, transaction failures) with OCR.
3. Record real drives, flights, firefights and fingerprint screens to tune the
   controller gains and the minigame layout. Every controller gain in this
   repository was tuned against the simulators only.
4. Collect the real objective lines for all six Cluckin' Bell missions and turn them
   into rules and a replay test.
