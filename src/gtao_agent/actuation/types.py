"""Backend-neutral input vocabulary."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum


class Key(StrEnum):
    """Logical game keys (default GTA V PC bindings noted for the scan-code backend)."""

    INTERACTION_MENU = "interaction_menu"  # M
    PHONE = "phone"  # Up arrow
    PAUSE = "pause"  # Esc
    MENU_UP = "menu_up"  # Up arrow
    MENU_DOWN = "menu_down"  # Down arrow
    MENU_LEFT = "menu_left"
    MENU_RIGHT = "menu_right"
    MENU_ACCEPT = "menu_accept"  # Enter
    MENU_BACK = "menu_back"  # Backspace
    TAB_LEFT = "tab_left"  # Q
    TAB_RIGHT = "tab_right"  # E
    MOVE_FORWARD = "move_forward"  # W
    MOVE_BACK = "move_back"  # S
    MOVE_LEFT = "move_left"  # A
    MOVE_RIGHT = "move_right"  # D
    SPRINT = "sprint"  # Left Shift
    JUMP = "jump"  # Space
    ENTER_VEHICLE = "enter_vehicle"  # F
    CONTEXT = "context"  # E
    CROUCH = "crouch"  # Left Ctrl
    # vehicle (default PC bindings)
    VEH_ACCEL = "veh_accel"  # W
    VEH_BRAKE = "veh_brake"  # S (brake / reverse)
    VEH_LEFT = "veh_left"  # A
    VEH_RIGHT = "veh_right"  # D
    # helicopter (default PC bindings)
    HELI_UP = "heli_up"  # W
    HELI_DOWN = "heli_down"  # S
    HELI_YAW_LEFT = "heli_yaw_left"  # A
    HELI_YAW_RIGHT = "heli_yaw_right"  # D
    HELI_PITCH_FWD = "heli_pitch_fwd"  # Numpad 8
    HELI_PITCH_BACK = "heli_pitch_back"  # Numpad 5
    HELI_ROLL_LEFT = "heli_roll_left"  # Numpad 4
    HELI_ROLL_RIGHT = "heli_roll_right"  # Numpad 6


class Axis(StrEnum):
    LEFT_X = "left_x"
    LEFT_Y = "left_y"
    RIGHT_X = "right_x"
    RIGHT_Y = "right_y"
    LEFT_TRIGGER = "left_trigger"
    RIGHT_TRIGGER = "right_trigger"


@dataclass(frozen=True)
class InputEvent:
    """Record of one primitive the backend executed (used by dry-run and logs)."""

    t: float
    kind: str  # "down" | "up" | "axis" | "release_all"
    target: str
    value: float = 0.0
