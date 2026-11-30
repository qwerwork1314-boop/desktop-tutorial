"""SQLite operational & episodic memory.

Phase 1 covers: owned properties, cooldown ledger, attempt history, income ledger,
and a key/value store.  All timestamps are UTC ISO-8601 strings.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS properties (
    name TEXT PRIMARY KEY,
    kind TEXT NOT NULL,             -- kosatka | arcade | agency | facility | auto_shop | salvage_yard | vehicle | other
    details TEXT NOT NULL DEFAULT '{}'
);
CREATE TABLE IF NOT EXISTS cooldowns (
    activity_id TEXT PRIMARY KEY,   -- e.g. cayo_perico, cluckin_bell
    next_available_utc TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'computed'  -- computed | observed | manual
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    heist_id TEXT NOT NULL,
    phase TEXT NOT NULL,            -- intel | prep:<name> | finale | activity
    started_utc TEXT NOT NULL,
    ended_utc TEXT,
    outcome TEXT,                   -- success | failed | aborted | running
    payout INTEGER,
    failure_signature TEXT,
    config TEXT NOT NULL DEFAULT '{}',
    notes TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS attempts_heist ON attempts(heist_id, started_utc);
CREATE TABLE IF NOT EXISTS income (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_utc TEXT NOT NULL,
    amount INTEGER NOT NULL,
    source TEXT NOT NULL,
    verified INTEGER NOT NULL DEFAULT 0   -- 1 only when read from the game screen
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

#: Default real-time cooldowns (minutes).  Configurable; Rockstar changes these.
DEFAULT_COOLDOWNS_MIN: dict[str, float] = {
    "cayo_perico_solo": 144.0,
    "cayo_perico_coop": 48.0,
    "cluckin_bell": 0.0,
}


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def _parse(s: str) -> datetime:
    return datetime.fromisoformat(s)


@dataclass(frozen=True)
class Attempt:
    id: int
    heist_id: str
    phase: str
    started_utc: str
    ended_utc: str | None
    outcome: str | None
    payout: int | None
    failure_signature: str | None
    config: dict[str, Any]
    notes: str


class Memory:
    def __init__(self, path: Path | str = ":memory:") -> None:
        self._conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            if str(path) != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.executescript(SCHEMA)
            self._conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
            )

    def close(self) -> None:
        self._conn.close()

    def _exec(self, sql: str, args: tuple[Any, ...] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self._conn.execute(sql, args)

    # -- properties ----------------------------------------------------------------
    def set_property(self, name: str, kind: str, details: dict[str, Any] | None = None) -> None:
        self._exec(
            "INSERT INTO properties(name, kind, details) VALUES (?,?,?) "
            "ON CONFLICT(name) DO UPDATE SET kind=excluded.kind, details=excluded.details",
            (name, kind, json.dumps(details or {})),
        )

    def properties(self) -> list[dict[str, Any]]:
        rows = self._exec("SELECT name, kind, details FROM properties ORDER BY kind, name").fetchall()
        return [{"name": r["name"], "kind": r["kind"], "details": json.loads(r["details"])} for r in rows]

    # -- cooldowns ---------------------------------------------------------------------
    def set_cooldown(self, activity_id: str, next_available: datetime, source: str = "computed") -> None:
        self._exec(
            "INSERT INTO cooldowns(activity_id, next_available_utc, source) VALUES (?,?,?) "
            "ON CONFLICT(activity_id) DO UPDATE SET next_available_utc=excluded.next_available_utc, source=excluded.source",
            (activity_id, _iso(next_available), source),
        )

    def start_cooldown(self, activity_id: str, now: datetime, minutes: float | None = None) -> datetime:
        mins = DEFAULT_COOLDOWNS_MIN.get(activity_id, 0.0) if minutes is None else minutes
        nxt = now + timedelta(minutes=mins)
        self.set_cooldown(activity_id, nxt)
        return nxt

    def cooldowns(self, now: datetime) -> list[dict[str, Any]]:
        rows = self._exec("SELECT * FROM cooldowns ORDER BY activity_id").fetchall()
        out = []
        for r in rows:
            nxt = _parse(r["next_available_utc"])
            remaining = max(0.0, (nxt - now).total_seconds())
            out.append(
                {
                    "activity_id": r["activity_id"],
                    "next_available_utc": r["next_available_utc"],
                    "remaining_s": round(remaining),
                    "ready": remaining <= 0,
                    "source": r["source"],
                }
            )
        return out

    # -- attempts -------------------------------------------------------------------------
    def begin_attempt(
        self, heist_id: str, phase: str, now: datetime, config: dict[str, Any] | None = None
    ) -> int:
        cur = self._exec(
            "INSERT INTO attempts(heist_id, phase, started_utc, outcome, config) VALUES (?,?,?, 'running', ?)",
            (heist_id, phase, _iso(now), json.dumps(config or {})),
        )
        return int(cur.lastrowid or 0)

    def end_attempt(
        self,
        attempt_id: int,
        now: datetime,
        outcome: str,
        payout: int | None = None,
        failure_signature: str | None = None,
        notes: str = "",
    ) -> None:
        if outcome not in ("success", "failed", "aborted"):
            raise ValueError("outcome must be success|failed|aborted")
        self._exec(
            "UPDATE attempts SET ended_utc=?, outcome=?, payout=?, failure_signature=?, notes=? WHERE id=?",
            (_iso(now), outcome, payout, failure_signature, notes, attempt_id),
        )

    def attempts(self, heist_id: str, limit: int = 50) -> list[Attempt]:
        rows = self._exec(
            "SELECT * FROM attempts WHERE heist_id=? ORDER BY id DESC LIMIT ?", (heist_id, limit)
        ).fetchall()
        return [
            Attempt(
                r["id"],
                r["heist_id"],
                r["phase"],
                r["started_utc"],
                r["ended_utc"],
                r["outcome"],
                r["payout"],
                r["failure_signature"],
                json.loads(r["config"]),
                r["notes"],
            )
            for r in rows
        ]

    def heist_summary(self, heist_id: str) -> dict[str, Any]:
        atts = self.attempts(heist_id, limit=500)
        done = [a for a in atts if a.outcome in ("success", "failed", "aborted") and a.ended_utc]
        succ = [a for a in done if a.outcome == "success"]
        durations = [
            (_parse(a.ended_utc) - _parse(a.started_utc)).total_seconds() for a in succ if a.ended_utc
        ]
        payouts = [a.payout for a in succ if a.payout is not None]
        sigs: dict[str, int] = {}
        for a in done:
            if a.failure_signature:
                sigs[a.failure_signature] = sigs.get(a.failure_signature, 0) + 1
        return {
            "heist_id": heist_id,
            "attempts": len(done),
            "successes": len(succ),
            "success_rate": round(len(succ) / len(done), 3) if done else None,
            "avg_duration_s": round(sum(durations) / len(durations)) if durations else None,
            "avg_payout": round(sum(payouts) / len(payouts)) if payouts else None,
            "failure_signatures": dict(sorted(sigs.items(), key=lambda kv: -kv[1])),
            "recent": [a.__dict__ for a in atts[:10]],
        }

    # -- income -----------------------------------------------------------------------------
    def record_income(self, now: datetime, amount: int, source: str, verified: bool) -> None:
        self._exec(
            "INSERT INTO income(ts_utc, amount, source, verified) VALUES (?,?,?,?)",
            (_iso(now), amount, source, 1 if verified else 0),
        )

    def income_rate(self, now: datetime, hours: float = 3.0, verified_only: bool = True) -> float:
        since = _iso(now - timedelta(hours=hours))
        q = "SELECT COALESCE(SUM(amount),0) AS s FROM income WHERE ts_utc >= ?"
        if verified_only:
            q += " AND verified = 1"
        total = int(self._exec(q, (since,)).fetchone()["s"])
        return total / hours

    # -- kv -----------------------------------------------------------------------------------
    def kv_set(self, key: str, value: Any) -> None:
        self._exec(
            "INSERT INTO kv(key, value) VALUES (?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )

    def kv_get(self, key: str, default: Any = None) -> Any:
        row = self._exec("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default
