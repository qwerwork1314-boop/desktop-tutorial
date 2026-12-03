"""Clear NPC hostiles using the game's own lock-on (assisted aim), nothing more.

Scope and guards (deliberate):

* **NPCs only, never players.** The skill refuses to run (FAILED, ``handoff``) unless this agent has
  verified an Invite-Only session (``SessionType.INVITE_ONLY`` on the blackboard), so
  there is nobody else in the session to target.
* **No screen-space aiming.** It holds the aim trigger and relies on the game's lock-on
  (gamepad assisted-aim targeting).  It only fires while the game itself shows a
  locked reticle.  If lock-on is unavailable (free aim, keyboard and mouse), the skill
  returns FAILED with a handoff note instead of trying to aim.
* **Analog backend required** (aim/fire triggers on a virtual pad).

Observable success: no hostile (red) blips on the radar for ``clear_hold_s``.

Verification: SYNTHETIC (``sim.mission_sim``).  UNVERIFIED in game: reticle colour,
lock-on behaviour per weapon, and the red-blip colour are assumptions.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from gtao_agent.actuation.control import FOOT_MAP, Channel, ControlOutput
from gtao_agent.actuation.types import Axis
from gtao_agent.core.blackboard import SessionType
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, run_macro
from gtao_agent.perception import detectors as det
from gtao_agent.perception.mission import radar_blips, reticle_locked
from gtao_agent.status import Verification


@dataclass
class CombatConfig:
    control_hz: float = 15.0
    lock_wait_s: float = 1.2  # hold aim this long waiting for the game to lock on
    burst_max_s: float = 4.0  # stop firing after this long on one lock
    approach_s: float = 1.0  # walk towards the nearest hostile when nothing locks
    clear_hold_s: float = 1.5
    min_health: float = 0.25  # stop and hand off below this (the survival policy may heal)
    require_invite_only: bool = True


def clear_hostiles(
    ctx: MacroContext, timeout_s: float = 180.0, cfg: CombatConfig | None = None
) -> MacroResult:
    cfg = cfg or CombatConfig()

    session = ctx.blackboard.snapshot().session.type
    if cfg.require_invite_only and session is not SessionType.INVITE_ONLY:
        return MacroResult(
            Outcome.FAILED,
            f"combat refused: session is {session.value!r}, not a verified Invite-Only session",
            Verification.SYNTHETIC_VERIFIED,
            {"handoff": True, "refused": "session_not_invite_only"},
        )
    if not getattr(ctx.actuator.backend, "supports_analog", False):
        return MacroResult(
            Outcome.FAILED,
            "combat needs a gamepad backend (assisted-aim lock-on); hand off to the player",
            Verification.SYNTHETIC_VERIFIED,
            {"handoff": True},
        )
    move = ControlOutput(ctx.actuator, FOOT_MAP)

    def body() -> MacroResult:
        layout = ctx.perception.layout
        dt = 1.0 / cfg.control_hz
        start = ctx.clock.monotonic()
        clear_since: float | None = None
        locks = 0
        try:
            while True:
                ctx.check_cancel()
                now = ctx.clock.monotonic()
                if now - start > timeout_s:
                    raise MacroError(Outcome.TIMEOUT, f"hostiles not cleared within {timeout_s:.0f}s")
                img = ctx.fresh_frame().image
                bar = det.read_bar(img, layout.health)
                if bar is None:
                    if clear_since is not None:  # radar was clear; the screen moved on (objective done)
                        return MacroResult(
                            Outcome.OK,
                            "no hostile blips left (screen changed)",
                            Verification.UNVERIFIED,
                            {"seconds": round(now - start, 1), "locks": locks},
                        )
                    raise MacroError(Outcome.FAILED, "HUD not visible during combat")
                if bar.fill < cfg.min_health:
                    raise MacroError(Outcome.FAILED, f"health low ({bar.fill:.2f}); handing off")
                hostiles = radar_blips(img, layout, layout.mission.enemy_hsv)
                if not hostiles:
                    clear_since = clear_since if clear_since is not None else now
                    if now - clear_since >= cfg.clear_hold_s:
                        return MacroResult(
                            Outcome.OK,
                            "no hostile blips left",
                            Verification.UNVERIFIED,
                            {"seconds": round(now - start, 1), "locks": locks},
                        )
                    ctx.clock.sleep(dt)
                    continue
                clear_since = None
                # aim and let the game pick the target
                ctx.actuator.set_axis(Axis.LEFT_TRIGGER, 1.0)
                locked, _ = ctx.poll(
                    lambda f: True if reticle_locked(f.image, layout) else None, cfg.lock_wait_s
                )
                if locked:
                    locks += 1
                    ctx.actuator.set_axis(Axis.RIGHT_TRIGGER, 1.0)
                    ctx.poll(lambda f: None if reticle_locked(f.image, layout) else True, cfg.burst_max_s)
                    ctx.actuator.set_axis(Axis.RIGHT_TRIGGER, 0.0)
                    ctx.actuator.set_axis(Axis.LEFT_TRIGGER, 0.0)  # re-aim to cycle to the next target
                    ctx.clock.sleep(dt)
                    continue
                ctx.actuator.set_axis(Axis.LEFT_TRIGGER, 0.0)
                nearest = hostiles[0]
                b = math.radians(nearest.bearing_deg)
                end = ctx.clock.monotonic() + cfg.approach_s
                while ctx.clock.monotonic() < end:
                    ctx.check_cancel()
                    move.apply({Channel.MOVE_X: math.sin(b), Channel.MOVE_Y: math.cos(b)})
                    ctx.clock.sleep(dt)
                move.neutral()
        finally:
            move.neutral()
            ctx.actuator.set_axis(Axis.RIGHT_TRIGGER, 0.0)
            ctx.actuator.set_axis(Axis.LEFT_TRIGGER, 0.0)

    return run_macro(ctx, "clear_hostiles", body)
