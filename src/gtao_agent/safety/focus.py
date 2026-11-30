"""Focus-loss watchdog.

Polls a ``FocusProvider`` and reports into the SafetyGovernor.  The Windows provider
uses ``GetForegroundWindow`` + ``GetWindowTextW`` via ctypes (read-only OS query; it
never touches the game process).
"""

from __future__ import annotations

import logging
import sys
import threading
from typing import Any, Protocol

from gtao_agent.safety.governor import SafetyGovernor
from gtao_agent.status import Verification

log = logging.getLogger(__name__)


class FocusProvider(Protocol):
    def foreground_title(self) -> str | None: ...


class StaticFocusProvider:
    """For dry-run / tests: returns a settable title."""

    def __init__(self, title: str | None = "Grand Theft Auto V") -> None:
        self.title = title

    def foreground_title(self) -> str | None:
        return self.title


class WindowsFocusProvider:
    verification = Verification.UNVERIFIED  # not runnable in Linux CI

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("WindowsFocusProvider requires Windows")
        import ctypes

        self._user32: Any = ctypes.windll.user32  # type: ignore[attr-defined]
        self._ctypes: Any = ctypes

    def foreground_title(self) -> str | None:
        hwnd = self._user32.GetForegroundWindow()
        if not hwnd:
            return None
        length = self._user32.GetWindowTextLengthW(hwnd)
        buf = self._ctypes.create_unicode_buffer(length + 1)
        self._user32.GetWindowTextW(hwnd, buf, length + 1)
        return str(buf.value)


class FocusWatchdog:
    def __init__(
        self,
        provider: FocusProvider,
        governor: SafetyGovernor,
        window_title_substrings: tuple[str, ...] = ("Grand Theft Auto V",),
        allow_titles: tuple[str, ...] = (),
    ) -> None:
        self._provider = provider
        self._governor = governor
        self._needles = tuple(s.lower() for s in window_title_substrings)
        self._allow = tuple(s.lower() for s in allow_titles)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def check_once(self) -> bool:
        title = (self._provider.foreground_title() or "").lower()
        ok = any(n in title for n in self._needles) or any(a and a in title for a in self._allow)
        self._governor.set_focus(ok)
        return ok

    def start(self, interval_s: float = 0.1) -> None:
        def run() -> None:
            while not self._stop.wait(interval_s):
                try:
                    self.check_once()
                except Exception:
                    log.exception("focus check failed; treating as focus loss")
                    self._governor.set_focus(False)

        self._thread = threading.Thread(target=run, name="focus-watchdog", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1)
