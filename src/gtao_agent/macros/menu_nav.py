"""Closed-loop list-menu navigation (Interaction Menu, pause-menu lists).

Every step is verified visually: the navigator OCRs the visible rows, computes the
needed Up/Down presses, re-reads the selected row, and only then presses Enter.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

from gtao_agent.actuation.types import Key
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome
from gtao_agent.perception.layout import PixelRect
from gtao_agent.perception.menu import MenuObservation, fuzzy_index, normalize_label
from gtao_agent.status import Verification


@cache
def load_menu_paths() -> dict[str, Any]:
    raw = resources.files("gtao_agent").joinpath("data/menu_paths.json").read_text(encoding="utf-8")
    data: dict[str, Any] = json.loads(raw)
    return data


@dataclass
class MenuNavigator:
    ctx: MacroContext
    open_key: Key = Key.INTERACTION_MENU
    root_title: str = "Interaction Menu"
    pause_menu: bool = False
    open_timeout_s: float = 3.0
    page_timeout_s: float = 3.0
    max_scroll_presses: int = 40
    select_attempts: int = 3

    # -- observation -----------------------------------------------------------------
    def observe(self, read_rows: bool = True) -> MenuObservation:
        return self.ctx.perception.read_menu(self.ctx.fresh_frame(), self.pause_menu, read_rows=read_rows)

    def _require_ocr(self, obs: MenuObservation) -> None:
        ocr = self.ctx.perception.ocr
        if ocr is None or ocr.name == "null":
            raise MacroError(
                Outcome.FAILED, "menu navigation needs an OCR backend (install tesseract + pytesseract)"
            )

    def _is_root(self, obs: MenuObservation) -> bool:
        return normalize_label(obs.title) == normalize_label(self.root_title) or (
            fuzzy_index([obs.title], self.root_title) is not None
        )

    # -- actions -----------------------------------------------------------------------
    def ensure_open_at_root(self) -> MenuObservation:
        obs = self.observe(read_rows=False)
        backs = 0
        while obs.open and not self._is_root(obs):
            self._require_ocr(obs)
            if backs >= 6:
                raise MacroError(Outcome.FAILED, f"could not return to root menu (title {obs.title!r})")
            self.ctx.log(f"back from {obs.title!r}")
            self.ctx.tap_and_watch(Key.MENU_BACK, self.menu_rect())
            backs += 1
            obs = self.observe(read_rows=False)
        if not obs.open:
            self.ctx.log("open menu")
            self.ctx.actuator.tap(self.open_key, settle_s=0.0)
            obs = self.ctx.wait_until(
                lambda f: (
                    o
                    if (o := self.ctx.perception.read_menu(f, self.pause_menu, read_rows=False)).open
                    else None
                ),
                self.open_timeout_s,
                "menu to open",
            )
        self._require_ocr(obs)
        if not self._is_root(obs):
            raise MacroError(Outcome.FAILED, f"menu opened on unexpected page {obs.title!r}")
        return obs

    def menu_rect(self) -> PixelRect:
        lay = self.ctx.perception.layout
        L = lay.pause_menu_list if self.pause_menu else lay.interaction_menu
        w, h = self.ctx.frame_size()
        top = L.title_y
        bottom = L.rows_top + L.max_rows * L.row_h
        return PixelRect(round(L.x * w), round(top * h), round(L.width * w), round((bottom - top) * h))

    def _tap_n(self, key: Key, n: int) -> None:
        """Press ``key`` n times, each time waiting only until the menu redraws."""
        rect = self.menu_rect()
        for _ in range(n):
            self.ctx.check_cancel()
            if not self.ctx.tap_and_watch(key, rect):
                self.ctx.log(f"no visible change after {key.value}")

    def select(self, label: str) -> MenuObservation:
        """Move the highlight onto ``label`` (scrolling if needed); return verified obs."""
        presses = 0
        for _attempt in range(self.select_attempts):
            obs = self.observe(read_rows=True)
            self._require_ocr(obs)
            idx = fuzzy_index(obs.items, label)
            while idx is None:
                # not on screen: move to the last visible row then one further to scroll
                assert obs.selected is not None
                step = len(obs.rows) - obs.selected
                if presses + step > self.max_scroll_presses:
                    raise MacroError(Outcome.FAILED, f"menu item {label!r} not found (seen {obs.items})")
                self._tap_n(Key.MENU_DOWN, step)
                presses += step
                obs = self.observe(read_rows=True)
                idx = fuzzy_index(obs.items, label)
            assert obs.selected is not None
            delta = idx - obs.selected
            self._tap_n(Key.MENU_DOWN if delta > 0 else Key.MENU_UP, abs(delta))
            check = self.observe(read_rows=True)
            if (
                check.selected is not None
                and check.items
                and fuzzy_index([check.items[check.selected]], label) == 0
            ):
                self.ctx.log(f"selected {label!r}")
                return check
            self.ctx.log(
                f"selection verify failed for {label!r}; got {check.items[check.selected or 0] if check.items else None!r}"
            )
        raise MacroError(Outcome.FAILED, f"could not verify selection of {label!r}")

    def activate(self, label: str, expect_new_page: bool) -> MenuObservation:
        before = self.select(label)
        self.ctx.actuator.tap(Key.MENU_ACCEPT, settle_s=0.0)
        if not expect_new_page:
            return before

        def page_changed(f: Any) -> MenuObservation | None:
            o = self.ctx.perception.read_menu(f, self.pause_menu, read_rows=False)
            return o if o.open and normalize_label(o.title) != normalize_label(before.title) else None

        obs = self.ctx.wait_until(page_changed, self.page_timeout_s, f"submenu after {label!r}")
        self.ctx.log(f"entered page {obs.title!r}")
        return obs

    def close(self) -> None:
        obs = self.observe(read_rows=False)
        if obs.open:
            self.ctx.actuator.tap(self.open_key, settle_s=0.0)
            self.ctx.wait_until(
                lambda f: (
                    True
                    if not self.ctx.perception.read_menu(f, self.pause_menu, read_rows=False).open
                    else None
                ),
                self.open_timeout_s,
                "menu to close",
            )

    def run_path(self, path: list[str], close_after: bool = True) -> MacroResult:
        self.ensure_open_at_root()
        last: MenuObservation | None = None
        for i, label in enumerate(path):
            last = self.activate(label, expect_new_page=i < len(path) - 1)
        data: dict[str, Any] = {"path": path}
        if last is not None and last.selected is not None and last.items:
            data["selected_row_text"] = last.items[last.selected]
        if close_after:
            self.close()
        return MacroResult(Outcome.OK, "menu path executed", Verification.UNVERIFIED, data)


def interaction_menu_action(ctx: MacroContext, action: str, close_after: bool = True) -> MacroResult:
    paths = load_menu_paths()["interaction_menu"]
    path = paths["actions"].get(action)
    if path is None:
        return MacroResult(Outcome.FAILED, f"unknown interaction-menu action {action!r}")
    nav = MenuNavigator(ctx, root_title=paths["root_title"])
    return nav.run_path(list(path), close_after=close_after)
