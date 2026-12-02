"""Session macros: ensure we are in an Invite-Only session.

Flow (UNVERIFIED against the real game - labels/positions come from menu_paths.json
and HudLayout): Pause -> tab to "Online" -> Find New Session -> Invite Only Session ->
confirm alert -> wait for load -> HUD visible.
"""

from __future__ import annotations

from gtao_agent.actuation.types import Key
from gtao_agent.capture.base import Frame
from gtao_agent.core.blackboard import NetworkHealth, SessionType
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, run_macro
from gtao_agent.macros.menu_nav import MenuNavigator, load_menu_paths
from gtao_agent.perception import detectors as det
from gtao_agent.perception.menu import fuzzy_index, normalize_label
from gtao_agent.status import Verification


def _selected_tab_label(ctx: MacroContext, frame: Frame) -> str | None:
    rect = det.selected_tab_rect(frame.image, ctx.perception.layout)
    if rect is None or ctx.perception.ocr is None:
        return None
    return ctx.perception.ocr.read_region(frame.image, rect).text


def _alert_text(ctx: MacroContext, frame: Frame) -> str | None:
    if not det.classify_screen(frame.image).is_black or ctx.perception.ocr is None:
        return None
    text = ctx.perception.ocr.read_region(
        frame.image, det.region_px(frame.image, ctx.perception.layout.alert_text)
    ).text
    return text or None


def ensure_invite_only_session(
    ctx: MacroContext, timeout_s: float = 300.0, force: bool = False
) -> MacroResult:
    cfg = load_menu_paths()["pause_menu"]

    def body() -> MacroResult:
        snap = ctx.blackboard.snapshot()
        hud = ctx.perception.analyze(ctx.fresh_frame())
        if not force and snap.session.type is SessionType.INVITE_ONLY and hud.hud_visible:
            return MacroResult(
                Outcome.OK,
                "already in an invite-only session (per blackboard)",
                Verification.UNVERIFIED,
                {"changed": False},
            )
        if not hud.hud_visible:
            raise MacroError(Outcome.FAILED, "freemode HUD not visible; refusing to navigate menus blind")
        if ctx.perception.ocr is None or ctx.perception.ocr.name == "null":
            raise MacroError(Outcome.FAILED, "session switching needs an OCR backend")

        ctx.actuator.tap(Key.PAUSE, settle_s=0.0)
        ctx.wait_until(
            lambda f: det.selected_tab_rect(f.image, ctx.perception.layout), 5.0, "pause menu tabs"
        )
        target = cfg["online_tab"]
        for _ in range(12):
            label = _selected_tab_label(ctx, ctx.fresh_frame()) or ""
            if fuzzy_index([label], target) == 0:
                break
            ctx.tap_and_watch(
                Key.TAB_RIGHT, det.region_px(ctx.fresh_frame().image, ctx.perception.layout.pause_tabs)
            )
        else:
            raise MacroError(Outcome.FAILED, f"pause tab {target!r} not found")
        ctx.log(f"on tab {target!r}")
        ctx.actuator.tap(Key.MENU_ACCEPT, settle_s=0.0)

        nav = MenuNavigator(ctx, open_key=Key.PAUSE, root_title=target, pause_menu=True)
        path: list[str] = list(cfg["invite_only_path"])
        for i, label in enumerate(path):
            nav.activate(label, expect_new_page=i < len(path) - 1)

        keywords = [normalize_label(k) for k in cfg["confirm_keywords"]]
        text = ctx.wait_until(lambda f: _alert_text(ctx, f), 8.0, "session confirmation alert")
        if not any(k in normalize_label(text) for k in keywords):
            ctx.actuator.tap(Key.MENU_BACK)
            raise MacroError(Outcome.FAILED, f"unexpected alert text {text!r}; backed out")
        ctx.log(f"confirm alert {text!r}")
        ctx.actuator.tap(Key.MENU_ACCEPT)
        ctx.blackboard.update("session", type=SessionType.LOADING, network=NetworkHealth.SPINNER)

        start = ctx.clock.monotonic()

        def loaded(f: Frame) -> bool | None:
            o = ctx.perception.analyze(f)
            return True if o.hud_visible and not o.black_screen else None

        # give the transition a moment to blank the screen before checking for HUD
        ctx.clock.sleep(2.0)
        ctx.wait_until(loaded, timeout_s, "session load to finish")
        ctx.blackboard.update("session", type=SessionType.INVITE_ONLY, network=NetworkHealth.OK, players=1)
        return MacroResult(
            Outcome.OK,
            "joined invite-only session",
            Verification.UNVERIFIED,
            {"changed": True, "load_seconds": round(ctx.clock.monotonic() - start, 1)},
        )

    return run_macro(ctx, "ensure_invite_only_session", body)
