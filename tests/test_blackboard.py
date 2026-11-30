import threading

import pytest

from gtao_agent.core.blackboard import Blackboard, SessionType
from gtao_agent.core.clock import FakeClock


def test_update_snapshot_version_and_timestamp():
    clk = FakeClock()
    bb = Blackboard(clk.monotonic)
    s0 = bb.snapshot()
    clk.advance(5)
    bb.update("session", type=SessionType.INVITE_ONLY)
    s1 = bb.snapshot()
    assert s0.session.type is SessionType.UNKNOWN  # old snapshot is immutable
    assert s1.session.type is SessionType.INVITE_ONLY
    assert s1.version == s0.version + 1
    assert s1.session.updated_at == clk.monotonic()
    assert bb.is_fresh("session", 1.0)
    clk.advance(2)
    assert not bb.is_fresh("session", 1.0)


def test_unknown_section_and_field():
    bb = Blackboard(FakeClock().monotonic)
    with pytest.raises(KeyError):
        bb.update("nope", x=1)
    with pytest.raises(TypeError):
        bb.update("player", not_a_field=1)


def test_listeners_and_faulty_listener_isolated():
    bb = Blackboard(FakeClock().monotonic)
    seen = []
    bb.subscribe(lambda s: 1 / 0)
    unsub = bb.subscribe(lambda s: seen.append(s.version))
    bb.update("player", health=0.5)
    unsub()
    bb.update("player", health=0.4)
    assert seen == [1]


def test_concurrent_writers_do_not_lose_updates():
    bb = Blackboard(FakeClock().monotonic)

    def writer():
        for _ in range(200):
            bb.update("controller", skill_status="x")

    threads = [threading.Thread(target=writer) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert bb.snapshot().version == 1600
