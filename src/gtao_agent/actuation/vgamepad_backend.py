"""Virtual Xbox 360 gamepad backend via the ``vgamepad`` package (ViGEmBus driver).

Provides true analog sticks/triggers for driving and flight.  Windows only; requires
the ViGEmBus driver that ``vgamepad`` installs.  UNVERIFIED: not run in CI.
"""

from __future__ import annotations

import threading
from typing import Any

from gtao_agent.actuation.base import ActuatorBackend
from gtao_agent.actuation.types import Axis, Key
from gtao_agent.status import Verification

#: logical key -> XUSB button name (vgamepad.XUSB_BUTTON.<name>)
BUTTONS: dict[Key, str] = {
    Key.MENU_ACCEPT: "XUSB_GAMEPAD_A",
    Key.MENU_BACK: "XUSB_GAMEPAD_B",
    Key.MENU_UP: "XUSB_GAMEPAD_DPAD_UP",
    Key.MENU_DOWN: "XUSB_GAMEPAD_DPAD_DOWN",
    Key.MENU_LEFT: "XUSB_GAMEPAD_DPAD_LEFT",
    Key.MENU_RIGHT: "XUSB_GAMEPAD_DPAD_RIGHT",
    Key.PAUSE: "XUSB_GAMEPAD_START",
    Key.INTERACTION_MENU: "XUSB_GAMEPAD_BACK",  # hold Back/View opens the Interaction Menu on pad
    Key.ENTER_VEHICLE: "XUSB_GAMEPAD_Y",
    Key.HELI_YAW_LEFT: "XUSB_GAMEPAD_LEFT_SHOULDER",
    Key.HELI_YAW_RIGHT: "XUSB_GAMEPAD_RIGHT_SHOULDER",
    Key.JUMP: "XUSB_GAMEPAD_X",
}


class VGamepadActuator(ActuatorBackend):  # pragma: no cover - Windows + driver only
    name = "vgamepad"
    verification = Verification.UNVERIFIED
    supports_analog = True

    def __init__(self) -> None:
        try:
            import vgamepad
        except ImportError as e:
            raise RuntimeError("pip install vgamepad (installs the ViGEmBus driver)") from e
        self._vg: Any = vgamepad
        self._pad: Any = vgamepad.VX360Gamepad()
        self._lock = threading.Lock()
        self._sticks = {Axis.LEFT_X: 0.0, Axis.LEFT_Y: 0.0, Axis.RIGHT_X: 0.0, Axis.RIGHT_Y: 0.0}
        self._down: set[Key] = set()

    def _button(self, key: Key) -> Any:
        name = BUTTONS.get(key)
        if name is None:
            raise KeyError(f"{key} has no gamepad mapping; use the keyboard backend for it")
        return getattr(self._vg.XUSB_BUTTON, name)

    def key_down(self, key: Key) -> None:
        with self._lock:
            self._pad.press_button(button=self._button(key))
            self._pad.update()
            self._down.add(key)

    def key_up(self, key: Key) -> None:
        with self._lock:
            self._pad.release_button(button=self._button(key))
            self._pad.update()
            self._down.discard(key)

    def set_axis(self, axis: Axis, value: float) -> None:
        with self._lock:
            if axis is Axis.LEFT_TRIGGER:
                self._pad.left_trigger_float(value_float=value)
            elif axis is Axis.RIGHT_TRIGGER:
                self._pad.right_trigger_float(value_float=value)
            else:
                self._sticks[axis] = value
                s = self._sticks
                self._pad.left_joystick_float(x_value_float=s[Axis.LEFT_X], y_value_float=s[Axis.LEFT_Y])
                self._pad.right_joystick_float(x_value_float=s[Axis.RIGHT_X], y_value_float=s[Axis.RIGHT_Y])
            self._pad.update()

    def release_all(self) -> None:
        with self._lock:
            self._pad.reset()
            self._pad.update()
            self._down.clear()
            self._sticks = dict.fromkeys(self._sticks, 0.0)
