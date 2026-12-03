"""Screen-reactive heist workflow: mission start -> setups -> finale -> results.

The runner is a loop, not a script.  Every iteration it

1. **observes** the screen (:class:`MissionPerception`),
2. **selects a stage** from what is on screen *and* the persisted progress,
3. runs that stage with its own timeout, and
4. **persists** progress before and after anything that cannot be repeated.

Stages (entry condition -> success condition, timeout, recovery):

================  ===================================  ==================================  ===========================
stage             entry (observed)                     success (observed)                  timeout -> recovery
================  ===================================  ==================================  ===========================
wait_transition   LOADING / CUTSCENE / TITLE_CARD      any other screen                    ``transition_timeout_s`` -> handoff
await_start       freemode HUD, no objective, no blip  a mission blip, lobby or objective  ``await_start_timeout_s`` -> handoff
travel_to_start   freemode HUD, blip visible           LOBBY appears                       drive timeout; retries -> handoff
launch            LOBBY with a known mission title     screen leaves the lobby             press retries -> handoff
objectives        GAMEPLAY with an objective line      the objective line changes          per-objective attempts -> handoff
results           MISSION PASSED                       PASSED screen dismissed             press retries -> handoff
failure           MISSION FAILED                       restart/quit option accepted        restarts exhausted -> quit + handoff
unknown           UNKNOWN                              a known screen                      ``unknown_grace_s`` -> handoff
================  ===================================  ==================================  ===========================

Key presses and elapsed time are never taken as progress: a stage only counts as done
when the screen shows the success condition.  A press that is not idempotent (accepting
a lobby, entering a vehicle) is pressed again only when the screen proves the first
press was lost (``MacroContext.press_until`` with an ``unchanged`` predicate).

Resume safety: completed missions, ``launched``, ``passed_seen`` and the recorded payout
are persisted (``missions.progress``) so a restarted runner never launches a finished
mission again, never re-presses a lobby it already left, and never records income twice.

Anything the agent cannot do (unknown objective, minigame without a solver, combat
without a verified Invite-Only session or without lock-on) is handed to the human: the
safety governor is paused with reason ``heist_handoff`` and the run stops (or waits for
the human to press Resume when ``handoff_wait_s`` > 0).

Verification: SYNTHETIC (``sim.mission_sim``).  Every screen layout, keyword and the
assumed mission flow are UNVERIFIED in the real game.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from gtao_agent.actuation.base import ActuationBlocked
from gtao_agent.actuation.control import DRIVING_MAP, Channel, ControlOutput
from gtao_agent.actuation.types import Key
from gtao_agent.capture.base import Frame
from gtao_agent.core.blackboard import SessionType
from gtao_agent.macros.base import MacroContext, MacroError, MacroResult, Outcome, UnexpectedState, run_macro
from gtao_agent.memory.db import Memory
from gtao_agent.missions.definition import HeistDef, MissionDef, Mode
from gtao_agent.missions.objectives import Action, ObjectiveRule, classify_objective
from gtao_agent.missions.progress import HeistProgress, load_progress, save_progress
from gtao_agent.perception.menu import normalize_label
from gtao_agent.perception.minimap import find_objective_blip
from gtao_agent.perception.mission import MissionPerception, MissionScreen, ScreenKind, contains_any
from gtao_agent.status import Verification

HANDOFF_PAUSE = "heist_handoff"


class HandoffRequired(MacroError):
    """The agent cannot make observable progress; a human has to take over."""

    def __init__(self, reason: str, /, **data: Any) -> None:
        super().__init__(Outcome.FAILED, f"handoff: {reason}")
        self.reason = reason
        self.data = data


@dataclass
class RunnerConfig:
    unknown_grace_s: float = 20.0
    transition_timeout_s: float = 180.0
    await_start_timeout_s: float = 600.0
    travel_timeout_s: float = 300.0
    travel_retries: int = 2
    lobby_wait_s: float = 8.0  # after arriving at the start blip, the lobby must open within this
    objective_attempts: int = 3
    progress_wait_s: float = 6.0  # after a skill, wait this long for the objective to change
    wait_objective_s: float = 180.0  # "wait for ..." objectives
    hold_throttle_s: float = 120.0
    interact_prompt_s: float = 3.0
    payout_wait_s: float = 3.0
    fail_menu_wait_s: float = 10.0
    quick_restarts: int = 2  # per mission, then a full restart
    full_restarts: int = 1  # per mission, then quit and hand off
    handoff_wait_s: float = 0.0  # > 0: wait for the human to resume instead of returning
    preflight_invite_only: bool = True
    drive_preset: str = "balanced"
    flight_preset: str = "balanced"
    max_iterations: int = 5000


@dataclass
class StageTimer:
    stage: str = ""
    since: float = 0.0
    key: tuple[str, ...] = ()


@dataclass
class RunStats:
    stages: list[tuple[float, str]] = field(default_factory=list)
    skills: list[dict[str, Any]] = field(default_factory=list)
    observations: int = 0


class HeistRunner:
    def __init__(
        self,
        ctx: MacroContext,
        memory: Memory,
        heist: HeistDef,
        cfg: RunnerConfig | None = None,
        *,
        now_utc: Callable[[], datetime] | None = None,
        on_event: Callable[[str, str, dict[str, Any]], None] | None = None,
        request_human: Callable[[str], None] | None = None,
        rules: tuple[ObjectiveRule, ...] | None = None,
        skills: dict[str, Callable[..., MacroResult]] | None = None,
    ) -> None:
        self.ctx = ctx
        self.memory = memory
        self.heist = heist
        self.cfg = cfg or RunnerConfig()
        self.now_utc = now_utc or ctx.clock.utcnow
        self._on_event = on_event
        self._request_human = request_human
        self.rules = rules
        self.mp = MissionPerception(ctx.perception.layout, ctx.perception.ocr, mission_titles=heist.titles)
        self.progress: HeistProgress = HeistProgress(heist.id)
        self.mode: Mode = heist.freemode_mode
        self.timer = StageTimer()
        self.stats = RunStats()
        self._objective_attempts: dict[tuple[str, str], int] = {}
        self._mission_t0: float | None = None
        self._travel_attempts = 0
        self._recheck_launch = False  # set after a handoff: re-derive ``launched`` from the screen
        self._skills = skills or {}
        self._frame: Frame | None = None
        self._last_travel: MacroResult | None = None

    # -- plumbing --------------------------------------------------------------------------
    def emit(self, kind: str, detail: str = "", /, **data: Any) -> None:
        self.ctx.log(f"[heist] {kind}: {detail}")
        if self._on_event is not None:
            self._on_event(f"heist:{kind}", detail, data)

    def save(self) -> None:
        save_progress(self.memory, self.progress, self.now_utc().isoformat(timespec="seconds"))

    def observe(self, frame: Frame | None = None) -> MissionScreen:
        self.stats.observations += 1
        self._frame = frame or self.ctx.fresh_frame()
        return self.mp.read(self._frame)

    def _blip_visible(self) -> bool:
        """Objective/mission blip on the radar of the last observed frame."""
        img = (self._frame or self.ctx.fresh_frame()).image
        return find_objective_blip(img, self.ctx.perception.layout) is not None

    def wait_for(
        self, probe: Callable[[MissionScreen], bool], timeout_s: float, *, passive: bool = True
    ) -> MissionScreen | None:
        """Poll the screen until ``probe`` holds; None on timeout.  Passive waits stop
        promptly on pause / E-Stop / focus loss (``require_permit``)."""
        deadline = self.ctx.clock.monotonic() + timeout_s
        while True:
            if passive:
                self.ctx.require_permit()
            else:
                self.ctx.check_cancel()
            s = self.observe()
            if probe(s):
                return s
            if self.ctx.clock.monotonic() >= deadline:
                return None
            self.ctx.clock.sleep(self.ctx.poll_s * 4)

    def _skill(self, name: str, fn: Callable[[], MacroResult]) -> MacroResult:
        t0 = self.ctx.clock.monotonic()
        res = fn()
        self.stats.skills.append(
            {
                "skill": name,
                "outcome": res.outcome.value,
                "skill_detail": res.detail,
                "s": round(self.ctx.clock.monotonic() - t0, 1),
            }
        )
        if res.outcome is Outcome.CANCELLED:
            raise MacroError(Outcome.CANCELLED, f"cancelled during {name}")
        if res.outcome is Outcome.BLOCKED:
            raise ActuationBlocked(res.detail.removeprefix("actuation blocked: "))
        return res

    # -- entry point -------------------------------------------------------------------------
    def run(self, resume: bool = True) -> MacroResult:
        return run_macro(self.ctx, f"heist:{self.heist.id}", lambda: self._body(resume))

    def _body(self, resume: bool) -> MacroResult:
        existing = load_progress(self.memory, self.heist.id) if resume else None
        if existing is not None and not existing.done:
            self.progress = existing
            # a human had control: whatever they did, "the mission is still running"
            # must be seen on screen again before it is trusted
            self._recheck_launch = existing.handoff is not None
            self.progress.handoff = None
            self.emit(
                "resume", f"completed={existing.completed} current={existing.current}", run_id=existing.run_id
            )
            if existing.session_verified:
                # the session was verified by this agent earlier in this run; it cannot
                # be re-verified mid-mission (UNVERIFIED that it is unchanged)
                self.ctx.blackboard.update("session", type=SessionType.INVITE_ONLY)
        else:
            self.progress = HeistProgress(self.heist.id)
            self.emit("start", self.heist.name, run_id=self.progress.run_id)
        if self.progress.current is not None:
            self.mode = self.heist.mission_start_mode
        self.save()
        try:
            for _ in range(self.cfg.max_iterations):
                if self._all_done():
                    return self._finished()
                screen = self.observe()
                if self._recheck_launch:
                    self._recheck_launched(screen)
                self._reconcile(screen)
                if self._all_done():
                    return self._finished()
                if self._needs_preflight(screen):
                    self._preflight()
                    continue
                stage = self.select_stage(screen)
                self._enter(stage, screen)
                try:
                    try:
                        getattr(self, f"stage_{stage}")(screen)
                    except HandoffRequired:
                        raise
                    except MacroError as e:
                        if e.outcome not in (Outcome.FAILED, Outcome.TIMEOUT):
                            raise  # cancelled: stop now, progress is saved below
                        # a press that never took effect, a capture that stopped, ...:
                        # the human is told (and the governor paused) like any handoff
                        raise HandoffRequired(f"{stage}: {e.detail}", error=type(e).__name__) from e
                except HandoffRequired as h:
                    if not self._handoff(h):
                        return MacroResult(
                            Outcome.FAILED,
                            h.detail,
                            Verification.UNVERIFIED,
                            self._data() | {"handoff": self.progress.handoff},
                        )
            raise MacroError(Outcome.FAILED, "iteration limit reached without finishing")
        finally:
            self.save()

    def _all_done(self) -> bool:
        return all(m.id in self.progress.completed for m in self.heist.missions)

    def _finished(self) -> MacroResult:
        self.progress.done = True
        self.progress.stage = "done"
        self.save()
        self.emit("done", self.heist.name, payouts=self.progress.payouts)
        # a run on simulated frames is a simulator pass, never an in-game result
        synthetic = self.ctx.frames.verification is Verification.SYNTHETIC_VERIFIED
        return MacroResult(
            Outcome.OK,
            f"{self.heist.name}: all {len(self.heist.missions)} missions passed",
            Verification.SYNTHETIC_VERIFIED if synthetic else Verification.UNVERIFIED,
            self._data() | {"source": self.ctx.frames.name},
        )

    def _data(self) -> dict[str, Any]:
        p = self.progress
        return {
            "heist_id": p.heist_id,
            "run_id": p.run_id,
            "completed": list(p.completed),
            "inferred": list(p.inferred),
            "current": p.current,
            "payouts": dict(p.payouts),
            "restarts": dict(p.restarts),
            "objectives": len(p.objective_log),
            "observations": self.stats.observations,
            "stages": self.stats.stages[-50:],
            "skills": self.stats.skills[-50:],
        }

    # -- stage selection -----------------------------------------------------------------------
    def select_stage(self, s: MissionScreen) -> str:
        k = s.kind
        if k in (ScreenKind.LOADING, ScreenKind.CUTSCENE, ScreenKind.TITLE_CARD):
            return "wait_transition"
        if k is ScreenKind.FAILED:
            return "failure"
        if k is ScreenKind.PASSED:
            return "results"
        if k is ScreenKind.LOBBY:
            return "launch"
        if k in (ScreenKind.GAMEPLAY, ScreenKind.PHONE):
            if s.objective:
                return "objectives"  # calls during a mission do not stop the objective
            if k is ScreenKind.PHONE:
                return "await_start"
            if self.progress.current is not None and self.progress.launched:
                # in a mission between objectives (the line can blink out): wait it out
                return "wait_transition"
            return "travel_to_start" if self._blip_visible() else "await_start"
        return "unknown"

    def _enter(self, stage: str, s: MissionScreen) -> None:
        now = self.ctx.clock.monotonic()
        if stage != self.timer.stage:
            self.timer = StageTimer(stage, now, s.state_key)
            self.stats.stages.append((round(now, 1), stage))
            self.progress.stage = stage
            self.save()
            self.emit("stage", stage, screen=s.summary())
        elif s.state_key != self.timer.key:
            self.timer.key = s.state_key  # observable change inside the stage: restart its timer
            self.timer.since = now

    def _stage_elapsed(self) -> float:
        return self.ctx.clock.monotonic() - self.timer.since

    # -- reconciliation (resume safety) -------------------------------------------------------
    def _reconcile(self, s: MissionScreen) -> None:
        """Finish book-keeping that an interruption may have cut short."""
        p = self.progress
        if p.current is not None and p.passed_seen and s.kind is not ScreenKind.PASSED:
            # the PASSED screen was seen (and its payout persisted) but the run stopped
            # before marking the mission complete: complete it now, without re-recording
            self._complete_mission(p.current)
        if s.kind is ScreenKind.TITLE_CARD or s.objective:
            if p.current is None:
                m = self._identify(s) or self._next_mission()
                if m is not None:
                    p.current = m.id
                    self.emit("mission_inferred", m.title, from_screen=s.summary())
            if p.current is not None and not p.launched:
                # the lobby press went through before the run stopped (or the human launched it)
                p.launched = True
                self._begin_attempt(p.current)
                self.mode = self.heist.mission_start_mode
                self.save()
        if s.kind is ScreenKind.TITLE_CARD and p.current is not None:
            m = self.heist.by_title(s.shard)
            if m is not None and m.id != p.current and m.id not in p.completed:
                self._credit_earlier(m, f"title card {s.shard!r}")
                self.emit("mission_corrected", f"{p.current} -> {m.id}")
                p.current = m.id
                self.save()

    def _credit_earlier(self, m: MissionDef, evidence: str) -> None:
        """A later mission is on offer, so every earlier one must already be finished.

        This happens when the human completed a mission (e.g. after a handoff) while the
        agent was stopped.  Those missions are marked completed *without* a payout (it
        was never seen) and listed in ``progress.inferred``.  Relies on the missions
        unlocking strictly in the definition's order (UNVERIFIED); if the order were
        wrong, the earlier mission's lobby later triggers an "already completed" handoff
        rather than a wrong action.
        """
        p = self.progress
        order = [x.id for x in self.heist.missions]
        if m.id not in order:
            return
        for mid in order[: order.index(m.id)]:
            if mid in p.completed:
                continue
            if mid == p.current and p.attempt_id is not None:
                self.memory.end_attempt(
                    p.attempt_id, self.now_utc(), "success", notes=f"inferred complete: {evidence}"
                )
                p.attempt_id = None
            p.completed.append(mid)
            p.inferred.append(mid)
            if mid == p.current:
                p.current, p.launched, p.passed_seen, p.payout_recorded = None, False, False, False
            self.emit("mission_inferred_complete", mid, evidence=evidence, completed=list(p.completed))
        self.save()

    def _recheck_launched(self, s: MissionScreen) -> None:
        """After a handoff, re-derive ``launched`` from the first decisive screen.

        The human may have finished (or quit) the mission while the agent was stopped.
        Free-roam with no objective line then means "not in a mission": clearing
        ``launched`` lets the runner travel to the next start blip instead of waiting
        out ``transition_timeout_s``.  An objective line or a title card sets it again
        (``_reconcile``); a lobby, results or failure screen is handled by its stage.
        """
        if s.kind not in (
            ScreenKind.GAMEPLAY,
            ScreenKind.PHONE,
            ScreenKind.LOBBY,
            ScreenKind.PASSED,
            ScreenKind.FAILED,
            ScreenKind.TITLE_CARD,
        ):
            return  # loading / cutscene / unknown: decide on a later frame
        self._recheck_launch = False
        p = self.progress
        if p.launched and s.kind in (ScreenKind.GAMEPLAY, ScreenKind.PHONE) and not s.objective:
            p.launched = False
            self.save()
            self.emit("launch_unconfirmed", p.current or "", screen=s.summary())

    def _identify(self, s: MissionScreen) -> MissionDef | None:
        for text in (s.shard_sub, s.shard, s.menu_title):
            if text:
                m = self.heist.by_title(text)
                if m is not None:
                    return m
        return None

    def _next_mission(self) -> MissionDef | None:
        for m in self.heist.missions:
            if m.id not in self.progress.completed:
                return m
        return None

    def _begin_attempt(self, mission_id: str) -> None:
        if self.progress.attempt_id is not None:
            # still open: the previous attempt ended off-screen (e.g. the human quit it)
            self.memory.end_attempt(
                self.progress.attempt_id, self.now_utc(), "aborted", notes="superseded by a new attempt"
            )
        m = self.heist.mission(mission_id)
        phase = "finale" if m.kind == "finale" else f"prep:{m.id}"
        self.progress.attempt_id = self.memory.begin_attempt(
            self.heist.id, phase, self.now_utc(), {"run_id": self.progress.run_id, "mission": m.id}
        )
        self._mission_t0 = self.ctx.clock.monotonic()

    def _complete_mission(self, mission_id: str) -> None:
        p = self.progress
        self._record_payout(mission_id)
        if mission_id not in p.completed:
            p.completed.append(mission_id)
        p.current = None
        p.launched = False
        p.passed_seen = False
        p.payout_recorded = False
        p.attempt_id = None
        self._mission_t0 = None
        self.mode = self.heist.freemode_mode
        self._travel_attempts = 0
        self.save()
        self.emit("mission_complete", mission_id, completed=list(p.completed))

    def _record_payout(self, mission_id: str) -> None:
        p = self.progress
        if p.payout_recorded:
            return
        payout = p.payouts.get(mission_id)
        if p.attempt_id is not None:
            self.memory.end_attempt(p.attempt_id, self.now_utc(), "success", payout=payout)
        if payout:
            self.memory.record_income(self.now_utc(), payout, f"{self.heist.id}:{mission_id}", verified=True)
        p.payout_recorded = True
        self.save()

    # -- handoff ----------------------------------------------------------------------------------
    def _handoff(self, h: HandoffRequired) -> bool:
        """Persist and announce; return True if the human resumed and the run continues."""
        p = self.progress
        p.handoff = {"reason": h.reason, "stage": self.timer.stage, "mission": p.current} | h.data
        self.save()
        self.emit("handoff", h.reason, **p.handoff)
        if self._request_human is not None:
            self._request_human(h.reason)
        if self.cfg.handoff_wait_s <= 0:
            return False
        before = self.observe().state_key
        deadline = self.ctx.clock.monotonic() + self.cfg.handoff_wait_s
        while self.ctx.clock.monotonic() < deadline:
            self.ctx.check_cancel()  # never require_permit here: we are waiting for it
            if self.ctx.actuator.permit().allowed and self.observe().state_key != before:
                p.handoff = None
                self._objective_attempts.clear()
                self._recheck_launch = True
                self.timer = StageTimer()
                self.save()
                self.emit("handoff_resumed", h.reason)
                return True
            self.ctx.clock.sleep(0.5)
        return False

    # -- stages ---------------------------------------------------------------------------------------
    def stage_wait_transition(self, s: MissionScreen) -> None:
        remaining = self.cfg.transition_timeout_s - self._stage_elapsed()
        if remaining <= 0:
            raise HandoffRequired(
                f"stuck on a {s.kind.value} screen for {self.cfg.transition_timeout_s:.0f}s"
            )
        key = s.state_key
        self.wait_for(lambda n: n.state_key != key, min(remaining, 5.0))

    def stage_unknown(self, s: MissionScreen) -> None:
        if self._stage_elapsed() >= self.cfg.unknown_grace_s:
            raise HandoffRequired("unrecognized screen", screen=s.summary(), notes=list(s.notes))
        self.wait_for(
            lambda n: n.kind is not ScreenKind.UNKNOWN, self.cfg.unknown_grace_s - self._stage_elapsed()
        )

    def _needs_preflight(self, s: MissionScreen) -> bool:
        p = self.progress
        return (
            not p.preflight_done and p.current is None and s.kind is ScreenKind.GAMEPLAY and not s.objective
        )

    def stage_await_start(self, s: MissionScreen) -> None:
        if self._stage_elapsed() >= self.cfg.await_start_timeout_s:
            nxt = self._next_mission()
            raise HandoffRequired(
                "no mission start appeared; start the next mission manually",
                next_mission=None if nxt is None else nxt.title,
            )
        if s.kind is ScreenKind.PHONE:
            self.emit("phone", s.phone)
        key = s.state_key
        self.wait_for(
            lambda n: n.state_key != key or self._blip_visible(),
            min(10.0, self.cfg.await_start_timeout_s - self._stage_elapsed()),
        )

    def _preflight(self) -> None:
        p = self.progress
        if self.cfg.preflight_invite_only:
            from gtao_agent.macros.session import ensure_invite_only_session

            res = self._skill("ensure_invite_only_session", lambda: ensure_invite_only_session(self.ctx))
            if not res.ok:
                raise HandoffRequired(f"could not verify an Invite-Only session: {res.detail}")
            p.session_verified = True
        p.preflight_done = True
        self.save()

    def stage_travel_to_start(self, s: MissionScreen) -> None:
        if self._travel_attempts > self.cfg.travel_retries:
            last = self._last_travel
            reason = (
                f"could not reach the mission start: {last.detail}"
                if last is not None and not last.ok
                else "reached the mission blip but no lobby opened"
            )
            raise HandoffRequired(reason, attempts=self._travel_attempts)
        self._travel_attempts += 1
        res = self._last_travel = self._travel(self.heist.freemode_mode, self.cfg.travel_timeout_s)
        if not res.ok:
            self.emit("travel_failed", res.detail, attempt=self._travel_attempts)
            return
        lobby = self.wait_for(
            lambda n: n.kind is not ScreenKind.GAMEPLAY or bool(n.objective), self.cfg.lobby_wait_s
        )
        if lobby is None:
            self.emit("no_lobby", "arrived but no lobby; retrying", attempt=self._travel_attempts)

    def stage_launch(self, s: MissionScreen) -> None:
        p = self.progress
        m = self.heist.by_title(s.menu_title)
        if m is None:
            raise HandoffRequired(f"lobby for an unknown job {s.menu_title!r}")
        if m.id in p.completed:
            self._back_out_of_lobby(s)
            raise HandoffRequired(f"{m.title} is already completed; not launching it again", mission=m.id)
        self._credit_earlier(m, f"lobby for {m.title!r}")
        if p.current != m.id:
            p.current, p.launched, p.passed_seen, p.payout_recorded = m.id, False, False, False
            self.save()
        start_row = next(
            (i for i, r in enumerate(s.menu_rows) if contains_any(r, self.mp.vocab.lobby_start)), None
        )
        if start_row is None:
            raise HandoffRequired(f"no start option in the {m.title} lobby", rows=list(s.menu_rows))
        self._select_row(s, start_row)
        title = normalize_label(s.menu_title)

        def left_lobby(f: Frame) -> MissionScreen | None:
            n = self.observe(f)
            return n if n.kind is not ScreenKind.LOBBY else None

        def still_on_start(f: Frame) -> bool:
            n = self.observe(f)
            return (
                n.kind is ScreenKind.LOBBY
                and normalize_label(n.menu_title) == title
                and n.menu_selected == start_row
            )

        self.ctx.press_until(
            Key.MENU_ACCEPT,
            left_lobby,
            unchanged=still_on_start,
            timeout_s=2.0,
            recheck_s=3.0,
            retries=2,
            what=f"start {m.title}",
        )
        p.launched = True
        p.passed_seen = False
        p.payout_recorded = False
        self._begin_attempt(m.id)
        self.mode = self.heist.mission_start_mode
        self.save()
        self.emit("launched", m.title, attempt_id=p.attempt_id)

    def _back_out_of_lobby(self, s: MissionScreen) -> None:
        title = normalize_label(s.menu_title)
        try:
            self.ctx.press_until(
                Key.MENU_BACK,
                lambda f: True if self.observe(f).kind is not ScreenKind.LOBBY else None,
                unchanged=lambda f: normalize_label(self.observe(f).menu_title) == title,
                timeout_s=2.0,
                recheck_s=2.0,
                what="leave lobby",
            )
        except MacroError as e:
            self.emit("lobby_back_failed", e.detail)

    def _select_row(self, s: MissionScreen, target: int) -> MissionScreen:
        """Move a job menu's cursor to ``target`` one verified step at a time."""
        cur = s
        for _ in range(2 * max(1, len(s.menu_rows)) + 2):
            if cur.menu_selected == target:
                return cur
            if cur.menu_selected is None:
                raise HandoffRequired("menu cursor not visible", rows=list(cur.menu_rows))
            key = Key.MENU_DOWN if cur.menu_selected < target else Key.MENU_UP
            before = cur.menu_selected
            kind = cur.kind

            def moved(f: Frame, before: int = before, kind: ScreenKind = kind) -> MissionScreen | None:
                n = self.observe(f)
                return (
                    n
                    if n.kind is kind and n.menu_selected is not None and n.menu_selected != before
                    else None
                )

            def same(f: Frame, before: int = before, kind: ScreenKind = kind) -> bool:
                n = self.observe(f)
                return n.kind is kind and n.menu_selected == before

            cur = self.ctx.press_until(key, moved, unchanged=same, what=f"menu {key.value}")
        raise HandoffRequired(f"could not select menu row {target}", rows=list(s.menu_rows))

    # -- objectives ---------------------------------------------------------------------------------------
    def stage_objectives(self, s: MissionScreen) -> None:
        p = self.progress
        mission = self.heist.mission(p.current) if p.current else None
        elapsed = None if self._mission_t0 is None else self.ctx.clock.monotonic() - self._mission_t0
        if mission is not None and elapsed is not None and elapsed > mission.timeout_s:
            raise HandoffRequired(f"{mission.title} exceeded {mission.timeout_s:.0f}s")
        if s.altimeter:
            self.mode = "aircraft"
        plan = classify_objective(s.objective, self.mode, self.rules)
        akey = (p.current or "?", normalize_label(s.objective))
        n = self._objective_attempts.get(akey, 0)
        if n >= self.cfg.objective_attempts:
            raise HandoffRequired(
                f"objective not progressing after {n} attempts: {s.objective!r}", action=plan.action.value
            )
        self._objective_attempts[akey] = n + 1
        if plan.action in (Action.MINIGAME, Action.HANDOFF):
            raise HandoffRequired(
                f"{plan.note or plan.action.value}: {s.objective!r}", action=plan.action.value
            )
        t0 = self.ctx.clock.monotonic()
        res = self._act(plan.action, s)
        after = self._progressed(s)
        progressed = after is not None
        if after is not None and (after.kind is not s.kind or normalize_label(after.objective) != akey[1]):
            self._objective_attempts.pop(akey, None)  # done: the same line may come back later
        elif not res.ok and plan.action in (Action.DRIVE, Action.WALK) and _no_closer(res):
            self._maybe_flip_mode(res)
        entry = {
            "mission": p.current,
            "objective": s.objective,
            "action": plan.action.value,
            "rule": plan.rule_id,
            "mode": self.mode,
            "attempt": n + 1,
            "outcome": res.outcome.value,
            "skill_detail": res.detail,
            "progressed": progressed,
            "s": round(self.ctx.clock.monotonic() - t0, 1),
        }
        p.objective_log.append(entry)
        self.save()
        self.emit("objective", s.objective, **entry)
        if res.data.get("handoff"):
            raise HandoffRequired(res.detail, action=plan.action.value)

    def _progressed(self, before: MissionScreen) -> MissionScreen | None:
        key = before.state_key
        return self.wait_for(
            lambda n: n.state_key != key and n.kind is not ScreenKind.UNKNOWN, self.cfg.progress_wait_s
        )

    def _maybe_flip_mode(self, res: MacroResult) -> None:
        """Travel failed without getting closer: the on-foot / in-vehicle guess may be wrong
        (nothing on the HUD says which).  Try the other one on the next attempt."""
        if self.mode == "aircraft":
            return
        old = self.mode
        self.mode = "vehicle" if old == "on_foot" else "on_foot"
        self.emit("mode_guess_flipped", f"{old} -> {self.mode}", detail=res.detail)

    def _act(self, action: Action, s: MissionScreen) -> MacroResult:
        on_foot = (Action.WALK, Action.INTERACT, Action.ENTER_VEHICLE, Action.COMBAT)
        if action in on_foot and self.mode in ("vehicle", "aircraft"):
            self._exit_vehicle(s)
        if action is Action.DRIVE:
            return self._travel("vehicle", self.cfg.travel_timeout_s)
        if action is Action.FLY:
            return self._travel("aircraft", self.cfg.travel_timeout_s)
        if action is Action.WALK:
            return self._travel("on_foot", self.cfg.travel_timeout_s)
        if action is Action.ENTER_VEHICLE:
            return self._enter_vehicle(s)
        if action is Action.INTERACT:
            return self._interact(s)
        if action is Action.EVADE:
            from gtao_agent.controllers.evade import evade_wanted

            return self._skill("evade_wanted", lambda: self._call("evade", evade_wanted, timeout_s=240.0))
        if action is Action.COMBAT:
            from gtao_agent.controllers.combat import clear_hostiles

            res = self._skill("clear_hostiles", lambda: self._call("combat", clear_hostiles, timeout_s=240.0))
            if res.outcome is Outcome.BLOCKED or res.data.get("handoff"):
                raise HandoffRequired(res.detail, action="combat")
            return res
        if action is Action.HOLD_THROTTLE:
            return self._hold_throttle(s)
        if action is Action.WAIT:
            key = s.state_key
            got = self.wait_for(lambda n: n.state_key != key, self.cfg.wait_objective_s)
            return MacroResult(Outcome.OK if got else Outcome.TIMEOUT, "waited for the objective to change")
        raise HandoffRequired(f"no skill for {action.value}")

    def _call(self, name: str, default: Callable[..., MacroResult], **kw: Any) -> MacroResult:
        fn = self._skills.get(name, default)
        return fn(self.ctx, **kw)

    def _travel(self, mode: Mode, timeout_s: float) -> MacroResult:
        if mode == "vehicle":
            from gtao_agent.controllers.driving import DriveConfig, drive_to_objective

            dcfg = DriveConfig.preset(self.cfg.drive_preset)
            return self._skill(
                "drive_to_objective",
                lambda: self._call("drive", drive_to_objective, timeout_s=timeout_s, cfg=dcfg),
            )
        if mode == "aircraft":
            from gtao_agent.controllers.flight import FlightConfig, fly_to_objective

            fcfg = FlightConfig.preset(self.cfg.flight_preset)
            return self._skill(
                "fly_to_objective", lambda: self._call("fly", fly_to_objective, timeout_s=timeout_s, cfg=fcfg)
            )
        from gtao_agent.controllers.on_foot import walk_to_objective

        return self._skill(
            "walk_to_objective", lambda: self._call("walk", walk_to_objective, timeout_s=timeout_s)
        )

    def _exit_vehicle(self, s: MissionScreen) -> None:
        """Leave the vehicle once (F).  Never repeated: a second F would get back in."""
        self.ctx.actuator.tap(Key.ENTER_VEHICLE, hold_s=0.06, settle_s=0.0)
        self.ctx.clock.sleep(2.0)  # exit animation; nothing on the HUD confirms it (UNVERIFIED)
        self.mode = "on_foot"
        self.emit("exit_vehicle", s.objective)

    def _enter_vehicle(self, s: MissionScreen) -> MacroResult:
        if self._blip_visible():
            walk = self._travel("on_foot", 120.0)
            if not walk.ok:
                return walk
        key = self.observe().state_key

        def entered(f: Frame) -> MissionScreen | None:
            n = self.observe(f)
            return n if n.state_key != key and n.kind is not ScreenKind.UNKNOWN else None

        def same(f: Frame) -> bool:
            return self.observe(f).state_key == key

        try:
            after = self.ctx.press_until(
                Key.ENTER_VEHICLE,
                entered,
                unchanged=same,
                timeout_s=4.0,
                recheck_s=3.0,
                retries=1,
                what="enter vehicle",
            )
        except UnexpectedState as e:
            return MacroResult(Outcome.FAILED, e.detail)
        except MacroError as e:
            if e.outcome is Outcome.CANCELLED:
                raise
            return MacroResult(e.outcome, e.detail)
        self.mode = "aircraft" if after.altimeter else "vehicle"
        return MacroResult(Outcome.OK, f"entered vehicle ({self.mode})")

    def _interact(self, s: MissionScreen) -> MacroResult:
        if self._blip_visible():
            walk = self._travel("on_foot", 120.0)
            if not walk.ok:
                return walk
        moved_on = s.state_key[:2]
        prompt = self.wait_for(
            lambda n: bool(n.help) or n.state_key[:2] != moved_on, self.cfg.interact_prompt_s
        )
        if prompt is not None and prompt.state_key[:2] != moved_on:
            return MacroResult(Outcome.OK, "objective changed before interacting")
        if prompt is None or not prompt.help:
            return MacroResult(Outcome.FAILED, "no interaction prompt near the objective")
        key = prompt.state_key

        def done(f: Frame) -> MissionScreen | None:
            n = self.observe(f)
            return n if n.state_key != key and n.kind is not ScreenKind.UNKNOWN else None

        def same(f: Frame) -> bool:
            return self.observe(f).state_key == key

        try:
            self.ctx.press_until(
                Key.CONTEXT,
                done,
                unchanged=same,
                timeout_s=2.0,
                recheck_s=2.0,
                retries=2,
                what=f"interact ({prompt.help})",
            )
        except UnexpectedState as e:
            return MacroResult(Outcome.FAILED, e.detail)
        except MacroError as e:
            if e.outcome is Outcome.CANCELLED:
                raise
            return MacroResult(e.outcome, e.detail)
        return MacroResult(Outcome.OK, f"interacted: {prompt.help}")

    def _hold_throttle(self, s: MissionScreen) -> MacroResult:
        out = ControlOutput(self.ctx.actuator, DRIVING_MAP)
        key = s.state_key
        deadline = self.ctx.clock.monotonic() + self.cfg.hold_throttle_s
        try:
            while self.ctx.clock.monotonic() < deadline:
                self.ctx.check_cancel()
                out.apply({Channel.THROTTLE: 1.0, Channel.STEER: 0.0, Channel.BRAKE: 0.0})
                if self.observe().state_key != key:
                    return MacroResult(Outcome.OK, "objective changed while holding throttle")
                self.ctx.clock.sleep(1 / 15)
            return MacroResult(Outcome.TIMEOUT, "objective did not change while holding throttle")
        finally:
            out.neutral()

    # -- results / failure ----------------------------------------------------------------------------------
    def stage_results(self, s: MissionScreen) -> None:
        p = self.progress
        m = self._identify(s)
        if m is not None and p.current != m.id:
            if m.id in p.completed:
                self._dismiss_passed(s)  # already counted: just leave the screen
                return
            self._credit_earlier(m, f"results screen for {m.title!r}")
            p.current = m.id
        if p.current is None:
            raise HandoffRequired("MISSION PASSED for an unidentified mission", screen=s.summary())
        if not p.passed_seen:
            got = (
                s
                if s.payout is not None
                else self.wait_for(lambda n: n.payout is not None, self.cfg.payout_wait_s)
            )
            payout = got.payout if got is not None else None
            p.passed_seen = True
            p.payouts[p.current] = payout
            self.save()
            self.emit("passed", p.current, payout=payout)
        self._record_payout(p.current)
        self._dismiss_passed(s)
        self._complete_mission(p.current)

    def _dismiss_passed(self, s: MissionScreen) -> None:
        def left(f: Frame) -> MissionScreen | None:
            n = self.observe(f)
            return n if n.kind is not ScreenKind.PASSED else None

        def same(f: Frame) -> bool:
            return self.observe(f).kind is ScreenKind.PASSED

        self.ctx.press_until(
            Key.MENU_ACCEPT,
            left,
            unchanged=same,
            timeout_s=2.0,
            recheck_s=3.0,
            retries=3,
            what="continue from results",
        )

    def stage_failure(self, s: MissionScreen) -> None:
        p = self.progress
        mid = p.current or "?"
        if p.attempt_id is not None:
            self.memory.end_attempt(
                p.attempt_id,
                self.now_utc(),
                "failed",
                failure_signature=(s.shard_sub or "mission failed")[:120],
            )
            p.attempt_id = None
            self.save()
        self.emit("failed", mid, reason=s.shard_sub)
        if self._stage_elapsed() >= 3 * self.cfg.fail_menu_wait_s:
            # the shard stays but the options never appeared: do not press blind
            raise HandoffRequired(
                "MISSION FAILED options did not appear", mission=mid, failure_reason=s.shard_sub
            )
        menu = (
            s
            if s.menu_rows
            else self.wait_for(
                lambda n: bool(n.menu_rows) or n.kind is not ScreenKind.FAILED, self.cfg.fail_menu_wait_s
            )
        )
        if menu is None or menu.kind is not ScreenKind.FAILED:
            return  # the screen moved on by itself; re-observe
        quick, full = p.restarts.get(f"{mid}:quick", 0), p.restarts.get(f"{mid}:full", 0)
        if quick < self.cfg.quick_restarts and self._has(menu, self.mp.vocab.quick_restart):
            p.restarts[f"{mid}:quick"] = quick + 1
            option = "quick_restart"
        elif full < self.cfg.full_restarts and self._has(
            menu, self.mp.vocab.restart, exclude=self.mp.vocab.quick_restart
        ):
            p.restarts[f"{mid}:full"] = full + 1
            option = "restart"
        else:
            option = "quit"
        self.save()
        choose_failure_option(self.ctx, self.mp, option, menu)
        self._objective_attempts = {k: v for k, v in self._objective_attempts.items() if k[0] != mid}
        if option == "quit":
            p.launched = False
            p.quits[mid] = p.quits.get(mid, 0) + 1
            self.save()
            raise HandoffRequired(f"{mid} failed repeatedly; quit to freemode", mission=mid)
        if p.current is not None:
            self._begin_attempt(p.current)
            self.mode = self.heist.mission_start_mode
        self.save()

    @staticmethod
    def _has(s: MissionScreen, words: tuple[str, ...], exclude: tuple[str, ...] = ()) -> bool:
        return any(contains_any(r, words) and not (exclude and contains_any(r, exclude)) for r in s.menu_rows)


def _no_closer(res: MacroResult) -> bool:
    d = res.detail.lower()
    return "not getting closer" in d or "stuck" in d or "boxed in" in d


FailureOption = str  # "quick_restart" | "restart" | "quit"


def choose_failure_option(
    ctx: MacroContext,
    mp: MissionPerception,
    option: FailureOption,
    screen: MissionScreen | None = None,
    menu_wait_s: float = 10.0,
) -> MissionScreen:
    """Select an option on the MISSION FAILED menu and confirm it left the screen."""
    s = screen or mp.read(ctx.fresh_frame())
    if s.kind is not ScreenKind.FAILED:
        raise MacroError(Outcome.FAILED, f"not on a MISSION FAILED screen ({s.kind.value})")
    if not s.menu_rows:  # the options appear a moment after the shard

        def menu_or_moved(f: Frame) -> MissionScreen | None:
            n = mp.read(f)
            return n if n.menu_rows or n.kind is not ScreenKind.FAILED else None

        found, _ = ctx.poll(menu_or_moved, menu_wait_s)
        if found is None or found.kind is not ScreenKind.FAILED:
            raise MacroError(Outcome.FAILED, "MISSION FAILED options did not appear")
        s = found
    v = mp.vocab
    words = {"quick_restart": v.quick_restart, "restart": v.restart, "quit": v.quit}[option]
    exclude = v.quick_restart if option == "restart" else ()
    row = next(
        (
            i
            for i, r in enumerate(s.menu_rows)
            if contains_any(r, words) and not (exclude and contains_any(r, exclude))
        ),
        None,
    )
    if row is None:
        raise MacroError(Outcome.FAILED, f"option {option!r} not on the failure menu {list(s.menu_rows)}")
    cur = s
    for _ in range(2 * len(s.menu_rows) + 2):
        if cur.menu_selected == row:
            break
        if cur.menu_selected is None:
            raise MacroError(Outcome.FAILED, "failure menu cursor not visible")
        key = Key.MENU_DOWN if cur.menu_selected < row else Key.MENU_UP
        before = cur.menu_selected

        def moved(f: Frame, before: int = before) -> MissionScreen | None:
            n = mp.read(f)
            return n if n.kind is ScreenKind.FAILED and n.menu_selected not in (None, before) else None

        def same(f: Frame, before: int = before) -> bool:
            n = mp.read(f)
            return n.kind is ScreenKind.FAILED and n.menu_selected == before

        cur = ctx.press_until(key, moved, unchanged=same, what=f"failure menu {key.value}")
    else:
        raise MacroError(Outcome.FAILED, f"could not reach {option!r}")

    def left(f: Frame) -> MissionScreen | None:
        n = mp.read(f)
        return n if n.kind is not ScreenKind.FAILED else None

    def same_sel(f: Frame) -> bool:
        n = mp.read(f)
        return n.kind is ScreenKind.FAILED and n.menu_selected == row

    return ctx.press_until(
        Key.MENU_ACCEPT,
        left,
        unchanged=same_sel,
        timeout_s=2.0,
        recheck_s=3.0,
        retries=2,
        what=f"confirm {option}",
    )
