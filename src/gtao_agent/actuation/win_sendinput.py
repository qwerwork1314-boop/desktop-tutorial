"""Windows OS-level keyboard backend using ``SendInput`` with hardware scan codes.

Intended for local development and Story Mode.  Uses only the documented Win32
``SendInput`` API; it does not open, read or write the game process.
"""

from __future__ import annotations

import sys
import threading
from typing import Any

from gtao_agent.actuation.base import ActuatorBackend
from gtao_agent.actuation.types import Axis, Key
from gtao_agent.status import Verification

# Set-1 scan codes for the default GTA V PC bindings.  (extended, code)
SCAN_CODES: dict[Key, tuple[bool, int]] = {
    Key.INTERACTION_MENU: (False, 0x32),  # M
    Key.PHONE: (True, 0x48),  # Up arrow
    Key.PAUSE: (False, 0x01),  # Esc
    Key.MENU_UP: (True, 0x48),
    Key.MENU_DOWN: (True, 0x50),
    Key.MENU_LEFT: (True, 0x4B),
    Key.MENU_RIGHT: (True, 0x4D),
    Key.MENU_ACCEPT: (False, 0x1C),  # Enter
    Key.MENU_BACK: (False, 0x0E),  # Backspace
    Key.TAB_LEFT: (False, 0x10),  # Q
    Key.TAB_RIGHT: (False, 0x12),  # E
    Key.MOVE_FORWARD: (False, 0x11),  # W
    Key.MOVE_BACK: (False, 0x1F),  # S
    Key.MOVE_LEFT: (False, 0x1E),  # A
    Key.MOVE_RIGHT: (False, 0x20),  # D
    Key.SPRINT: (False, 0x2A),  # LShift
    Key.JUMP: (False, 0x39),  # Space
    Key.ENTER_VEHICLE: (False, 0x21),  # F
    Key.CONTEXT: (False, 0x12),  # E
    Key.CROUCH: (False, 0x1D),  # LCtrl
    Key.VEH_ACCEL: (False, 0x11),
    Key.VEH_BRAKE: (False, 0x1F),
    Key.VEH_LEFT: (False, 0x1E),
    Key.VEH_RIGHT: (False, 0x20),
    Key.HELI_UP: (False, 0x11),
    Key.HELI_DOWN: (False, 0x1F),
    Key.HELI_YAW_LEFT: (False, 0x1E),
    Key.HELI_YAW_RIGHT: (False, 0x20),
    Key.HELI_PITCH_FWD: (False, 0x48),  # numpad 8 (non-extended)
    Key.HELI_PITCH_BACK: (False, 0x4C),  # numpad 5
    Key.HELI_ROLL_LEFT: (False, 0x4B),  # numpad 4
    Key.HELI_ROLL_RIGHT: (False, 0x4D),  # numpad 6
}

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008


class WindowsSendInputActuator(ActuatorBackend):  # pragma: no cover - Windows only
    name = "win_sendinput"
    verification = Verification.UNVERIFIED
    supports_analog = False

    def __init__(self) -> None:
        if sys.platform != "win32":
            raise RuntimeError("WindowsSendInputActuator requires Windows")
        import ctypes
        from ctypes import wintypes

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [
                ("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [
                ("dx", wintypes.LONG),
                ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_size_t),
            ]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

        class INPUT(ctypes.Structure):
            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        self._ctypes: Any = ctypes
        self._INPUT: Any = INPUT
        self._KEYBDINPUT: Any = KEYBDINPUT
        self._send: Any = ctypes.windll.user32.SendInput  # type: ignore[attr-defined]
        self._down: set[Key] = set()
        self._lock: threading.Lock = threading.Lock()

    def _emit(self, key: Key, up: bool) -> None:
        extended, scan = SCAN_CODES[key]
        flags = (
            KEYEVENTF_SCANCODE | (KEYEVENTF_EXTENDEDKEY if extended else 0) | (KEYEVENTF_KEYUP if up else 0)
        )
        inp = self._INPUT(type=INPUT_KEYBOARD)
        inp.ki = self._KEYBDINPUT(0, scan, flags, 0, 0)
        sent = self._send(1, self._ctypes.byref(inp), self._ctypes.sizeof(inp))
        if sent != 1:
            raise OSError("SendInput was blocked (UIPI or another input filter)")

    def key_down(self, key: Key) -> None:
        with self._lock:
            self._emit(key, up=False)
            self._down.add(key)

    def key_up(self, key: Key) -> None:
        with self._lock:
            self._emit(key, up=True)
            self._down.discard(key)

    def set_axis(self, axis: Axis, value: float) -> None:
        raise NotImplementedError(
            "analog axes need a virtual gamepad backend (Phase 2); keyboard backend is digital only"
        )

    def release_all(self) -> None:
        with self._lock:
            for key in list(self._down):
                try:
                    self._emit(key, up=True)
                finally:
                    self._down.discard(key)
