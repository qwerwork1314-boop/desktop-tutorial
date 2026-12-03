"""Continuous control output for vehicle controllers.

Controllers produce bounded commands per logical channel (steer, throttle, ...).
``ControlOutput`` maps them onto the backend:

* analog backends (virtual gamepad): sticks/triggers via ``set_axis``;
* digital backends (keyboard): first-order sigma-delta modulation onto a key pair, so
  the *average* key duty over a few ticks equals the commanded value.  This is
  deterministic (no randomisation) and keeps keyboard steering proportional.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum

from gtao_agent.actuation.base import GuardedActuator
from gtao_agent.actuation.types import Axis, Key


class Channel(StrEnum):
    STEER = "steer"  # -1 left .. +1 right
    THROTTLE = "throttle"  # 0..1
    BRAKE = "brake"  # 0..1 (also reverse when stopped, as in GTA)
    COLLECTIVE = "collective"  # -1 descend .. +1 climb
    YAW = "yaw"  # -1 left .. +1 right
    PITCH = "pitch"  # -1 nose up/back .. +1 nose down/forward
    ROLL = "roll"  # -1 left .. +1 right
    MOVE_X = "move_x"  # on foot: -1 strafe left .. +1 strafe right (camera frame)
    MOVE_Y = "move_y"  # on foot: -1 back .. +1 forward (camera frame)


@dataclass(frozen=True)
class ChannelMap:
    neg_key: Key | None
    pos_key: Key | None
    axis: Axis | None = None  # analog target; None => always PWM keys
    axis_sign: float = 1.0
    #: for triggers, which trigger carries the negative half (e.g. LT for descend)
    neg_axis: Axis | None = None


DRIVING_MAP: dict[Channel, ChannelMap] = {
    Channel.STEER: ChannelMap(Key.VEH_LEFT, Key.VEH_RIGHT, Axis.LEFT_X),
    Channel.THROTTLE: ChannelMap(None, Key.VEH_ACCEL, Axis.RIGHT_TRIGGER),
    Channel.BRAKE: ChannelMap(None, Key.VEH_BRAKE, Axis.LEFT_TRIGGER),
}

HELI_MAP: dict[Channel, ChannelMap] = {
    Channel.COLLECTIVE: ChannelMap(
        Key.HELI_DOWN, Key.HELI_UP, Axis.RIGHT_TRIGGER, neg_axis=Axis.LEFT_TRIGGER
    ),
    Channel.YAW: ChannelMap(Key.HELI_YAW_LEFT, Key.HELI_YAW_RIGHT, None),  # bumpers are digital on a pad too
    Channel.PITCH: ChannelMap(
        Key.HELI_PITCH_BACK, Key.HELI_PITCH_FWD, Axis.LEFT_Y
    ),  # stick up = nose forward
    Channel.ROLL: ChannelMap(Key.HELI_ROLL_LEFT, Key.HELI_ROLL_RIGHT, Axis.LEFT_X),
}


#: on foot the character moves relative to the camera, so a heading-up radar bearing
#: maps directly onto forward/strafe without turning the camera (keyboard: WASD)
FOOT_MAP: dict[Channel, ChannelMap] = {
    Channel.MOVE_X: ChannelMap(Key.MOVE_LEFT, Key.MOVE_RIGHT, Axis.LEFT_X),
    Channel.MOVE_Y: ChannelMap(Key.MOVE_BACK, Key.MOVE_FORWARD, Axis.LEFT_Y),
}


@dataclass
class SigmaDelta:
    """Turns a value in [-1, 1] into a {-1, 0, +1} pulse train with matching mean."""

    acc: float = 0.0

    def step(self, value: float) -> int:
        value = max(-1.0, min(1.0, value))
        self.acc += value
        out = 1 if self.acc >= 0.5 else -1 if self.acc <= -0.5 else 0
        self.acc -= out
        return out


@dataclass
class ControlOutput:
    act: GuardedActuator
    mapping: dict[Channel, ChannelMap]
    _mods: dict[Channel, SigmaDelta] = field(default_factory=dict)
    last: dict[Channel, float] = field(default_factory=dict)

    @property
    def analog(self) -> bool:
        return bool(getattr(self.act.backend, "supports_analog", False))

    def apply(self, commands: dict[Channel, float]) -> None:
        for ch, value in commands.items():
            m = self.mapping[ch]
            self.last[ch] = value
            if self.analog and m.axis is not None:
                self._apply_axis(m, value)
            else:
                self._apply_keys(ch, m, value)

    def _apply_axis(self, m: ChannelMap, value: float) -> None:
        assert m.axis is not None
        if m.neg_axis is not None:  # split onto two triggers
            self.act.set_axis(m.axis, max(0.0, value))
            self.act.set_axis(m.neg_axis, max(0.0, -value))
        else:
            self.act.set_axis(m.axis, value * m.axis_sign)

    def _apply_keys(self, ch: Channel, m: ChannelMap, value: float) -> None:
        pulse = self._mods.setdefault(ch, SigmaDelta()).step(value)
        want_pos, want_neg = pulse > 0, pulse < 0
        held = self.act.held_keys
        for key, want in ((m.pos_key, want_pos), (m.neg_key, want_neg)):
            if key is None:
                continue
            if want and key not in held:
                self.act.key_down(key)
            elif not want and key in held:
                self.act.key_up(key)

    def neutral(self) -> None:
        """Release every channel (keys up, axes centred)."""
        for m in self.mapping.values():
            for key in (m.pos_key, m.neg_key):
                if key is not None and key in self.act.held_keys:
                    self.act.key_up(key)
            if self.analog:
                for axis in (m.axis, m.neg_axis):
                    if axis is not None:
                        self.act.set_axis(axis, 0.0)
        self._mods.clear()
