"""Macro-level skill & resource facade exposed to System 2 (Codex) via MCP.

Pure Python (no MCP dependency) so it is unit-testable.  Every tool result carries an
explicit ``verification`` field; unimplemented tools return ``outcome="stub"``.
Raw per-frame control is deliberately NOT exposed.
"""

from __future__ import annotations

import base64
import time
from typing import Any, Literal

import cv2

from gtao_agent.core.blackboard import OrgStatus
from gtao_agent.macros.base import MacroContext, MacroResult, Outcome, run_macro
from gtao_agent.macros.menu_nav import interaction_menu_action
from gtao_agent.macros.session import ensure_invite_only_session
from gtao_agent.runtime import AgentRuntime
from gtao_agent.status import Verification

OrgAction = Literal[
    "register_ceo",
    "register_mc",
    "retire_ceo",
    "spawn_sparrow",
    "spawn_kosatka",
    "request_personal_vehicle",
    "call_mechanic",
    "claim_mmi",
]

PHONE_ACTIONS = {"call_mechanic", "claim_mmi"}


def _stub(tool: str, phase: str, note: str = "") -> dict[str, Any]:
    return MacroResult(
        Outcome.STUB,
        f"{tool} is not implemented yet (planned for {phase}). {note}".strip(),
        Verification.STUB,
    ).to_dict()


class SkillFacade:
    def __init__(self, rt: AgentRuntime) -> None:
        self.rt = rt

    def _record(self, tool: str, args: dict[str, Any], result: dict[str, Any], t0: float) -> dict[str, Any]:
        self.rt.tool_history.append(
            {
                "tool": tool,
                "args": args,
                "outcome": result.get("outcome"),
                "detail": result.get("detail", ""),
                "verification": result.get("verification"),
                "ms": round((time.perf_counter() - t0) * 1000),
            }
        )
        return result

    # -- resources -----------------------------------------------------------------------
    def session_status(self) -> dict[str, Any]:
        snap = self.rt.blackboard.snapshot()
        return {
            "session": snap.session.__dict__
            | {
                "type": snap.session.type.value,
                "network": snap.session.network.value,
                "org": snap.session.org.value,
            },
            "safety": snap.safety.__dict__,
            "controller": {
                "active_skill": snap.controller.active_skill,
                "status": snap.controller.skill_status,
            },
            "capture": {
                "source": self.rt.frames.name,
                "verification": self.rt.frames.verification.value,
                "fps": round(self.rt.tick_stats["fps"], 1),
            },
            "actuator": {
                "backend": self.rt.actuator.backend.name,
                "verification": self.rt.actuator.backend.verification.value,
            },
            "session_type_provenance": "inferred from agent actions; not read from the game screen",
        }

    def player_state(self) -> dict[str, Any]:
        p = self.rt.blackboard.snapshot().player
        fresh = self.rt.blackboard.is_fresh("player", 2.0)
        return p.__dict__ | {"fresh": fresh, "note": "cash/bank/zone not perceived in Phase 1"}

    def heist_schedule(self) -> dict[str, Any]:
        now = self.rt.clock.utcnow()
        return {
            "now_utc": now.isoformat(timespec="seconds"),
            "cooldowns": self.rt.memory.cooldowns(now),
            "properties": self.rt.memory.properties(),
            "active": self.rt.memory.kv_get("active_heist"),
            "verified_income_per_hour_3h": self.rt.memory.income_rate(now),
        }

    def vision_frame(self, max_width: int = 640, annotate: bool = True) -> dict[str, Any]:
        frame = self.rt.frames.latest or self.rt.frames.grab()
        if frame is None:
            return {"available": False}
        img = frame.image.copy()
        if annotate:
            obs = self.rt.perception.analyze(frame, want_overlay=True)
            for box in obs.overlay:
                r = box.rect
                cv2.rectangle(img, (r.x, r.y), (r.x2, r.y2), box.color, 2)
                if box.label:
                    cv2.putText(
                        img, box.label, (r.x, max(12, r.y - 4)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, box.color, 1
                    )
        h, w = img.shape[:2]
        if w > max_width:
            img = cv2.resize(img, (max_width, round(h * max_width / w)), interpolation=cv2.INTER_AREA)
        ok, buf = cv2.imencode(".png", img)
        return {
            "available": ok,
            "frame_id": frame.frame_id,
            "source": frame.source,
            "png_base64": base64.b64encode(buf.tobytes()).decode("ascii") if ok else "",
        }

    def history(self, heist_id: str) -> dict[str, Any]:
        return self.rt.memory.heist_summary(heist_id)

    # -- tools -------------------------------------------------------------------------------
    def ensure_invite_only_session(self, timeout_sec: float = 300.0) -> dict[str, Any]:
        t0 = time.perf_counter()
        res = self.rt.run_skill(
            "ensure_invite_only_session", lambda ctx: ensure_invite_only_session(ctx, timeout_s=timeout_sec)
        )
        return self._record("ensure_invite_only_session", {"timeout_sec": timeout_sec}, res.to_dict(), t0)

    def manage_org_and_vehicle(self, action: OrgAction, target_name: str = "") -> dict[str, Any]:
        t0 = time.perf_counter()
        args = {"action": action, "target_name": target_name}
        if action in PHONE_ACTIONS:
            return self._record(
                "manage_org_and_vehicle",
                args,
                _stub(f"manage_org_and_vehicle({action})", "Phase 2", "Smartphone UI agent not built."),
                t0,
            )

        def skill(ctx: MacroContext) -> MacroResult:
            res = run_macro(ctx, action, lambda: interaction_menu_action(ctx, action))
            if res.ok and action in ("register_ceo", "register_mc", "retire_ceo"):
                org = {
                    "register_ceo": OrgStatus.CEO,
                    "register_mc": OrgStatus.MC,
                    "retire_ceo": OrgStatus.NONE,
                }[action]
                ctx.blackboard.update("session", org=org)
            return res

        res = self.rt.run_skill(f"manage_org_and_vehicle:{action}", skill)
        return self._record("manage_org_and_vehicle", args, res.to_dict(), t0)

    def eat_snack_or_armor(self, item: Literal["snack", "armor"]) -> dict[str, Any]:
        from gtao_agent.macros.survival import execute_survival_action

        t0 = time.perf_counter()
        action = "eat_snack" if item == "snack" else "equip_armor"
        res = self.rt.run_skill(f"survival:{action}", lambda ctx: execute_survival_action(ctx, action))
        return self._record("eat_snack_or_armor", {"item": item}, res.to_dict(), t0)

    def navigate_to_objective(self, transport: str, stealth: bool, timeout_sec: float) -> dict[str, Any]:
        t0 = time.perf_counter()
        args = {"transport": transport, "stealth": stealth, "timeout_sec": timeout_sec}
        if stealth:
            return self._record(
                "navigate_to_objective",
                args,
                _stub(
                    "navigate_to_objective(stealth=True)",
                    "Phase 3",
                    "Vision-cone-aware stealth routing does not exist yet.",
                ),
                t0,
            )
        if transport == "drive":
            from gtao_agent.controllers.driving import DriveConfig, drive_to_objective

            dcfg = DriveConfig.preset(self.rt.cfg.control.drive_preset)
            res = self.rt.run_skill(
                "navigate:drive", lambda ctx: drive_to_objective(ctx, timeout_s=timeout_sec, cfg=dcfg)
            )
        elif transport == "heli":
            from gtao_agent.controllers.flight import FlightConfig, fly_to_objective

            fcfg = FlightConfig.preset(self.rt.cfg.control.flight_preset)
            res = self.rt.run_skill(
                "navigate:heli", lambda ctx: fly_to_objective(ctx, timeout_s=timeout_sec, cfg=fcfg)
            )
        else:
            return self._record(
                "navigate_to_objective",
                args,
                _stub(
                    f"navigate_to_objective({transport})",
                    "Phase 3",
                    "Only 'drive' and 'heli' are implemented.",
                ),
                t0,
            )
        return self._record("navigate_to_objective", args, res.to_dict(), t0)

    def execute_combat_or_stealth(self, mode: str, auto_snacks: bool, timeout_sec: float) -> dict[str, Any]:
        if auto_snacks != self.rt.survival.cfg.enabled:
            self.rt.survival.cfg.enabled = auto_snacks
        return self._record(
            "execute_combat_or_stealth",
            {"mode": mode, "auto_snacks": auto_snacks},
            _stub(
                "execute_combat_or_stealth",
                "Phase 3",
                f"auto_snacks policy is now {'ON' if auto_snacks else 'OFF'}; combat/stealth controllers do not exist yet.",
            ),
            time.perf_counter(),
        )

    def solve_minigame(self, type: str, timeout_sec: float) -> dict[str, Any]:  # noqa: A002 - MCP contract name
        t0 = time.perf_counter()
        if type != "cayo_fingerprint":
            return self._record(
                "solve_minigame",
                {"type": type},
                _stub(f"solve_minigame({type})", "Phase 3", "Only 'cayo_fingerprint' is implemented."),
                t0,
            )
        from gtao_agent.minigames.cayo_fingerprint import solve_cayo_fingerprint

        res = self.rt.run_skill(
            "minigame:cayo_fingerprint", lambda ctx: solve_cayo_fingerprint(ctx, timeout_s=timeout_sec)
        )
        return self._record("solve_minigame", {"type": type}, res.to_dict(), t0)

    def configure_heist_board(
        self, heist_id: str, approach: str, targets_json: str, cuts_json: str
    ) -> dict[str, Any]:
        return self._record(
            "configure_heist_board",
            {"heist_id": heist_id, "approach": approach},
            _stub("configure_heist_board", "Phase 3"),
            time.perf_counter(),
        )

    def handle_mission_failure(self, action: str) -> dict[str, Any]:
        return self._record(
            "handle_mission_failure",
            {"action": action},
            _stub("handle_mission_failure", "Phase 3"),
            time.perf_counter(),
        )

    def emergency_stop(self, reason: str) -> dict[str, Any]:
        t0 = time.perf_counter()
        self.rt.emergency_stop(f"codex: {reason}")
        res = MacroResult(
            Outcome.OK,
            "E-Stop latched; a human must reset it from the dashboard/CLI",
            Verification.SYNTHETIC_VERIFIED,
        )
        return self._record("emergency_stop", {"reason": reason}, res.to_dict(), t0)
