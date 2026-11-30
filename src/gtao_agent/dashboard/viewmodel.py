"""Dashboard view-model: pure function of runtime state -> display strings.

Kept free of any GUI toolkit so it is unit-tested on every platform.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from gtao_agent.i18n import Translator
from gtao_agent.runtime import AgentRuntime

GREEN, AMBER, RED, GREY = "#2e7d32", "#f9a825", "#c62828", "#757575"


@dataclass
class Badge:
    text: str
    color: str


@dataclass
class DashboardView:
    title: str
    session: Badge
    org: Badge
    network: Badge
    focus: Badge
    safety: Badge
    player_lines: list[tuple[str, str]]
    controller_line: str
    cooldown_lines: list[tuple[str, str]]
    event_lines: list[str]
    tool_lines: list[str]
    perf_line: str
    hotkey_hint: str
    buttons: dict[str, str] = field(default_factory=dict)


def _pct(v: float | None, tr: Translator) -> str:
    return tr.t("player.unknown") if v is None else f"{v * 100:.0f}%"


def build_view(rt: AgentRuntime, tr: Translator) -> DashboardView:
    snap = rt.blackboard.snapshot()
    s, p, c, sf = snap.session, snap.player, snap.controller, snap.safety

    session_color = {"invite_only": GREEN, "public": AMBER, "disconnected": RED, "loading": AMBER}.get(
        s.type.value, GREY
    )
    net_color = {"ok": GREEN, "spinner": AMBER, "stalled": RED, "error": RED}.get(s.network.value, GREY)
    if sf.focus_ok is None:
        focus = Badge(tr.t("status.focus_unknown"), GREY)
    else:
        focus = Badge(
            tr.t("status.focus_ok") if sf.focus_ok else tr.t("status.focus_lost"),
            GREEN if sf.focus_ok else RED,
        )

    now = rt.clock.monotonic()
    if sf.estopped:
        safety = Badge(tr.t("safety.estop_active", reason=sf.estop_reason), RED)
    elif sf.manual_takeover_until and sf.manual_takeover_until > now:
        safety = Badge(tr.t("safety.takeover", seconds=f"{sf.manual_takeover_until - now:.0f}"), AMBER)
    elif sf.paused:
        safety = Badge(tr.t("safety.paused", reasons=", ".join(sf.pause_reasons)), AMBER)
    else:
        safety = Badge(tr.t("safety.running"), GREEN)

    player = [
        (tr.t("player.health"), _pct(p.health, tr)),
        (tr.t("player.armor"), _pct(p.armor, tr)),
        (tr.t("player.wanted"), "★" * (p.wanted_level or 0) or "-"),
        (tr.t("player.objective"), p.objective_text or "-"),
    ]
    controller = (
        tr.t("controller.active", skill=c.active_skill, status=c.skill_status)
        if c.active_skill
        else tr.t("controller.idle")
    )
    cooldowns = []
    for row in rt.memory.cooldowns(rt.clock.utcnow()):
        txt = (
            tr.t("cooldown.ready")
            if row["ready"]
            else tr.t("cooldown.remaining", minutes=f"{row['remaining_s'] / 60:.0f}")
        )
        cooldowns.append((row["activity_id"], txt))
    events = [f"{e.t:9.1f}  {e.kind}  {e.detail}" for e in list(rt.events)[-12:]]
    tools = [
        f"{h['tool']} -> {h['outcome']} [{h['verification']}] {h['ms']}ms"
        for h in list(rt.tool_history)[-10:]
    ]
    perf = (
        f"{rt.tick_stats['fps']:.1f} fps | tick {rt.tick_stats['last_tick_ms']:.1f} ms | "
        f"capture={rt.frames.name} ({rt.frames.verification.value}) | actuator={rt.actuator.backend.name}"
    )
    return DashboardView(
        title=tr.t("app.title"),
        session=Badge(tr.t("status.session", value=tr.t(f"session.{s.type.value}")), session_color),
        org=Badge(
            tr.t("status.org", value=tr.t(f"org.{s.org.value}")),
            GREY if s.org.value in ("unknown", "none") else GREEN,
        ),
        network=Badge(tr.t("status.network", value=tr.t(f"network.{s.network.value}")), net_color),
        focus=focus,
        safety=safety,
        player_lines=player,
        controller_line=controller,
        cooldown_lines=cooldowns,
        event_lines=events,
        tool_lines=tools,
        perf_line=perf,
        hotkey_hint=tr.t("safety.hotkey_hint"),
        buttons={
            "estop": tr.t("safety.estop"),
            "reset": tr.t("safety.reset"),
            "pause": tr.t("safety.pause"),
            "resume": tr.t("safety.resume"),
            "lang": tr.t("lang.toggle"),
            "overlay": tr.t("panel.overlay"),
            "preview": tr.t("panel.preview"),
            "agent": tr.t("panel.agent"),
            "cooldowns": tr.t("panel.cooldowns"),
            "mcp": tr.t("panel.mcp_history"),
        },
    )
