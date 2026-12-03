"""Closed-loop list-menu navigation (Interaction Menu, pause-menu lists).

Every press waits for the state it is supposed to produce, not for "any change":

* Up/Down: the highlight moves to another row, or (at the edge of the visible
  window) the highlighted row's content changes because the list scrolled.  This is
  read structurally from the highlight position and the binarised pixels of the
  highlighted row, so background animation behind the translucent menu cannot
  satisfy it and no OCR call is needed per press.
* Enter on a sub-page: the page title changes.
* Enter on a leaf item: the page changes, the menu closes, or the highlighted row
  redraws (e.g. a snack count going from 12/30 to 11/30).

On a timeout the screen is re-checked before a key is pressed again (see
``MacroContext.press_until``), and a key is repeated only if the screen provably
still shows the pre-press state.  After each batch of moves the rows are OCR'd again
and the plan is recomputed from what is actually on screen, so a delayed or dropped
press cannot push the highlight past the target unnoticed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from importlib import resources
from typing import Any

import cv2
import numpy as np

from gtao_agent.actuation.types import Key
from gtao_agent.capture.base import Frame
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, UnexpectedState
from gtao_agent.perception.layout import MenuLayout, PixelRect
from gtao_agent.perception.menu import MenuObservation, detect_menu_rows, fuzzy_index, normalize_label
from gtao_agent.perception.ocr import crop
from gtao_agent.status import Verification


@cache
def load_menu_paths() -> dict[str, Any]:
    raw = resources.files("gtao_agent").joinpath("data/menu_paths.json").read_text(encoding="utf-8")
    data: dict[str, Any] = json.loads(raw)
    return data


_QUANTITY = re.compile(r"\d+\s*/\s*\d+")


@dataclass(frozen=True)
class Cursor:
    """Cheap structural menu state: is it open, which visible row is highlighted, and
    what the highlighted row looks like (binarised, so translucency does not matter)."""

    open: bool
    selected: int | None = None
    rows: int = 0
    sig: np.ndarray | None = None

    def same_as(self, other: Cursor, max_changed_px: int = 12) -> bool:
        if self.open != other.open or self.selected != other.selected or self.rows != other.rows:
            return False
        if self.sig is None or other.sig is None:
            return self.sig is other.sig
        if self.sig.shape != other.sig.shape:
            return False
        # a quantity changing from 12/30 to 11/30 flips a few dozen pixels of the row
        return int(np.count_nonzero(self.sig != other.sig)) <= max_changed_px


def read_cursor(frame: Frame, layout: MenuLayout) -> Cursor:
    rows, sel = detect_menu_rows(frame.image, layout)
    if not rows or sel is None:
        return Cursor(False)
    grey = cv2.cvtColor(crop(frame.image, rows[sel]), cv2.COLOR_BGR2GRAY)
    return Cursor(True, sel, len(rows), grey < 128)


@dataclass
class MenuNavigator:
    ctx: MacroContext
    open_key: Key = Key.INTERACTION_MENU
    root_title: str = "Interaction Menu"
    pause_menu: bool = False
    open_timeout_s: float = 3.0
    page_timeout_s: float = 3.0
    press_timeout_s: float = 0.6
    max_scroll_presses: int = 40
    select_attempts: int = 3
    #: True when the last activate() saw the game react to the final Enter press
    last_confirmed: bool = False

    # -- observation -----------------------------------------------------------------
    @property
    def layout(self) -> MenuLayout:
        lay = self.ctx.perception.layout
        return lay.pause_menu_list if self.pause_menu else lay.interaction_menu

    def observe(self, read_rows: bool = True) -> MenuObservation:
        return self.ctx.perception.read_menu(self.ctx.fresh_frame(), self.pause_menu, read_rows=read_rows)

    def cursor(self, frame: Frame | None = None) -> Cursor:
        return read_cursor(frame or self.ctx.fresh_frame(), self.layout)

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

    def _title(self, frame: Frame) -> MenuObservation:
        return self.ctx.perception.read_menu(frame, self.pause_menu, read_rows=False)

    # -- primitive presses -----------------------------------------------------------
    def step(self, key: Key) -> Cursor:
        """One Up/Down press that must move the highlight or scroll the list."""
        pre = self.cursor()
        if not pre.open:
            raise MacroError(Outcome.FAILED, "menu closed unexpectedly")

        def moved(f: Frame) -> Cursor | None:
            c = self.cursor(f)
            return c if c.open and not c.same_as(pre) else None

        return self.ctx.press_until(
            key,
            moved,
            unchanged=lambda f: self.cursor(f).same_as(pre),
            timeout_s=self.press_timeout_s,
            what=f"menu {key.value}",
        )

    def _press_open_key(self, want_open: bool) -> None:
        def reached(f: Frame) -> bool | None:
            return True if self.cursor(f).open == want_open else None

        self.ctx.press_until(
            self.open_key,
            reached,
            unchanged=lambda f: self.cursor(f).open != want_open,
            timeout_s=min(1.0, self.open_timeout_s),
            recheck_s=0.6,
            what="open menu" if want_open else "close menu",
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
            here = normalize_label(obs.title)

            def left_page(f: Frame, here: str = here) -> MenuObservation | None:
                o = self._title(f)
                return o if not o.open or normalize_label(o.title) != here else None

            def same_page(f: Frame, here: str = here) -> bool:
                o = self._title(f)
                return o.open and normalize_label(o.title) == here

            obs = self.ctx.press_until(
                Key.MENU_BACK,
                left_page,
                unchanged=same_page,
                timeout_s=self.press_timeout_s,
                retries=1,
                what="menu back",
            )
            backs += 1
        if not obs.open:
            self.ctx.log("open menu")
            self._press_open_key(want_open=True)
            obs = self.observe(read_rows=False)
        self._require_ocr(obs)
        if not self._is_root(obs):
            raise MacroError(Outcome.FAILED, f"menu opened on unexpected page {obs.title!r}")
        return obs

    def menu_rect(self) -> PixelRect:
        L = self.layout
        w, h = self.ctx.frame_size()
        top = L.title_y
        bottom = L.rows_top + L.max_rows * L.row_h
        return PixelRect(round(L.x * w), round(top * h), round(L.width * w), round((bottom - top) * h))

    def _steps(self, key: Key, n: int) -> None:
        for _ in range(n):
            self.ctx.check_cancel()
            self.step(key)

    def select(self, label: str) -> MenuObservation:
        """Move the highlight onto ``label`` (scrolling if needed); return verified obs."""
        presses = 0
        for _attempt in range(self.select_attempts):
            obs = self.observe(read_rows=True)
            self._require_ocr(obs)
            if not obs.open:
                raise MacroError(Outcome.FAILED, "menu closed unexpectedly")
            idx = fuzzy_index(obs.items, label)
            try:
                while idx is None:
                    # not on screen: move past the last visible row so the list scrolls
                    assert obs.selected is not None
                    step = len(obs.rows) - obs.selected
                    if presses + step > self.max_scroll_presses:
                        raise MacroError(Outcome.FAILED, f"menu item {label!r} not found (seen {obs.items})")
                    self._steps(Key.MENU_DOWN, step)
                    presses += step
                    obs = self.observe(read_rows=True)
                    idx = fuzzy_index(obs.items, label)
                assert obs.selected is not None
                delta = idx - obs.selected
                self._steps(Key.MENU_DOWN if delta > 0 else Key.MENU_UP, abs(delta))
                presses += abs(delta)
            except UnexpectedState as e:
                self.ctx.log(f"re-planning selection of {label!r}: {e.detail}")
                continue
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
        """Select ``label`` and press Enter, waiting for the game's visible reaction.

        Sub-page: the title must change (pressed again only if the page provably did
        not react).  Leaf: a reaction is looked for but cannot always be seen; Enter
        is repeated only for rows that show a quantity (which must change), never for
        rows where a lost press is indistinguishable from a silent success.
        ``last_confirmed`` records whether a reaction was seen.
        """
        before = self.select(label)
        pre = self.cursor()
        title = normalize_label(before.title)
        row_text = before.items[before.selected] if before.selected is not None else ""

        def reacted(f: Frame) -> tuple[str, MenuObservation] | None:
            c = self.cursor(f)
            if not c.open:
                return ("closed", MenuObservation(open=False))
            if not c.same_as(pre):
                o = self._title(f)
                if normalize_label(o.title) != title:
                    return ("page", o)
                if not expect_new_page:
                    return ("row", o)
            return None

        def untouched(f: Frame) -> bool:
            return self.cursor(f).same_as(pre)

        if expect_new_page:
            kind, obs = self.ctx.press_until(
                Key.MENU_ACCEPT,
                reacted,
                unchanged=untouched,
                timeout_s=self.press_timeout_s,
                recheck_s=self.page_timeout_s,
                retries=1,
                what=f"enter {label!r}",
            )
            if kind != "page":
                raise MacroError(Outcome.FAILED, f"{label!r} did not open a sub-page ({kind})")
            self.last_confirmed = True
            self.ctx.log(f"entered page {obs.title!r}")
            return obs

        repeatable = bool(_QUANTITY.search(row_text))
        try:
            self.ctx.press_until(
                Key.MENU_ACCEPT,
                reacted,
                unchanged=untouched if repeatable else None,
                timeout_s=self.press_timeout_s,
                recheck_s=1.0,
                retries=1,
                what=f"activate {label!r}",
            )
            self.last_confirmed = True
        except MacroError as e:
            if e.outcome is not Outcome.TIMEOUT or repeatable:
                raise
            self.last_confirmed = False
            self.ctx.log(f"activated {label!r}: no visible reaction (not repeated)")
        return before

    def close(self) -> None:
        if self.cursor().open:
            self._press_open_key(want_open=False)

    def run_path(self, path: list[str], close_after: bool = True) -> MacroResult:
        self.ensure_open_at_root()
        last: MenuObservation | None = None
        for i, label in enumerate(path):
            last = self.activate(label, expect_new_page=i < len(path) - 1)
        data: dict[str, Any] = {"path": path, "confirmed": self.last_confirmed}
        if last is not None and last.selected is not None and last.items:
            data["selected_row_text"] = last.items[last.selected]
        if close_after:
            self.close()
        detail = "menu path executed" + (
            "" if self.last_confirmed else " (final press not visibly confirmed)"
        )
        return MacroResult(Outcome.OK, detail, Verification.UNVERIFIED, data)


def interaction_menu_action(ctx: MacroContext, action: str, close_after: bool = True) -> MacroResult:
    paths = load_menu_paths()["interaction_menu"]
    path = paths["actions"].get(action)
    if path is None:
        return MacroResult(Outcome.FAILED, f"unknown interaction-menu action {action!r}")
    nav = MenuNavigator(ctx, root_title=paths["root_title"])
    return nav.run_path(list(path), close_after=close_after)
