"""Session & network watchdog driven purely by perception over time.

Emits ``WatchdogEvent``s; it never acts on its own except through the policy the
runtime attaches (default: pause on stall/alert so a human can look).
"""

from __future__ import annotations

from dataclasses import dataclass

from gtao_agent.core.blackboard import Blackboard, NetworkHealth, SessionType
from gtao_agent.perception.engine import HudObservation


@dataclass(frozen=True)
class WatchdogEvent:
    t: float
    kind: str  # spinner_stalled | black_screen_stalled | afk_risk | hud_lost | recovered
    detail: str = ""


@dataclass
class WatchdogConfig:
    spinner_stall_s: float = 90.0
    black_stall_s: float = 240.0
    hud_lost_s: float = 30.0
    #: GTA Online kicks idle players after roughly 15 minutes; warn well before.
    afk_warn_s: float = 12 * 60.0


class SessionWatchdog:
    def __init__(self, bb: Blackboard, cfg: WatchdogConfig | None = None) -> None:
        self.bb = bb
        self.cfg = cfg or WatchdogConfig()
        self._spinner_since: float | None = None
        self._black_since: float | None = None
        self._hud_lost_since: float | None = None
        self._fired: set[str] = set()

    def _once(self, kind: str, t: float, detail: str, out: list[WatchdogEvent]) -> None:
        if kind not in self._fired:
            self._fired.add(kind)
            out.append(WatchdogEvent(t, kind, detail))

    def observe(self, obs: HudObservation, last_activity_t: float) -> list[WatchdogEvent]:
        t = obs.t
        events: list[WatchdogEvent] = []
        # spinner
        if obs.spinner:
            self._spinner_since = self._spinner_since if self._spinner_since is not None else t
        else:
            self._spinner_since = None
            self._fired.discard("spinner_stalled")
        # black screen (loading / transition / alert)
        if obs.black_screen:
            self._black_since = self._black_since if self._black_since is not None else t
        else:
            if self._black_since is not None and "black_screen_stalled" in self._fired:
                events.append(WatchdogEvent(t, "recovered", "black screen cleared"))
            self._black_since = None
            self._fired.discard("black_screen_stalled")
        # HUD
        if obs.hud_visible or obs.menu_open:
            self._hud_lost_since = None
            self._fired.discard("hud_lost")
        else:
            self._hud_lost_since = self._hud_lost_since if self._hud_lost_since is not None else t

        network = NetworkHealth.OK
        session_type: SessionType | None = None
        if self._spinner_since is not None:
            network = NetworkHealth.SPINNER
            if t - self._spinner_since >= self.cfg.spinner_stall_s:
                network = NetworkHealth.STALLED
                self._once("spinner_stalled", t, f"spinner for {t - self._spinner_since:.0f}s", events)
        if self._black_since is not None:
            session_type = SessionType.LOADING
            if t - self._black_since >= self.cfg.black_stall_s:
                network = NetworkHealth.STALLED
                self._once(
                    "black_screen_stalled", t, f"black screen for {t - self._black_since:.0f}s", events
                )
        if self._hud_lost_since is not None and t - self._hud_lost_since >= self.cfg.hud_lost_s:
            self._once("hud_lost", t, "HUD not visible", events)
        if t - last_activity_t >= self.cfg.afk_warn_s:
            self._once("afk_risk", t, f"no input for {t - last_activity_t:.0f}s", events)
        else:
            self._fired.discard("afk_risk")

        changes: dict[str, object] = {"network": network, "spinner_since": self._spinner_since}
        if session_type is not None:
            changes["type"] = session_type
        elif self.bb.snapshot().session.type == SessionType.LOADING:
            changes["type"] = SessionType.UNKNOWN
        self.bb.update("session", **changes)
        return events
