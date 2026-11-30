import sys

from gtao_agent.core.blackboard import Blackboard
from gtao_agent.core.clock import FakeClock
from gtao_agent.safety.focus import FocusWatchdog, StaticFocusProvider
from gtao_agent.safety.governor import PAUSE_FOCUS, PAUSE_USER, SafetyGovernor
from gtao_agent.safety.hotkey import GlobalEStopHotkey
from gtao_agent.safety.human_input import HumanInputMonitor


def make():
    clk = FakeClock()
    bb = Blackboard(clk.monotonic)
    return clk, bb, SafetyGovernor(clk, bb, takeover_hold_s=5.0)


def test_estop_is_latched_and_releases_inputs():
    clk, bb, gov = make()
    released, notified = [], []
    gov.on_release_all(lambda: released.append(1))
    gov.on_estop(notified.append)
    assert gov.permit().allowed
    gov.trip_estop("test")
    gov.trip_estop("again")
    assert not gov.permit().allowed and gov.permit().reason.startswith("estop")
    assert released == [1, 1] and notified == ["test"]
    assert bb.snapshot().safety.estopped
    gov.resume(None)  # resume does NOT clear an estop
    assert not gov.permit().allowed
    gov.reset_estop()
    assert gov.permit().allowed


def test_pause_reasons_are_a_set():
    _, _, gov = make()
    gov.pause(PAUSE_USER)
    gov.pause("watchdog")
    gov.resume(PAUSE_USER)
    assert not gov.permit().allowed
    gov.resume("watchdog")
    assert gov.permit().allowed


def test_focus_loss_pauses_and_requires_manual_resume_by_default():
    _, bb, gov = make()
    gov.set_focus(True)
    assert gov.permit().allowed
    gov.set_focus(False)
    assert gov.permit().reason == f"paused:{PAUSE_FOCUS}"
    gov.set_focus(True)
    assert not gov.permit().allowed  # human must confirm
    gov.resume(PAUSE_FOCUS)
    assert gov.permit().allowed
    assert bb.snapshot().safety.focus_ok is True


def test_focus_auto_resume_option():
    clk, bb, _ = make()
    gov = SafetyGovernor(clk, bb, auto_resume_on_focus=True)
    gov.set_focus(False)
    gov.set_focus(True)
    assert gov.permit().allowed


def test_manual_takeover_yields_for_hold_window():
    clk, _, gov = make()
    released = []
    gov.on_release_all(lambda: released.append(1))
    gov.notify_human_input()
    assert gov.permit().reason == "manual_takeover"
    clk.advance(3)
    gov.notify_human_input()  # extends the window, no second release
    clk.advance(4)
    assert not gov.permit().allowed
    clk.advance(1.5)
    assert gov.permit().allowed
    assert released == [1]


def test_focus_watchdog_matches_title():
    _, _, gov = make()
    prov = StaticFocusProvider("Grand Theft Auto V")
    fw = FocusWatchdog(prov, gov)
    assert fw.check_once()
    prov.title = "Discord"
    assert not fw.check_once()
    assert PAUSE_FOCUS in gov.pause_reasons
    prov.title = None
    assert not fw.check_once()


def test_human_input_classification_ignores_own_injections():
    t = {"now": 100.0, "inj": 99.99}
    mon = HumanInputMonitor(lambda: None, lambda: t["inj"], lambda: t["now"], echo_window_s=0.05)
    assert mon.classify(injected=True) is False
    assert mon.classify(injected=False) is True
    assert mon.classify(injected=None) is False  # within echo window
    t["now"] = 101.0
    assert mon.classify(injected=None) is True


def test_hotkey_reports_unsupported_off_windows():
    hk = GlobalEStopHotkey(lambda: None)
    if sys.platform != "win32":
        assert hk.start() is False
