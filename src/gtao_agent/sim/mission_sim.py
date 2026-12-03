"""MissionWorld - a SYNTHETIC, scripted stand-in for a heist's mission flow.

Used to test the Phase 3 workflow end to end in CI: freemode -> contact call ->
mission blip -> job lobby -> loading -> cutscene -> title card -> objectives ->
MISSION PASSED + results -> next mission ... -> finale.  The player moves through the
same kinematic simulators the controllers were validated on (``FootSim``,
``DrivingSim``, ``HeliSim``), so every objective is completed by closed-loop control on
rendered frames, and every screen transition is observed through the same
perception code that would read the real game.

This is NOT a model of GTA Online or of the Cluckin' Bell Farm Raid: the scripts in
:func:`cluckin_bell_scripts` only borrow the mission *names* and an objective shape
plausible for each; the layouts, wording, timings and payouts are invented.  A pass
here is a simulator pass, never evidence of an in-game raid.

Fault injection: slow loads, failures at a chosen step, unrecognized screens, lost
presses, and a minigame step that only a "human" (the test) can complete.
"""

from __future__ import annotations

import math
import threading
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field

import cv2
import numpy as np

from gtao_agent.actuation.dryrun import DryRunActuator
from gtao_agent.actuation.types import Axis, Key
from gtao_agent.capture.base import Frame, FrameSource, ImageBGR
from gtao_agent.perception.layout import HudLayout, NRect, PixelRect
from gtao_agent.sim.game import SimulatedGame
from gtao_agent.sim.synthetic import (
    FONT,
    WHITE,
    SyntheticHud,
    SyntheticMenu,
    TextRegion,
    _bar,
    _draw_menu,
    _star,
    _text,
    render,
)
from gtao_agent.sim.vehicle_sim import DrivingSim, HeliSim, Vec, _MinimapSim
from gtao_agent.status import Verification

POLICE_BGR = (230, 120, 30)
ENEMY_BGR = (40, 40, 230)
LOCK_BGR = (30, 30, 235)
LOBBY_ROWS = ["Start Mission", "Invite Players", "Leave Job"]
FAIL_ROWS = ["Quick Restart", "Restart", "Quit"]
#: "on the ground" for the helicopter, as in the flight tests (altimeter resolution ~1%)
LANDED_ALT_M = 2.0


class FootSim(_MinimapSim):
    """On foot: camera-relative movement (left stick / WASD), heading-up radar."""

    name = "sim_foot"

    def __init__(
        self,
        now: Callable[[], float],
        backend: DryRunActuator,
        layout: HudLayout | None = None,
        start: Vec = (0.0, 0.0),
        heading: float = 0.0,
        target: Vec | None = None,
        size: tuple[int, int] = (1920, 1080),
        seed: int = 0,
        speed: float = 5.0,
    ) -> None:
        super().__init__(now, backend, layout, meters_per_half=40.0, size=size, seed=seed)
        self.x, self.y = start
        self.heading = heading
        self.target = target
        self.speed_mps = speed
        self.moved = 0.0

    def controls(self) -> tuple[float, float]:
        b = self.backend
        if b.supports_analog and (b.axis(Axis.LEFT_X) or b.axis(Axis.LEFT_Y)):
            return b.axis(Axis.LEFT_X), b.axis(Axis.LEFT_Y)
        return self._pair(Key.MOVE_LEFT, Key.MOVE_RIGHT), self._pair(Key.MOVE_BACK, Key.MOVE_FORWARD)

    def step(self, dt: float) -> None:
        right, fwd = self.controls()
        mag = math.hypot(right, fwd)
        if mag > 1.0:
            right, fwd = right / mag, fwd / mag
        h = math.radians(self.heading)
        vx = self.speed_mps * (fwd * math.sin(h) + right * math.cos(h))
        vy = self.speed_mps * (fwd * math.cos(h) - right * math.sin(h))
        self.x += vx * dt
        self.y += vy * dt
        self.moved += math.hypot(vx, vy) * dt

    def grab(self) -> Frame | None:
        with self._lock:
            self._advance()
            img, r = self._draw_base()
            if self.target is not None:
                self._blip(img, r, *self.target, radius_px=7)
            return self._finish(img, r)


@dataclass
class Step:
    kind: str  # drive walk fly interact enter evade combat wait cutscene hack hold
    objective: str = ""
    target: Vec | None = None
    help: str = ""
    seconds: float = 0.0
    count: int = 0
    vehicle: str = "car"  # enter: car | heli
    route_via: list[Vec] = field(default_factory=list)


@dataclass
class MissionScript:
    id: str
    title: str
    start: Vec  # freemode corona
    steps: list[Step]
    payout: int
    fail_reason: str = "The vehicle was destroyed."


def cluckin_bell_scripts() -> list[MissionScript]:
    """Invented, SYNTHETIC objective sequences named after the heist's missions.

    Covers every objective type the runner handles: walk, enter car / helicopter, drive,
    fly, interact, evade, combat, wait, cutscene and hold-throttle.
    """
    return [
        MissionScript(
            "slush_fund",
            "Slush Fund",
            (0.0, 110.0),
            [
                Step("walk", "Go to the laundering van.", (18.0, 128.0)),
                Step("enter", "Get in the van.", (22.0, 131.0)),
                Step("drive", "Go to the car wash.", (110.0, 220.0), route_via=[(22.0, 220.0)]),
                Step("interact", "Collect the cash.", (122.0, 226.0), help="Press E to collect the cash."),
                Step("enter", "Get back in the van."),
                Step("drive", "Deliver the van to the lockup.", (230.0, 260.0)),
            ],
            payout=25000,
        ),
        MissionScript(
            "breaking_and_entering",
            "Breaking and Entering",
            (330.0, 260.0),
            [
                Step("enter", "Get in the car.", (338.0, 262.0)),
                Step("drive", "Go to the warehouse.", (420.0, 380.0)),
                Step("combat", "Take out the guards.", count=3),
                Step("interact", "Search the office.", (432.0, 392.0), help="Press E to search the office."),
                Step("cutscene", seconds=3.0),
            ],
            payout=30000,
        ),
        MissionScript(
            "concealed_weapons",
            "Concealed Weapons",
            (470.0, 470.0),
            [
                Step("enter", "Get in the truck.", (474.0, 478.0)),
                Step("drive", "Go to the weapons cache.", (560.0, 600.0)),
                Step(
                    "interact", "Pick up the weapons.", (566.0, 606.0), help="Press E to pick up the weapons."
                ),
                Step("enter", "Get back in the truck."),
                Step("evade", "Lose the cops.", count=2),
                Step("drive", "Deliver the weapons to the farm.", (760.0, 640.0)),
            ],
            payout=30000,
        ),
        MissionScript(
            "hit_and_run",
            "Hit and Run",
            (840.0, 560.0),
            [
                Step("walk", "Go to the helipad.", (852.0, 540.0)),
                Step("enter", "Get in the helicopter.", (856.0, 536.0), vehicle="heli"),
                Step("fly", "Fly to the farm.", (1080.0, 690.0)),
                Step("interact", "Plant the tracker.", (1088.0, 700.0), help="Press E to plant the tracker."),
            ],
            payout=35000,
        ),
        MissionScript(
            "disorganized_crime",
            "Disorganized Crime",
            (1180.0, 700.0),
            [
                Step("wait", "Wait for Vincent.", seconds=6.0),
                Step("cutscene", seconds=3.0),
                Step("enter", "Get in the truck.", (1186.0, 708.0)),
                Step("hold", "Keep the truck moving.", seconds=5.0),
                Step("drive", "Take the truck to the scrapyard.", None),
            ],
            payout=35000,
        ),
        MissionScript(
            "scene_of_the_crime",
            "Scene of the Crime",
            (1500.0, 820.0),
            [
                Step("enter", "Get in the van.", (1506.0, 826.0)),
                Step("drive", "Go to the farm.", (1600.0, 960.0)),
                Step("combat", "Take out the enemies.", count=4),
                Step(
                    "interact",
                    "Collect the evidence.",
                    (1612.0, 972.0),
                    help="Press E to collect the evidence.",
                ),
                Step("enter", "Get back in the van."),
                Step("evade", "Lose the cops.", count=2),
                Step("drive", "Go to the safehouse.", None),
            ],
            payout=500000,
        ),
    ]


@dataclass
class Enemy:
    x: float
    y: float
    hp: float = 1.0


class MissionWorld(FrameSource):
    """See module docstring.  Inputs arrive through ``DryRunActuator`` (keys and axes)."""

    name = "sim_mission"
    verification = Verification.SYNTHETIC_VERIFIED

    def __init__(
        self,
        now: Callable[[], float],
        backend: DryRunActuator,
        scripts: list[MissionScript] | None = None,
        layout: HudLayout | None = None,
        size: tuple[int, int] = (1920, 1080),
        *,
        seed: int = 0,
        load_time_s: float = 6.0,
        mission_load_s: dict[str, float] | None = None,
        cutscene_s: float = 3.0,
        title_s: float = 2.0,
        call_delay_s: float = 2.0,
        call_s: float = 4.0,
        next_blip_s: float = 3.0,
        results_delay_s: float = 0.8,
        fail_menu_delay_s: float = 1.5,
        lobby_initial_row: int = 1,
        fail_at: dict[tuple[str, int], str | list[str]] | None = None,
        unknown_at: dict[tuple[str, int], float] | None = None,
        unknown_windows: list[tuple[float, float]] | None = None,
        drop: dict[tuple[str, Key], int] | None = None,
        session_load_s: float = 5.0,
    ) -> None:
        self._now = now
        self.backend = backend
        self.layout = layout or HudLayout()
        self.size = size
        self.seed = seed
        self.scripts = scripts if scripts is not None else cluckin_bell_scripts()
        self.load_time_s = load_time_s
        self.mission_load_s = dict(mission_load_s or {})
        self.cutscene_s, self.title_s = cutscene_s, title_s
        self.call_delay_s, self.call_s, self.next_blip_s = call_delay_s, call_s, next_blip_s
        self.results_delay_s, self.fail_menu_delay_s = results_delay_s, fail_menu_delay_s
        self.lobby_initial_row = lobby_initial_row
        #: (mission id, step index) -> failure reason(s); each reason fails that step once
        self.fail_at: dict[tuple[str, int], list[str]] = {
            k: [v] if isinstance(v, str) else list(v) for k, v in (fail_at or {}).items()
        }
        self.unknown_at = dict(unknown_at or {})
        self.unknown_windows = list(unknown_windows or [])
        self.drop = dict(drop or {})
        self._lock = threading.RLock()
        self._frame_id = 0
        self._recent: deque[tuple[ImageBGR, list[TextRegion]]] = deque(maxlen=8)
        #: pause / interaction menus (session switch, snacks) are the Phase 1 simulator
        self.menus = SimulatedGame(now, self.layout, size, load_time_s=session_load_s)
        backend.key_listeners.append(self.on_key)

        # counters the tests assert on
        self.launches: Counter[str] = Counter()
        self.step_done: Counter[tuple[str, int]] = Counter()
        self.results_accepted: Counter[str] = Counter()
        self.lobby_opens: Counter[str] = Counter()
        self.failures: Counter[str] = Counter()
        self.fail_choices: list[str] = []
        self.completed: list[str] = []
        self.key_log: list[tuple[str, Key]] = []
        self.dropped: list[tuple[str, Key]] = []
        self.health = 1.0
        self.wanted = 0
        self.police: list[list[float]] = []
        self.enemies: list[Enemy] = []
        self._lose_timer = 0.0
        self._aim_since: float | None = None
        self.locked: Enemy | None = None
        self.kills = 0
        self.aim_s = 0.0  # time spent aiming at hostiles (combat steps only)

        # world state
        self.body: _MinimapSim = self._make_car((0.0, 0.0), 0.0)
        self.parked: tuple[str, float, float, float] | None = None
        self.phase = "freemode"
        self.phase_t = now()
        self.mission_idx = 0
        self.step_idx = 0
        self.step_t = now()
        self._hold_s = 0.0
        self._call_wait = 0.0
        self._call_done = False
        self.blip_on = False
        self._blip_at: float | None = None
        self._corona_armed = True
        self.lobby_sel = 0
        self.fail_sel = 0
        self.fail_reason = ""
        self._fail_pending: float | None = None
        self._unknown_until = 0.0
        self._checkpoint: (
            tuple[int, str, float, float, float, tuple[str, float, float, float] | None] | None
        ) = None
        self._after_load = ""
        self._human_done = False
        self._last_tick = now()
        self._load_s = 0.0
        self._auto: dict[tuple[int, int], Vec] = {}

    # -- helpers ---------------------------------------------------------------------------
    @property
    def script(self) -> MissionScript | None:
        return self.scripts[self.mission_idx] if self.mission_idx < len(self.scripts) else None

    @property
    def step(self) -> Step | None:
        s = self.script
        if s is None or self.phase != "mission" or self.step_idx >= len(s.steps):
            return None
        return s.steps[self.step_idx]

    @property
    def mode(self) -> str:
        return {"sim_foot": "on_foot", "sim_drive": "vehicle", "sim_heli": "aircraft"}[self.body.name]

    def _detach(self) -> None:
        hook = self.body._advance_locked
        self.backend.pre_change[:] = [h for h in self.backend.pre_change if h != hook]

    def _make_car(self, pos: Vec, heading: float) -> DrivingSim:
        car = DrivingSim(
            self._now,
            self.backend,
            [pos, pos],
            self.layout,
            start_heading=heading,
            size=self.size,
            seed=self.seed,
        )
        car.show_route = car.show_blip = False
        return car

    def _set_body(self, kind: str, pos: Vec, heading: float) -> None:
        self._detach()
        if kind == "car":
            self.body = self._make_car(pos, heading)
        elif kind == "heli":
            heli = HeliSim(
                self._now,
                self.backend,
                pos,
                self.layout,
                start=pos,
                start_heading=heading,
                size=self.size,
                seed=self.seed,
            )
            heli.show_blip = False
            self.body = heli
        else:
            self.body = FootSim(
                self._now, self.backend, self.layout, pos, heading, size=self.size, seed=self.seed
            )
        self._update_target()

    def _pos(self) -> Vec:
        return (self.body.x, self.body.y)

    def _dist(self, p: Vec | None) -> float:
        if p is None:
            return math.inf
        return math.hypot(self.body.x - p[0], self.body.y - p[1])

    def _speed(self) -> float:
        b = self.body
        if isinstance(b, DrivingSim):
            return abs(b.speed)
        if isinstance(b, HeliSim):
            return math.hypot(b.vf, b.vr)
        return 0.0

    def _step_target(self) -> Vec | None:
        st = self.step
        if st is None:
            return None
        if st.kind == "enter":
            if st.target is not None:
                return st.target
            return None if self.parked is None else (self.parked[1], self.parked[2])
        if st.kind == "drive" and st.target is None:
            return self._auto_target()
        return st.target

    def _auto_target(self) -> Vec:
        """Steps without a fixed target drive 140 m on from where the step began."""
        key = (self.mission_idx, self.step_idx)
        if key not in self._auto:
            h = math.radians(self.body.heading)
            self._auto[key] = (self.body.x + 140 * math.sin(h) + 40, self.body.y + 140 * math.cos(h))
        return self._auto[key]

    def _update_target(self) -> None:
        """Point the radar blip / GPS route at whatever the current phase wants."""
        target: Vec | None = None
        route: list[Vec] = []
        if self.phase in ("freemode", "phone") and self.blip_on and self.script is not None:
            target = self.script.start
        elif self.phase == "mission" and self.step is not None:
            st = self.step
            if st.kind in ("drive", "walk", "fly", "interact", "enter"):
                target = self._step_target()
                route = st.route_via if st.kind == "drive" else []
        b = self.body
        if isinstance(b, DrivingSim):
            if target is None:
                b.route = [self._pos(), self._pos()]
                b.show_route = b.show_blip = False
            else:
                b.route = [self._pos(), *route, target]
                b.show_route = b.show_blip = True
        elif isinstance(b, HeliSim):
            b.show_blip = target is not None
            if target is not None:
                b.target = target
        elif isinstance(b, FootSim):
            b.target = target

    def human_complete(self) -> None:
        """A person finished the current (minigame) step by hand."""
        with self._lock:
            self._human_done = True

    # -- input -----------------------------------------------------------------------------------
    def on_key(self, key: Key) -> None:
        with self._lock:
            phase = self.phase
            self.key_log.append((phase, key))
            dk = (phase, key)
            if self.drop.get(dk, 0) > 0:
                self.drop[dk] -= 1
                self.dropped.append(dk)
                return
            if self._unknown_active():
                return
            menus_open = self.menus.s.mode != "freemode"
            if phase in ("freemode", "phone", "done") and (
                menus_open or key in (Key.PAUSE, Key.INTERACTION_MENU)
            ):
                self.menus.on_key(key)
                return
            if phase == "lobby":
                self._lobby_key(key)
            elif phase == "passed":
                if key is Key.MENU_ACCEPT and self._now() - self.phase_t >= self.results_delay_s * 0.5:
                    self._accept_results()
            elif phase == "failed":
                self._fail_key(key)
            elif phase == "mission":
                self._mission_key(key)

    def _lobby_key(self, key: Key) -> None:
        if key is Key.MENU_DOWN:
            self.lobby_sel = (self.lobby_sel + 1) % len(LOBBY_ROWS)
        elif key is Key.MENU_UP:
            self.lobby_sel = (self.lobby_sel - 1) % len(LOBBY_ROWS)
        elif key is Key.MENU_BACK or (key is Key.MENU_ACCEPT and LOBBY_ROWS[self.lobby_sel] == "Leave Job"):
            self._go("freemode")
            self._corona_armed = False
        elif key is Key.MENU_ACCEPT and LOBBY_ROWS[self.lobby_sel] == "Start Mission":
            assert self.script is not None
            self.launches[self.script.id] += 1
            self.step_idx = 0
            self._checkpoint = None
            self._load(self.mission_load_s.get(self.script.id, self.load_time_s), "cutscene")

    def _fail_key(self, key: Key) -> None:
        if self._now() - self.phase_t < self.fail_menu_delay_s:
            return
        if key is Key.MENU_DOWN:
            self.fail_sel = (self.fail_sel + 1) % len(FAIL_ROWS)
        elif key is Key.MENU_UP:
            self.fail_sel = (self.fail_sel - 1) % len(FAIL_ROWS)
        elif key is Key.MENU_ACCEPT:
            choice = FAIL_ROWS[self.fail_sel]
            self.fail_choices.append(choice)
            self._clear_threats()
            if choice == "Quick Restart" and self._checkpoint is not None:
                self._load(self.load_time_s, "checkpoint")
            elif choice in ("Quick Restart", "Restart"):
                self.step_idx = 0
                self._checkpoint = None
                self._load(self.load_time_s, "cutscene")
            else:
                self._load(self.load_time_s, "quit")

    def _mission_key(self, key: Key) -> None:
        st = self.step
        b = self.body
        if key is Key.ENTER_VEHICLE:
            if isinstance(b, FootSim):
                if self.parked is not None and self._dist((self.parked[1], self.parked[2])) <= 6.0:
                    kind, x, y, h = self.parked
                    self.parked = None
                    self._set_body(kind, (x, y), h)
                    if st is not None and st.kind == "enter":
                        self._complete_step()
            elif (isinstance(b, DrivingSim) and abs(b.speed) < 2.0) or (
                isinstance(b, HeliSim) and b.alt < LANDED_ALT_M
            ):
                kind = "car" if isinstance(b, DrivingSim) else "heli"
                self.parked = (kind, b.x, b.y, b.heading)
                h = math.radians(b.heading)
                self._set_body("foot", (b.x + 2.0 * math.cos(h), b.y - 2.0 * math.sin(h)), b.heading)
        elif key is Key.CONTEXT and st is not None and st.kind == "interact" and self._help_visible():
            self._complete_step()

    def _help_visible(self) -> bool:
        st = self.step
        return (
            st is not None
            and st.kind == "interact"
            and isinstance(self.body, FootSim)
            and self._dist(st.target) <= 6.0
        )

    # -- phase machine ---------------------------------------------------------------------------
    def _go(self, phase: str) -> None:
        self.phase = phase
        self.phase_t = self._now()
        self._update_target()

    def _load(self, seconds: float, then: str) -> None:
        self._after_load = then
        self._load_s = seconds
        self.body_freeze()
        self._go("loading")

    def body_freeze(self) -> None:
        b = self.body
        if isinstance(b, DrivingSim):
            b.speed = 0.0
        elif isinstance(b, HeliSim):
            b.vf = b.vr = 0.0

    def _unknown_active(self) -> bool:
        now = self._now()
        return now < self._unknown_until or any(a <= now < b for a, b in self.unknown_windows)

    def _start_step(self) -> None:
        s = self.script
        assert s is not None
        self.step_t = self._now()
        self._hold_s = 0.0
        self._human_done = False
        if self.step_idx >= len(s.steps):
            self._go("passed")
            return
        st = s.steps[self.step_idx]
        b = self.body
        self._checkpoint = (self.step_idx, b.name, b.x, b.y, b.heading, self.parked)
        if st.kind == "enter" and st.target is not None:
            self.parked = (st.vehicle, st.target[0], st.target[1], 30.0)
        if st.kind == "evade":
            self.wanted = 2
            self._lose_timer = 0.0
            h = math.radians(b.heading + 180)
            self.police = [
                [b.x + 45 * math.sin(h + d), b.y + 45 * math.cos(h + d)] for d in (-0.4, 0.4, 0.0)[: st.count]
            ]
        if st.kind == "combat":
            h = math.radians(b.heading)
            self.enemies = [
                Enemy(b.x + r * math.sin(h + a), b.y + r * math.cos(h + a))
                for r, a in zip((22.0, 28.0, 34.0, 26.0), (0.3, -0.5, 0.9, -1.2), strict=False)
            ][: st.count]
        key = (s.id, self.step_idx)
        if self.fail_at.get(key):
            self.fail_reason = self.fail_at[key].pop(0)
            self._fail_pending = self._now() + 1.0
        if key in self.unknown_at:
            self._unknown_until = self._now() + self.unknown_at.pop(key)
        self._update_target()

    def _complete_step(self) -> None:
        s = self.script
        assert s is not None
        self.step_done[(s.id, self.step_idx)] += 1
        self.step_idx += 1
        self._start_step()

    def _clear_threats(self) -> None:
        self.wanted = 0
        self.police = []
        self.enemies = []
        self.locked = None
        self._aim_since = None
        self._fail_pending = None

    def _accept_results(self) -> None:
        s = self.script
        assert s is not None
        self.results_accepted[s.id] += 1
        self.completed.append(s.id)
        self.mission_idx += 1
        self._load(self.load_time_s, "freemode")

    def _tick(self) -> None:
        now = self._now()
        dt = max(0.0, now - self._last_tick)
        self._last_tick = now
        p = self.phase
        if p == "loading" and now - self.phase_t >= self._load_s:
            self._finish_load()
        elif p == "cutscene" and now - self.phase_t >= self.cutscene_s:
            self._go("title")
        elif p == "title" and now - self.phase_t >= self.title_s:
            self._go("mission")
            self._start_step()
        elif p in ("freemode", "phone"):
            self._tick_freemode(now, dt)
        elif p == "mission":
            self._tick_mission(now, dt)

    def _finish_load(self) -> None:
        then = self._after_load
        s = self.script
        if then == "cutscene":
            assert s is not None
            self._set_body("foot", self._pos(), self.body.heading)
            self.parked = ("car", self.body.x + 3.0, self.body.y - 3.0, self.body.heading)
            self._go("cutscene")
        elif then == "checkpoint":
            assert self._checkpoint is not None
            idx, name, x, y, h, parked = self._checkpoint
            self.step_idx = idx
            self._set_body({"sim_foot": "foot", "sim_drive": "car", "sim_heli": "heli"}[name], (x, y), h)
            self.parked = parked
            self._go("mission")
            self._start_step()
        elif then == "quit":
            self._set_body("car", self._pos(), self.body.heading)
            self.parked = None
            self.blip_on = True
            self._corona_armed = False
            self._go("freemode")
        else:  # back to freemode after a passed mission, in the player's own car
            self._set_body("car", self._pos(), self.body.heading)
            self.parked = None
            self.blip_on = False
            self._blip_at = self._now() + self.next_blip_s
            self._go("freemode" if self.script is not None else "done")

    def _tick_freemode(self, now: float, dt: float) -> None:
        if self.menus.s.mode != "freemode":
            return
        if not self._call_done:
            self._call_wait += dt
            if self.phase == "freemode" and self._call_wait >= self.call_delay_s:
                self._go("phone")
            elif self.phase == "phone" and now - self.phase_t >= self.call_s:
                self._call_done = True
                self.blip_on = True
                self._go("freemode")
            return
        if (
            not self.blip_on
            and self._blip_at is not None
            and now >= self._blip_at
            and self.script is not None
        ):
            self.blip_on = True
            self._update_target()
        if self.blip_on and self.script is not None:
            d = self._dist(self.script.start)
            if d > 20.0:
                self._corona_armed = True
            if (
                self._corona_armed
                and d <= 15.0
                and self._speed() < 2.5
                and isinstance(self.body, DrivingSim | FootSim)
            ):
                self.body_freeze()
                self.lobby_opens[self.script.id] += 1
                self.lobby_sel = self.lobby_initial_row
                self._go("lobby")

    def _tick_mission(self, now: float, dt: float) -> None:
        st = self.step
        if st is None:
            return
        if self._fail_pending is not None and now >= self._fail_pending:
            assert self.script is not None
            self._fail_pending = None
            self.failures[self.script.id] += 1
            self.fail_sel = 0
            self.body_freeze()
            self._go("failed")
            return
        b = self.body
        k = st.kind
        if k == "drive" and isinstance(b, DrivingSim):
            if self._dist(self._step_target()) < 12.0 and abs(b.speed) < 3.0:
                self._complete_step()
        elif k == "walk" and isinstance(b, FootSim):
            if self._dist(st.target) < 5.0:
                self._complete_step()
        elif k == "fly" and isinstance(b, HeliSim):
            if b.alt < LANDED_ALT_M and self._dist(st.target) < 15.0:
                self._complete_step()
        elif k in ("wait", "cutscene"):
            if now - self.step_t >= st.seconds:
                self._complete_step()
        elif k == "hack":
            if self._human_done:
                self._complete_step()
        elif k == "hold" and isinstance(b, DrivingSim):
            if abs(b.speed) > 4.0:
                self._hold_s += dt
            if self._hold_s >= st.seconds:
                self._complete_step()
        elif k == "evade":
            self._tick_police(dt)
            if self.wanted == 0:
                self._complete_step()
        elif k == "combat":
            self._tick_combat(now, dt)
            if not self.enemies:
                self._complete_step()

    def _tick_police(self, dt: float) -> None:
        px, py = self._pos()
        for c in self.police:
            dx, dy = px - c[0], py - c[1]
            d = math.hypot(dx, dy) or 1.0
            step = min(d, 11.0 * dt)
            c[0] += dx / d * step
            c[1] += dy / d * step
        nearest = min((math.hypot(px - c[0], py - c[1]) for c in self.police), default=math.inf)
        if nearest > 110.0:
            self._lose_timer += dt
            if self._lose_timer >= 4.0:
                self.wanted = 0
                self.police = []
        else:
            self._lose_timer = 0.0

    def _tick_combat(self, now: float, dt: float) -> None:
        b = self.backend
        aiming = b.axis(Axis.LEFT_TRIGGER) > 0.5 and b.supports_analog
        firing = b.axis(Axis.RIGHT_TRIGGER) > 0.5 and b.supports_analog
        alive = [e for e in self.enemies if e.hp > 0]
        px, py = self._pos()
        near = [e for e in alive if math.hypot(e.x - px, e.y - py) <= 50.0]
        self.health = max(0.05, self.health - 0.004 * len(near) * dt)
        if not aiming:
            self._aim_since = None
            self.locked = None
            return
        self.aim_s += dt
        if self._aim_since is None:
            self._aim_since = now
        if self.locked is None and now - self._aim_since >= 0.25:
            in_range = [e for e in alive if math.hypot(e.x - px, e.y - py) <= 40.0]
            if in_range:
                self.locked = min(in_range, key=lambda e: math.hypot(e.x - px, e.y - py))
        if self.locked is not None and firing:
            self.locked.hp -= dt / 0.8
            if self.locked.hp <= 0:
                self.kills += 1
                self.enemies = [e for e in self.enemies if e is not self.locked]
                self.locked = None  # lock drops; the game needs a fresh aim to pick the next one

    # -- rendering -------------------------------------------------------------------------------
    def grab(self) -> Frame | None:
        with self._lock:
            self._tick()
            regions: list[TextRegion] = []
            if self.phase in ("freemode", "phone", "done") and self.menus.s.mode != "freemode":
                frame = self.menus.grab()
                assert frame is not None
                img, regions = frame.image, list(self.menus.last_regions)
            elif self._unknown_active():
                img = self._unknown_screen(regions)
            else:
                img = self._render_phase(regions)
            self._frame_id += 1
            self._recent.append((img, regions))
            return Frame(img, self._now(), self._frame_id, self.name)

    def regions_for(self, image: ImageBGR) -> list[TextRegion]:
        with self._lock:
            for img, regions in reversed(self._recent):
                if img is image:
                    return regions
            return self._recent[-1][1] if self._recent else []

    def _px(self, r: NRect) -> PixelRect:
        return r.to_px(*self.size)

    def _plain(self, dark: bool = True) -> ImageBGR:
        img, _ = render(
            SyntheticHud(health=None, seed=self.seed + 3, dark_background=dark), self.layout, self.size
        )
        return img

    def _put(
        self, img: ImageBGR, rect: PixelRect, text: str, regions: list[TextRegion], *, outline: bool = True
    ) -> None:
        scale = rect.h / 40
        (tw, _), _ = cv2.getTextSize(text, FONT, scale, 2)
        while tw > rect.w and scale > 0.3:
            scale *= 0.9
            (tw, _), _ = cv2.getTextSize(text, FONT, scale, 2)
        _text(
            img,
            text,
            (rect.x + max(0, (rect.w - tw) // 2), rect.y + int(rect.h * 0.75)),
            scale,
            WHITE,
            outline,
        )
        regions.append(TextRegion(rect, text))

    def _unknown_screen(self, regions: list[TextRegion]) -> ImageBGR:
        img = np.full((self.size[1], self.size[0], 3), 34, np.uint8)
        self._put(img, self._px(self.layout.alert_text), "Rockstar game services are unavailable", regions)
        return img

    def _render_phase(self, regions: list[TextRegion]) -> ImageBGR:
        L, M = self.layout, self.layout.mission
        p = self.phase
        if p == "loading":
            img, regs = render(
                SyntheticHud(health=None, black_screen=True, spinner=True, spinner_text="Loading"),
                L,
                self.size,
            )
            regions.extend(regs)
            return img
        if p == "cutscene" or (p == "mission" and self.step is not None and self.step.kind == "cutscene"):
            img = self._plain(dark=False)
            band = round(self.size[1] * M.letterbox_frac)
            img[:band] = 0
            img[-band:] = 0
            return img
        if p == "title":
            img = self._plain()
            assert self.script is not None
            self._put(img, self._px(M.shard), self.script.title, regions)
            return img
        if p == "lobby":
            img = self._plain()
            assert self.script is not None
            menu = SyntheticMenu(
                self.script.title, LOBBY_ROWS, self.lobby_sel, max_rows=M.job_menu.max_rows, banner=False
            )
            _draw_menu(img, menu, M.job_menu, regions)
            return img
        if p == "passed":
            img = self._plain()
            assert self.script is not None
            self._put(img, self._px(M.shard), "MISSION PASSED", regions)
            self._put(img, self._px(M.shard_sub), self.script.title, regions)
            if self._now() - self.phase_t >= self.results_delay_s:
                lines = [f"Cash  ${self.script.payout:,}", "RP  2,500", "Continue"]
                for rect, line in zip(self._results_rects(), lines, strict=False):
                    self._put(img, rect, line, regions, outline=False)
            return img
        if p == "failed":
            img = self._plain()
            self._put(img, self._px(M.shard), "MISSION FAILED", regions)
            self._put(img, self._px(M.shard_sub), self.fail_reason, regions)
            if self._now() - self.phase_t >= self.fail_menu_delay_s:
                menu = SyntheticMenu(
                    "Mission Failed", FAIL_ROWS, self.fail_sel, max_rows=M.job_menu.max_rows, banner=False
                )
                _draw_menu(img, menu, M.job_menu, regions)
            return img
        return self._render_gameplay(regions)

    def _results_rects(self) -> list[PixelRect]:
        r = self._px(self.layout.mission.results_lines)
        n = self.layout.mission.results_line_count
        lh = r.h / n
        return [PixelRect(r.x, round(r.y + i * lh), r.w, max(1, round(lh))) for i in range(n)]

    def _render_gameplay(self, regions: list[TextRegion]) -> ImageBGR:
        L, M = self.layout, self.layout.mission
        frame = self.body.grab()
        assert frame is not None
        img = frame.image
        mm = self._px(L.minimap)
        # threat blips on the radar (police pinned to the edge, like mission blips)
        for c in self.police:
            self._radar_dot(img, mm, c[0], c[1], POLICE_BGR, pin=True)
        for e in self.enemies:
            self._radar_dot(img, mm, e.x, e.y, ENEMY_BGR, pin=False)
        _bar(img, self._px(L.health.rect), self.health, L.health.filled_bgr[0], L.health.empty_bgr[0])
        if self.wanted > 0:
            wr = self._px(L.wanted)
            slot_w = wr.w / L.wanted_slots
            for i in range(L.wanted_slots):
                cx = int(wr.x + slot_w * (i + 0.5))
                _star(
                    img,
                    cx,
                    wr.y + wr.h // 2,
                    int(min(slot_w, wr.h) * 0.42),
                    lit=i >= L.wanted_slots - self.wanted,
                )
        st = self.step
        if self.phase == "mission" and st is not None and st.objective:
            self._put(img, self._px(L.objective), st.objective, regions)
        if self._help_visible() and st is not None:
            self._put(img, self._px(L.help_text), st.help, regions, outline=False)
        if self.phase == "phone":
            pr = self._px(M.phone)
            cv2.rectangle(img, (pr.x - 6, pr.y - 120), (pr.x2 + 6, pr.y2 + 80), (25, 25, 25), -1)
            self._put(img, pr, "Vincent", regions, outline=False)
        if self.phase == "mission" and self.backend.axis(Axis.LEFT_TRIGGER) > 0.5:
            rr = self._px(M.reticle)
            centre = (rr.x + rr.w // 2, rr.y + rr.h // 2)
            if self.locked is not None:
                cv2.circle(img, centre, max(4, round(min(rr.w, rr.h) * 0.33)), LOCK_BGR, -1)
            else:
                cv2.circle(img, centre, 2, WHITE, -1)
        return img

    def _radar_dot(
        self, img: ImageBGR, mm: PixelRect, wx: float, wy: float, color: tuple[int, int, int], pin: bool
    ) -> None:
        sx, sy = self.body.to_screen(wx, wy)
        px = mm.x + self.layout.minimap_player[0] * mm.w
        py = mm.y + self.layout.minimap_player[1] * mm.h
        m = 0.06 * min(mm.w, mm.h)
        inside = mm.x + m <= sx <= mm.x2 - m and mm.y + m <= sy <= mm.y2 - m
        if not inside:
            if not pin:
                return
            dx, dy = sx - px, sy - py
            lim = [1.0]
            if dx:
                lim.append(((mm.x2 - m if dx > 0 else mm.x + m) - px) / dx)
            if dy:
                lim.append(((mm.y2 - m if dy > 0 else mm.y + m) - py) / dy)
            k = min(lim)
            sx, sy = px + dx * k, py + dy * k
        cv2.circle(img, (round(sx), round(sy)), 5, color, -1, cv2.LINE_AA)
