"""SafetyGovernor - single authority deciding whether actuation is allowed.

Rules (checked on *every* actuation call by GuardedActuator):

* **E-Stop** is latched.  Once tripped, nothing actuates until ``reset_estop`` is
  called explicitly by a human (dashboard button / CLI).  Tripping releases every
  held input immediately via the registered release callbacks.
* **Pause** is a set of reasons (``user``, ``focus_lost``, ...).  Actuation is allowed
  only when the set is empty.
* **Focus loss** adds the ``focus_lost`` reason.  By default it is *not* removed
  automatically when focus returns (``auto_resume_on_focus`` = False) so a human must
  confirm before the agent resumes.
* **Manual takeover**: any human input reported via ``notify_human_input`` blocks
  actuation for ``takeover_hold_s`` seconds after the *last* human input.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from gtao_agent.core.blackboard import Blackboard
from gtao_agent.core.clock import Clock

log = logging.getLogger(__name__)

PAUSE_USER = "user"
PAUSE_FOCUS = "focus_lost"


@dataclass(frozen=True)
class Permit:
    allowed: bool
    reason: str = ""


class SafetyGovernor:
    def __init__(
        self,
        clock: Clock,
        blackboard: Blackboard | None = None,
        takeover_hold_s: float = 5.0,
        auto_resume_on_focus: bool = False,
    ) -> None:
        self._clock = clock
        self._bb = blackboard
        self._lock = threading.RLock()
        self._estopped = False
        self._estop_reason = ""
        self._pause_reasons: set[str] = set()
        self._focus_ok: bool | None = None
        self._takeover_until: float | None = None
        self._release_callbacks: list[Callable[[], None]] = []
        self._estop_listeners: list[Callable[[str], None]] = []
        self.takeover_hold_s = takeover_hold_s
        self.auto_resume_on_focus = auto_resume_on_focus

    # -- registration -----------------------------------------------------------
    def on_release_all(self, cb: Callable[[], None]) -> None:
        with self._lock:
            self._release_callbacks.append(cb)

    def on_estop(self, cb: Callable[[str], None]) -> None:
        with self._lock:
            self._estop_listeners.append(cb)

    # -- state changes ------------------------------------------------------------
    def trip_estop(self, reason: str) -> None:
        with self._lock:
            first = not self._estopped
            self._estopped = True
            self._estop_reason = reason or "unspecified"
            callbacks = list(self._release_callbacks)
            listeners = list(self._estop_listeners)
        log.critical("E-STOP tripped: %s", reason)
        self._release(callbacks)
        if first:
            for listener in listeners:
                try:
                    listener(reason)
                except Exception:
                    log.exception("estop listener failed")
        self._publish()

    def reset_estop(self) -> None:
        with self._lock:
            self._estopped = False
            self._estop_reason = ""
        log.warning("E-STOP reset by operator")
        self._publish()

    def pause(self, reason: str = PAUSE_USER) -> None:
        with self._lock:
            self._pause_reasons.add(reason)
            callbacks = list(self._release_callbacks)
        self._release(callbacks)
        self._publish()

    def resume(self, reason: str | None = None) -> None:
        """Remove one pause reason, or all of them when ``reason`` is None."""
        with self._lock:
            if reason is None:
                self._pause_reasons.clear()
            else:
                self._pause_reasons.discard(reason)
        self._publish()

    def set_focus(self, focused: bool) -> None:
        with self._lock:
            changed = focused != self._focus_ok
            self._focus_ok = focused
        if not changed:
            return
        if not focused:
            self.pause(PAUSE_FOCUS)
        elif self.auto_resume_on_focus:
            self.resume(PAUSE_FOCUS)
        else:
            self._publish()

    def notify_human_input(self) -> None:
        with self._lock:
            was_active = self._takeover_active_locked()
            self._takeover_until = self._clock.monotonic() + self.takeover_hold_s
            callbacks = list(self._release_callbacks)
        if not was_active:
            log.info("manual takeover detected; yielding for %.1fs", self.takeover_hold_s)
            self._release(callbacks)
        self._publish()

    # -- queries --------------------------------------------------------------------
    def _takeover_active_locked(self) -> bool:
        return self._takeover_until is not None and self._clock.monotonic() < self._takeover_until

    def permit(self) -> Permit:
        with self._lock:
            if self._estopped:
                return Permit(False, f"estop:{self._estop_reason}")
            if self._pause_reasons:
                return Permit(False, "paused:" + ",".join(sorted(self._pause_reasons)))
            if self._takeover_active_locked():
                return Permit(False, "manual_takeover")
            return Permit(True)

    @property
    def estopped(self) -> bool:
        with self._lock:
            return self._estopped

    @property
    def pause_reasons(self) -> frozenset[str]:
        with self._lock:
            return frozenset(self._pause_reasons)

    # -- internals --------------------------------------------------------------------
    @staticmethod
    def _release(callbacks: list[Callable[[], None]]) -> None:
        for cb in callbacks:
            try:
                cb()
            except Exception:
                log.exception("release_all callback failed")

    def _publish(self) -> None:
        if self._bb is None:
            return
        with self._lock:
            fields = dict(
                estopped=self._estopped,
                estop_reason=self._estop_reason,
                paused=bool(self._pause_reasons),
                pause_reasons=tuple(sorted(self._pause_reasons)),
                focus_ok=self._focus_ok,
                manual_takeover_until=self._takeover_until if self._takeover_active_locked() else None,
            )
        self._bb.update("safety", **fields)
