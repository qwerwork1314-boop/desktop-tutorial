from datetime import UTC, datetime, timedelta

import pytest

from gtao_agent.memory.db import Memory

T0 = datetime(2026, 5, 1, 12, 0, tzinfo=UTC)


def test_cooldowns(tmp_path):
    m = Memory(tmp_path / "m.sqlite3")
    nxt = m.start_cooldown("cayo_perico_solo", T0)
    assert nxt == T0 + timedelta(minutes=144)
    rows = m.cooldowns(T0 + timedelta(minutes=100))
    assert rows[0]["remaining_s"] == 44 * 60 and not rows[0]["ready"]
    assert m.cooldowns(T0 + timedelta(minutes=150))[0]["ready"]
    m.close()
    # persisted
    m2 = Memory(tmp_path / "m.sqlite3")
    assert m2.cooldowns(T0)[0]["activity_id"] == "cayo_perico_solo"


def test_attempts_summary():
    m = Memory()
    a = m.begin_attempt("cayo_perico", "finale", T0, {"approach": "drainage"})
    m.end_attempt(a, T0 + timedelta(minutes=20), "success", payout=1_200_000)
    b = m.begin_attempt("cayo_perico", "finale", T0 + timedelta(hours=3))
    m.end_attempt(
        b, T0 + timedelta(hours=3, minutes=5), "failed", failure_signature="stealth_blown:compound_gate"
    )
    m.begin_attempt("cayo_perico", "prep:plasma_cutter", T0 + timedelta(hours=4))  # running
    s = m.heist_summary("cayo_perico")
    assert s["attempts"] == 2 and s["successes"] == 1 and s["success_rate"] == 0.5
    assert s["avg_duration_s"] == 1200 and s["avg_payout"] == 1_200_000
    assert s["failure_signatures"] == {"stealth_blown:compound_gate": 1}
    with pytest.raises(ValueError):
        m.end_attempt(a, T0, "great")


def test_income_rate_counts_only_verified_by_default():
    m = Memory()
    m.record_income(T0, 900_000, "cayo_perico", verified=True)
    m.record_income(T0, 500_000, "estimate", verified=False)
    assert m.income_rate(T0 + timedelta(minutes=10), hours=3) == pytest.approx(300_000)
    assert m.income_rate(T0 + timedelta(minutes=10), hours=3, verified_only=False) == pytest.approx(
        1_400_000 / 3
    )


def test_properties_and_kv():
    m = Memory()
    m.set_property("Kosatka", "kosatka", {"sparrow": True})
    m.set_property("Kosatka", "kosatka", {"sparrow": False})
    assert m.properties() == [{"name": "Kosatka", "kind": "kosatka", "details": {"sparrow": False}}]
    m.kv_set("active_heist", {"id": "cayo_perico"})
    assert m.kv_get("active_heist") == {"id": "cayo_perico"}
    assert m.kv_get("missing", 5) == 5
