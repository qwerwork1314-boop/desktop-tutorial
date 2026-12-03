"""GTA MCP server (macro-level only) built on the official ``mcp`` Python SDK (2.x).

Resources: gtao://session/status, gtao://player/state, gtao://heist/schedule,
           gtao://vision/frame, gtao://memory/history/{heist_id},
           gtao://heist/progress/{heist_id}
Tools:     ensure_invite_only_session, manage_org_and_vehicle, navigate_to_objective,
           execute_combat_or_stealth, solve_minigame, configure_heist_board,
           handle_mission_failure, run_heist, eat_snack_or_armor, emergency_stop

Long-running tools execute in a worker thread so the MCP event loop stays responsive
(an ``emergency_stop`` call is never queued behind a running macro).
"""

from __future__ import annotations

import json
from typing import Any, Literal

import anyio

from gtao_agent.mcp_server.skills import OrgAction, SkillFacade

INSTRUCTIONS = """\
You are the strategic layer (System 2) of an external GTA V agent.  You only issue
macro-level skills; per-frame driving/aiming/flight/hacking is handled locally.
Always read gtao://session/status first.  Treat any result whose outcome is "stub"
as unavailable and plan around it; never claim a stub succeeded.  If anything looks
unsafe or unexpected, call emergency_stop.  You cannot reset an E-Stop or un-pause
the agent - only the human operator can.
"""


def _json(data: Any) -> str:
    return json.dumps(data, default=str, ensure_ascii=False)


def build_server(facade: SkillFacade) -> Any:
    from mcp.server.mcpserver import MCPServer

    server = MCPServer("gtao", instructions=INSTRUCTIONS, version="0.1.0")

    @server.resource(
        "gtao://session/status",
        mime_type="application/json",
        description="Session type, network health, org status, safety and controller state",
    )
    def session_status() -> str:
        return _json(facade.session_status())

    @server.resource(
        "gtao://player/state",
        mime_type="application/json",
        description="Health, armor, wanted level, objective text, GPS heading",
    )
    def player_state() -> str:
        return _json(facade.player_state())

    @server.resource(
        "gtao://heist/schedule",
        mime_type="application/json",
        description="Cooldown ledger, owned properties, active heist, verified income rate",
    )
    def heist_schedule() -> str:
        return _json(facade.heist_schedule())

    @server.resource(
        "gtao://vision/frame",
        mime_type="application/json",
        description="Downscaled annotated frame as base64 PNG (on demand, for ambiguous screens)",
    )
    def vision_frame() -> str:
        return _json(facade.vision_frame())

    @server.resource(
        "gtao://memory/history/{heist_id}",
        mime_type="application/json",
        description="Prior attempts, failure signatures, average duration and payout",
    )
    def history(heist_id: str) -> str:
        return _json(facade.history(heist_id))

    @server.resource(
        "gtao://heist/progress/{heist_id}",
        mime_type="application/json",
        description="Persisted heist workflow progress: completed missions, current stage, handoff reason",
    )
    def heist_progress(heist_id: str) -> str:
        return _json(facade.heist_progress(heist_id))

    @server.tool(
        description="Run a whole heist workflow (mission start, setups, finale, results) from the screen, "
        "resuming from persisted progress without repeating completed steps. Hands off to the human "
        "(pauses the agent) on anything it cannot do. heist_id: cluckin_bell. UNVERIFIED on the real game."
    )
    async def run_heist(heist_id: str = "cluckin_bell", resume: bool = True) -> dict[str, Any]:
        return await anyio.to_thread.run_sync(facade.run_heist, heist_id, resume)

    @server.tool(
        description="Switch to (or confirm) an Invite-Only GTA Online session via the pause menu. UNVERIFIED."
    )
    async def ensure_invite_only_session(timeout_sec: float = 300.0) -> dict[str, Any]:
        return await anyio.to_thread.run_sync(facade.ensure_invite_only_session, timeout_sec)

    @server.tool(
        description="Interaction-menu logistics: register/retire CEO or MC, request Kosatka/Sparrow/"
        "personal vehicle. Phone actions (call_mechanic, claim_mmi) are stubs in Phase 1."
    )
    async def manage_org_and_vehicle(action: OrgAction, target_name: str = "") -> dict[str, Any]:
        return await anyio.to_thread.run_sync(facade.manage_org_and_vehicle, action, target_name)

    @server.tool(description="Eat a snack or equip armor through the Interaction Menu.")
    async def eat_snack_or_armor(item: Literal["snack", "armor"]) -> dict[str, Any]:
        return await anyio.to_thread.run_sync(facade.eat_snack_or_armor, item)

    @server.tool(
        description="Travel to the objective blip: transport=drive (GPS route following + unstuck) or heli (takeoff, cruise, land on blip). foot/swim and stealth=true are stubs. UNVERIFIED on the real game."
    )
    async def navigate_to_objective(
        transport: Literal["drive", "heli", "foot", "swim"], stealth: bool = False, timeout_sec: float = 300.0
    ) -> dict[str, Any]:
        return facade.navigate_to_objective(transport, stealth, timeout_sec)

    @server.tool(description="STUB (Phase 3) except auto_snacks, which toggles the local snack/armor policy.")
    async def execute_combat_or_stealth(
        mode: Literal["stealth_avoid", "stealth_takedown", "combat_cover", "evade_cops"],
        auto_snacks: bool = True,
        timeout_sec: float = 300.0,
    ) -> dict[str, Any]:
        return facade.execute_combat_or_stealth(mode, auto_snacks, timeout_sec)

    @server.tool(
        description="Local CV minigame solvers: cayo_fingerprint implemented (UNVERIFIED on the real game); others are stubs."
    )
    async def solve_minigame(
        type: Literal["cayo_fingerprint", "casino_fingerprint", "keypad", "plasma_cutter"],  # noqa: A002
        timeout_sec: float = 120.0,
    ) -> dict[str, Any]:
        return facade.solve_minigame(type, timeout_sec)

    @server.tool(description="STUB (Phase 3): configure a heist planning board.")
    async def configure_heist_board(
        heist_id: str, approach: str, targets_json: str = "{}", cuts_json: str = "{}"
    ) -> dict[str, Any]:
        return facade.configure_heist_board(heist_id, approach, targets_json, cuts_json)

    @server.tool(
        description="On the MISSION FAILED screen: quick_restart, abort_to_freemode (Quit), or replan "
        "(read the failure reason and options without pressing anything). UNVERIFIED on the real game."
    )
    async def handle_mission_failure(
        action: Literal["quick_restart", "abort_to_freemode", "replan"],
    ) -> dict[str, Any]:
        return await anyio.to_thread.run_sync(facade.handle_mission_failure, action)

    @server.tool(description="Latch the emergency stop: releases all inputs and cancels the running skill.")
    async def emergency_stop(reason: str) -> dict[str, Any]:
        return facade.emergency_stop(reason)

    return server
