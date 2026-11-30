import pytest

from gtao_agent.actuation.base import GuardedActuator
from gtao_agent.actuation.control import DRIVING_MAP, HELI_MAP, Channel, ControlOutput, SigmaDelta
from gtao_agent.actuation.dryrun import DryRunActuator
from gtao_agent.actuation.types import Axis, Key
from gtao_agent.core.clock import FakeClock
from gtao_agent.safety.governor import SafetyGovernor


def out(analog: bool, mapping=DRIVING_MAP):  # type: ignore[no-untyped-def]
    clk = FakeClock()
    be = DryRunActuator(clk.monotonic, analog=analog)
    gov = SafetyGovernor(clk)
    return be, gov, ControlOutput(GuardedActuator(be, gov, clk), mapping)


@pytest.mark.parametrize("value", [-1.0, -0.6, -0.25, 0.0, 0.1, 0.33, 0.8, 1.0])
def test_sigma_delta_mean_matches_command(value):
    sd = SigmaDelta()
    pulses = [sd.step(value) for _ in range(300)]
    assert sum(pulses) / len(pulses) == pytest.approx(value, abs=0.01)
    assert set(pulses) <= {-1, 0, 1}


def test_analog_mapping_sets_axes():
    be, _, o = out(analog=True)
    o.apply({Channel.STEER: -0.4, Channel.THROTTLE: 0.7, Channel.BRAKE: 0.0})
    assert be.axes[Axis.LEFT_X] == pytest.approx(-0.4)
    assert be.axes[Axis.RIGHT_TRIGGER] == pytest.approx(0.7)
    assert not be.down


def test_collective_splits_onto_triggers_and_yaw_stays_digital():
    be, _, o = out(analog=True, mapping=HELI_MAP)
    o.apply({Channel.COLLECTIVE: -0.5, Channel.YAW: 1.0, Channel.PITCH: 0.3, Channel.ROLL: 0.0})
    assert be.axes[Axis.LEFT_TRIGGER] == pytest.approx(0.5) and be.axes[Axis.RIGHT_TRIGGER] == 0.0
    assert be.axes[Axis.LEFT_Y] == pytest.approx(0.3)
    assert Key.HELI_YAW_RIGHT in be.down


def test_digital_pwm_duty_and_neutral():
    be, _, o = out(analog=False)
    on = 0
    for _ in range(100):
        o.apply({Channel.STEER: 0.3, Channel.THROTTLE: 1.0, Channel.BRAKE: 0.0})
        on += Key.VEH_RIGHT in be.down
        assert Key.VEH_LEFT not in be.down and Key.VEH_ACCEL in be.down
    assert on == pytest.approx(30, abs=2)
    o.neutral()
    assert not be.down


def test_paused_governor_blocks_control():
    from gtao_agent.actuation.base import ActuationBlocked

    _, gov, o = out(analog=True)
    gov.pause()
    with pytest.raises(ActuationBlocked):
        o.apply({Channel.THROTTLE: 1.0})
    o.neutral()  # releasing is always allowed
