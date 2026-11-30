import pytest

from gtao_agent.actuation.base import ActuationBlocked, GuardedActuator
from gtao_agent.actuation.dryrun import DryRunActuator
from gtao_agent.actuation.shaping import SlewLimiter, response_curve
from gtao_agent.actuation.types import Axis, Key
from gtao_agent.core.clock import FakeClock
from gtao_agent.safety.governor import SafetyGovernor


def make(max_hold=10.0):
    clk = FakeClock()
    gov = SafetyGovernor(clk)
    be = DryRunActuator(clk.monotonic)
    return clk, gov, be, GuardedActuator(be, gov, clk, max_hold_s=max_hold)


def test_tap_records_down_up():
    _, _, be, act = make()
    act.tap(Key.MENU_DOWN)
    assert [(e.kind, e.target) for e in be.events] == [("down", "menu_down"), ("up", "menu_down")]


def test_blocked_when_paused_but_release_allowed():
    _, gov, be, act = make()
    act.key_down(Key.MOVE_FORWARD)
    gov.pause()
    assert be.down == set()  # pause released everything
    with pytest.raises(ActuationBlocked):
        act.key_down(Key.MOVE_FORWARD)
    act.key_up(Key.MOVE_FORWARD)  # never raises


def test_estop_during_hold_aborts_and_releases():
    clk, gov, be, act = make()
    orig = clk.sleep
    calls = {"n": 0}

    def sleep(s):
        calls["n"] += 1
        if calls["n"] == 5:
            gov.trip_estop("test")
        orig(s)

    clk.sleep = sleep  # type: ignore[method-assign]
    with pytest.raises(ActuationBlocked):
        act.hold(Key.MOVE_FORWARD, 2.0)
    assert Key.MOVE_FORWARD not in be.down
    assert act.held_keys == frozenset()


def test_hold_longer_than_deadman_rejected_and_deadman_releases():
    clk, _, be, act = make(max_hold=1.0)
    with pytest.raises(ValueError):
        act.hold(Key.MOVE_FORWARD, 2.0)
    act.key_down(Key.SPRINT)
    clk.advance(1.5)
    assert act.enforce_deadman() == [Key.SPRINT]
    assert Key.SPRINT not in be.down


def test_axis_clamped():
    _, _, be, act = make()
    act.set_axis(Axis.LEFT_X, 3.0)
    act.set_axis(Axis.RIGHT_TRIGGER, -1.0)
    assert be.axes[Axis.LEFT_X] == 1.0 and be.axes[Axis.RIGHT_TRIGGER] == 0.0


def test_shaping_is_deterministic_and_bounded():
    assert response_curve(0.02) == 0.0
    assert response_curve(1.0) == pytest.approx(1.0)
    assert response_curve(-1.0) == pytest.approx(-1.0)
    assert 0 < response_curve(0.5) < 0.5
    lim = SlewLimiter(rate_per_s=2.0)
    assert lim.step(1.0, 0.1) == pytest.approx(0.2)
    assert lim.step(1.0, 10) == pytest.approx(1.0)
    assert response_curve(0.3) == response_curve(0.3)
