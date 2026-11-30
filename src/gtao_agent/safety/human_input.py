"""Manual-takeover detection: notice *physical* human input and yield.

Uses ``pynput`` listeners (optional dependency).  On Windows, pynput >= 1.8 passes an
``injected`` flag; events our own backend injected are ignored, so the agent does not
mistake its own key presses for a human.  Without that flag we fall back to ignoring
events that occur within a short window after our own actuation.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from gtao_agent.status import Verification

log = logging.getLogger(__name__)


class HumanInputMonitor:
    verification = Verification.UNVERIFIED

    def __init__(
        self,
        on_human_input: Callable[[], None],
        last_injection_time: Callable[[], float],
        now: Callable[[], float],
        echo_window_s: float = 0.05,
        mouse_move_threshold_px: int = 8,
    ) -> None:
        self._on_human = on_human_input
        self._last_injection = last_injection_time
        self._now = now
        self._echo = echo_window_s
        self._threshold = mouse_move_threshold_px
        self._listeners: list[Any] = []
        self._last_xy: tuple[int, int] | None = None

    def classify(self, injected: bool | None) -> bool:
        """Return True when an event should count as human input."""
        if injected is True:
            return False
        return not (injected is None and self._now() - self._last_injection() < self._echo)

    def _event(self, *args: Any) -> None:
        injected = args[-1] if args and isinstance(args[-1], bool) else None
        if self.classify(injected):
            self._on_human()

    def _move(self, x: int, y: int, *args: Any) -> None:
        if self._last_xy is not None:
            dx, dy = abs(x - self._last_xy[0]), abs(y - self._last_xy[1])
            if max(dx, dy) < self._threshold:
                return
        self._last_xy = (x, y)
        self._event(*args)

    def start(self) -> bool:
        try:
            from pynput import keyboard, mouse
        except ImportError:
            log.warning("pynput not installed; manual-takeover detection disabled")
            return False
        k = keyboard.Listener(on_press=lambda *a: self._event(*a[1:]))
        m = mouse.Listener(on_move=self._move, on_click=lambda *a: self._event(*a[4:]))
        for lis in (k, m):
            lis.daemon = True
            lis.start()
            self._listeners.append(lis)
        return True

    def stop(self) -> None:
        for lis in self._listeners:
            lis.stop()
        self._listeners.clear()
