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
from gtao_agent.perception.layout import PixelRect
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

        layout = ctx.perception.layout

        def tab_rect(f: Frame) -> PixelRect | None:
            return det.selected_tab_rect(f.image, layout)

        ctx.press_until(
            Key.PAUSE,
            tab_rect,
            unchanged=lambda f: tab_rect(f) is None and ctx.perception.analyze(f).hud_visible,
            timeout_s=1.0,
            recheck_s=4.0,
            retries=1,
            what="open pause menu",
        )
        target = cfg["online_tab"]
        for _ in range(12):
            f = ctx.fresh_frame()
            label = _selected_tab_label(ctx, f) or ""
            if fuzzy_index([label], target) == 0:
                break
            before = tab_rect(f)

            def tab_moved(fr: Frame, before: PixelRect | None = before) -> PixelRect | None:
                r = tab_rect(fr)
                return r if r is not None and r != before else None

            def tab_stayed(fr: Frame, before: PixelRect | None = before) -> bool:
                return tab_rect(fr) == before

            ctx.press_until(
                Key.TAB_RIGHT,
                tab_moved,
                unchanged=tab_stayed,
                what="pause tab right",
            )
        else:
            raise MacroError(Outcome.FAILED, f"pause tab {target!r} not found")
        ctx.log(f"on tab {target!r}")

        def list_focused(f: Frame) -> bool | None:
            return True if ctx.perception.read_menu(f, pause_menu=True, read_rows=False).open else None

        ctx.press_until(
            Key.MENU_ACCEPT,
            list_focused,
            unchanged=lambda f: tab_rect(f) is not None and not list_focused(f),
            what=f"enter {target!r} tab",
        )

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

        def alert_gone(f: Frame) -> bool | None:
            return None if _alert_text(ctx, f) else True

        ctx.press_until(
            Key.MENU_ACCEPT,
            alert_gone,
            unchanged=lambda f: _alert_text(ctx, f) is not None,
            timeout_s=1.0,
            recheck_s=1.0,
            retries=1,
            what="confirm new session",
        )
        ctx.blackboard.update("session", type=SessionType.LOADING, network=NetworkHealth.SPINNER)

        start = ctx.clock.monotonic()

        def loaded(f: Frame) -> bool | None:
            o = ctx.perception.analyze(f)
            return True if o.hud_visible and not o.black_screen else None

        # the transition must blank the screen first, otherwise the old session's HUD
        # would be mistaken for the new one
        ctx.wait_until(
            lambda f: True if ctx.perception.analyze(f).black_screen else None, 10.0, "session transition"
        )
        deadline = ctx.clock.monotonic() + timeout_s
        while True:
            ctx.require_permit()
            value, _ = ctx.poll(loaded, 1.0)
            if value:
                break
            if ctx.clock.monotonic() >= deadline:
                raise MacroError(Outcome.TIMEOUT, "timed out waiting for session load to finish")
        ctx.blackboard.update("session", type=SessionType.INVITE_ONLY, network=NetworkHealth.OK, players=1)
        return MacroResult(
            Outcome.OK,
            "joined invite-only session",
            Verification.UNVERIFIED,
            {"changed": True, "load_seconds": round(ctx.clock.monotonic() - start, 1)},
        )

    return run_macro(ctx, "ensure_invite_only_session", body)
