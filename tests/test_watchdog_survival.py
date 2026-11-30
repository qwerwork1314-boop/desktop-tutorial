from gtao_agent.core.blackboard import Blackboard, NetworkHealth, PlayerState, SessionType
from gtao_agent.core.clock import FakeClock
from gtao_agent.macros.survival import SurvivalConfig, SurvivalPolicy, parse_quantity
from gtao_agent.perception.engine import HudObservation
from gtao_agent.perception.watchdog import SessionWatchdog, WatchdogConfig


def obs(t, *, hud=True, spinner=False, black=False):
    return HudObservation(t, 0, 1.0 if hud else None, 0.0, 0, spinner, None, black, False, None, 1.0)


def test_spinner_stall_fires_once_then_resets():
    bb = Blackboard(FakeClock().monotonic)
    wd = SessionWatchdog(bb, WatchdogConfig(spinner_stall_s=10))
    assert wd.observe(obs(0, spinner=True), 0) == []
    assert bb.snapshot().session.network is NetworkHealth.SPINNER
    ev = wd.observe(obs(11, spinner=True), 11)
    assert [e.kind for e in ev] == ["spinner_stalled"]
    assert bb.snapshot().session.network is NetworkHealth.STALLED
    assert wd.observe(obs(12, spinner=True), 12) == []
    wd.observe(obs(13), 13)
    assert bb.snapshot().session.network is NetworkHealth.OK


def test_black_screen_loading_and_recovery():
    bb = Blackboard(FakeClock().monotonic)
    wd = SessionWatchdog(bb, WatchdogConfig(black_stall_s=20, hud_lost_s=1000))
    wd.observe(obs(0, hud=False, black=True), 0)
    assert bb.snapshot().session.type is SessionType.LOADING
    assert [e.kind for e in wd.observe(obs(25, hud=False, black=True), 25)] == ["black_screen_stalled"]
    assert [e.kind for e in wd.observe(obs(26), 26)] == ["recovered"]
    assert bb.snapshot().session.type is SessionType.UNKNOWN


def test_afk_and_hud_lost_warnings():
    bb = Blackboard(FakeClock().monotonic)
    wd = SessionWatchdog(bb, WatchdogConfig(afk_warn_s=600, hud_lost_s=30))
    assert wd.observe(obs(599), 0) == []
    assert [e.kind for e in wd.observe(obs(601), 0)] == ["afk_risk"]
    wd.observe(obs(602, hud=False), 602)
    assert [e.kind for e in wd.observe(obs(640, hud=False), 640)] == ["hud_lost"]


def p(**kw):
    base = dict(health=1.0, armor=1.0, perception_confidence=1.0)
    base.update(kw)
    return PlayerState(**base)


def test_survival_policy_thresholds_and_rate_limits():
    pol = SurvivalPolicy(SurvivalConfig(cooldown_s=3, max_actions_per_min=2))
    assert pol.decide(p(), 0, busy=False) is None
    assert pol.decide(p(health=0.3), 0, busy=True) is None
    assert pol.decide(p(health=0.3, perception_confidence=0.2), 0, busy=False) is None
    assert pol.decide(p(health=0.3), 0, busy=False) == "eat_snack"
    pol.record(0)
    assert pol.decide(p(health=0.3), 1, busy=False) is None  # cooldown
    assert pol.decide(p(armor=0.1), 4, busy=False) == "equip_armor"
    pol.record(4)
    assert pol.decide(p(health=0.3), 10, busy=False) is None  # 2 per minute cap
    assert pol.decide(p(health=0.3), 61, busy=False) == "eat_snack"
    assert pol.decide(p(health=0.3, snacks=0, armor=1.0), 70, busy=False) is None


def test_survival_disabled_and_wanted_block():
    assert SurvivalPolicy(SurvivalConfig(enabled=False)).decide(p(health=0.1), 0, False) is None
    pol = SurvivalPolicy(SurvivalConfig(block_when_wanted_at_least=3))
    assert pol.decide(p(health=0.1, wanted_level=4), 0, False) is None


def test_parse_quantity():
    assert parse_quantity("EgoChaser 12/30") == 12
    assert parse_quantity("EgoChaser") is None
