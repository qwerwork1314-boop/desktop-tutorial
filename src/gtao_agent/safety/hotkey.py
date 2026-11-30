"""Global E-Stop hotkey (Ctrl+Shift+Backspace).

Windows: ``RegisterHotKey`` on a dedicated thread with its own message loop.  This is
a documented, system-wide OS facility; it does not hook or read the game process.
Other platforms: no-op (the dashboard button and CLI still trip the E-Stop).
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable

from gtao_agent.status import Verification

log = logging.getLogger(__name__)

MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_BACK = 0x08
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HOTKEY_ID = 0xE570


class GlobalEStopHotkey:
    verification = Verification.UNVERIFIED  # needs a Windows desktop; see docs/LIMITATIONS.md

    def __init__(self, on_trigger: Callable[[], None]) -> None:
        self._on_trigger = on_trigger
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self.registered = threading.Event()
        self.failed = threading.Event()

    @property
    def supported(self) -> bool:
        return sys.platform == "win32"

    def start(self) -> bool:
        if not self.supported:
            log.warning("global hotkey unsupported on %s; use dashboard/CLI E-Stop", sys.platform)
            return False
        self._thread = threading.Thread(target=self._run, name="estop-hotkey", daemon=True)
        self._thread.start()
        self.registered.wait(timeout=2)
        return self.registered.is_set()

    def _run(self) -> None:  # pragma: no cover - Windows only
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        self._thread_id = kernel32.GetCurrentThreadId()
        if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_BACK):
            log.error("RegisterHotKey failed (another app may own Ctrl+Shift+Backspace)")
            self.failed.set()
            return
        self.registered.set()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    try:
                        self._on_trigger()
                    except Exception:
                        log.exception("estop hotkey handler failed")
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)

    def stop(self) -> None:  # pragma: no cover - Windows only
        if self.supported and self._thread_id is not None:
            import ctypes

            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)  # type: ignore[attr-defined]
