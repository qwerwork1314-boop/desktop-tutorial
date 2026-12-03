"""SimulatedGame - a tiny scripted stand-in for the game used by tests and dry-run.

It renders synthetic frames (see ``sim.synthetic``) and reacts to logical key presses
delivered by ``DryRunActuator``.  It models only what Phase 1 macros touch: the
Interaction Menu tree, the pause-menu "Find New Session" flow, a confirmation alert,
a loading screen, and health/armor/snack effects.  It is NOT a model of GTA Online.
"""

from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field

from gtao_agent.actuation.types import Key
from gtao_agent.capture.base import Frame, FrameSource, ImageBGR
from gtao_agent.perception.layout import HudLayout
from gtao_agent.sim.synthetic import SyntheticHud, SyntheticMenu, SyntheticPause, TextRegion, render
from gtao_agent.status import Verification

PAGES: dict[str, list[str]] = {
    "Interaction Menu": [
        "Quick GPS",
        "Inventory",
        "Style",
        "Vehicles",
        "Services",
        "Appearance",
        "Walk Style",
        "Passive Mode",
        "SecuroServ CEO",
        "Motorcycle Club",
        "Options",
        "Kill Yourself",
    ],
    "Inventory": ["Body Armor", "Snacks", "Parachutes", "Ammo"],
    "Snacks": ["P's & Q's", "EgoChaser", "Meteorite", "eCola", "Sprunk"],
    "Body Armor": ["Super Light Armor", "Light Armor", "Standard Armor", "Heavy Armor", "Super Heavy Armor"],
    "Services": ["Request Kosatka", "Request Sparrow", "Request Avenger"],
    "SecuroServ CEO": ["Register as a CEO", "Retire"],
    "Vehicles": ["Request Personal Vehicle", "Vehicle Access"],
    "Online": ["Find New Session", "Players", "Crews", "Quit to Story Mode"],
    "Find New Session": ["Public Session", "Invite Only Session", "Crew Session", "Friend Session"],
}
PAUSE_TABS = ["Map", "Brief", "Online", "Friends", "Settings"]


@dataclass
class SimState:
    health: float = 1.0
    armor: float = 0.0
    wanted: int = 0
    snacks: dict[str, int] = field(
        default_factory=lambda: {"EgoChaser": 12, "P's & Q's": 5, "Meteorite": 3, "eCola": 2, "Sprunk": 2}
    )
    armor_items: dict[str, int] = field(default_factory=lambda: {"Super Heavy Armor": 5})
    org: str = "none"
    session: str = "public"
    requested: list[str] = field(default_factory=list)
    mode: str = "freemode"  # freemode | interaction | pause | alert | loading
    stack: list[tuple[str, int, int]] = field(default_factory=list)  # (page, selected, scroll)
    pause_tab: int = 0
    pause_focus_list: bool = False
    loading_until: float = 0.0
    objective: str = ""


class SimulatedGame(FrameSource):
    """Scripted stand-in for the game's menus.

    Fault injection (all off by default) lets tests reproduce real-world timing:

    * ``input_latency_s`` / ``accept_latency_s``: presses take effect later (in order);
    * ``drop_presses``: 0-based press indices the game never registers;
    * ``animate``: the 3-D scene behind the translucent menu moves every frame;
    * ``stall_windows``: (start, end) times during which capture keeps returning the
      previous frame (same ``frame_id``), like a frozen capture pipeline.
    """

    name = "simulated_game"
    verification = Verification.SYNTHETIC_VERIFIED

    def __init__(
        self,
        now: Callable[[], float],
        layout: HudLayout | None = None,
        size: tuple[int, int] = (1920, 1080),
        load_time_s: float = 45.0,
        input_latency_s: float = 0.0,
        accept_latency_s: float | None = None,
        drop_presses: set[int] | None = None,
        animate: bool = False,
        stall_windows: list[tuple[float, float]] | None = None,
    ) -> None:
        self._now = now
        self.layout = layout or HudLayout()
        self.size = size
        self.load_time_s = load_time_s
        self.input_latency_s = input_latency_s
        self.accept_latency_s = accept_latency_s
        self.drop_presses = set(drop_presses or ())
        self.animate = animate
        self.stall_windows = list(stall_windows or [])
        self.s = SimState()
        self._lock = threading.Lock()
        self._frame_id = 0
        self._last_frame: Frame | None = None
        self.last_regions: list[TextRegion] = []
        self._recent: deque[tuple[ImageBGR, list[TextRegion]]] = deque(maxlen=8)
        self.key_log: list[Key] = []
        self.applied: list[Key] = []
        self.dropped: list[tuple[int, Key]] = []
        self._pending: deque[tuple[float, Key]] = deque()

    # -- input -------------------------------------------------------------------------
    def on_key(self, key: Key) -> None:
        with self._lock:
            idx = len(self.key_log)
            self.key_log.append(key)
            if idx in self.drop_presses:
                self.dropped.append((idx, key))
                return
            latency = self.input_latency_s
            if key is Key.MENU_ACCEPT and self.accept_latency_s is not None:
                latency = self.accept_latency_s
            if latency <= 0 and not self._pending:
                self._apply(key)
                return
            at = self._now() + latency
            if self._pending:
                at = max(at, self._pending[-1][0])  # the game processes inputs in order
            self._pending.append((at, key))

    def _apply(self, key: Key) -> None:
        self.applied.append(key)
        self._handle(key)

    def _flush_pending(self) -> None:
        now = self._now()
        while self._pending and self._pending[0][0] <= now:
            self._apply(self._pending.popleft()[1])

    def _page(self) -> tuple[str, int, int]:
        return self.s.stack[-1]

    def _set_sel(self, sel: int) -> None:
        page, _, scroll = self._page()
        items = PAGES[page]
        sel %= len(items)
        m = SyntheticMenu(page, items, sel, max_rows=self._max_rows(), scroll=scroll)
        m.ensure_visible()
        self.s.stack[-1] = (page, sel, m.scroll)

    def _max_rows(self) -> int:
        lay = self.layout.pause_menu_list if self.s.mode == "pause" else self.layout.interaction_menu
        return lay.max_rows

    def _handle(self, key: Key) -> None:
        s = self.s
        if s.mode == "loading":
            return
        if s.mode == "alert":
            if key is Key.MENU_ACCEPT:
                s.mode = "loading"
                s.loading_until = self._now() + self.load_time_s
                s.stack.clear()
            elif key is Key.MENU_BACK:
                s.mode = "pause"
            return
        if s.mode == "freemode":
            if key is Key.INTERACTION_MENU:
                s.mode = "interaction"
                s.stack = [("Interaction Menu", 0, 0)]
            elif key is Key.PAUSE:
                s.mode = "pause"
                s.pause_tab = 0
                s.pause_focus_list = False
                s.stack = []
            return
        if s.mode == "interaction":
            if key is Key.INTERACTION_MENU:
                s.mode, s.stack = "freemode", []
            elif key is Key.MENU_BACK:
                s.stack.pop()
                if not s.stack:
                    s.mode = "freemode"
            elif key in (Key.MENU_UP, Key.MENU_DOWN):
                self._set_sel(self._page()[1] + (1 if key is Key.MENU_DOWN else -1))
            elif key is Key.MENU_ACCEPT:
                self._accept()
            return
        if s.mode == "pause":
            if not s.pause_focus_list:
                if key is Key.TAB_RIGHT:
                    s.pause_tab = (s.pause_tab + 1) % len(PAUSE_TABS)
                elif key is Key.TAB_LEFT:
                    s.pause_tab = (s.pause_tab - 1) % len(PAUSE_TABS)
                elif key is Key.MENU_ACCEPT and PAUSE_TABS[s.pause_tab] in PAGES:
                    s.pause_focus_list = True
                    s.stack = [(PAUSE_TABS[s.pause_tab], 0, 0)]
                elif key in (Key.PAUSE, Key.MENU_BACK):
                    s.mode = "freemode"
                return
            if key is Key.MENU_BACK:
                s.stack.pop()
                if not s.stack:
                    s.pause_focus_list = False
            elif key in (Key.MENU_UP, Key.MENU_DOWN):
                self._set_sel(self._page()[1] + (1 if key is Key.MENU_DOWN else -1))
            elif key is Key.MENU_ACCEPT:
                page, sel, _ = self._page()
                label = PAGES[page][sel]
                if label in PAGES:
                    s.stack.append((label, 0, 0))
                elif page == "Find New Session":
                    s.mode = "alert"
                    s.requested.append(f"session:{label}")

    def _accept(self) -> None:
        s = self.s
        page, sel, _ = self._page()
        label = PAGES[page][sel]
        if label in PAGES:
            s.stack.append((label, 0, 0))
            return
        if page == "Snacks" and s.snacks.get(label, 0) > 0:
            s.snacks[label] -= 1
            s.health = min(1.0, s.health + {"EgoChaser": 0.2, "P's & Q's": 0.1}.get(label, 0.05))
        elif page == "Body Armor" and s.armor_items.get(label, 0) > 0:
            s.armor_items[label] -= 1
            s.armor = 1.0
        elif page == "SecuroServ CEO" and label == "Register as a CEO":
            s.org = "ceo"
        elif page == "SecuroServ CEO" and label == "Retire":
            s.org = "none"
        s.requested.append(label)

    # -- output ---------------------------------------------------------------------------
    def _menu_for_render(self, pause: bool) -> SyntheticMenu | None:
        if not self.s.stack:
            return None
        page, sel, scroll = self._page()
        right: dict[int, str] = {}
        counts = self.s.snacks if page == "Snacks" else self.s.armor_items if page == "Body Armor" else {}
        for i, label in enumerate(PAGES[page]):
            if label in counts:
                right[i] = f"{counts[label]}/30"
        return SyntheticMenu(
            page,
            PAGES[page],
            sel,
            max_rows=self._max_rows(),
            right_text=right,
            scroll=scroll,
            focused=not pause or self.s.pause_focus_list,
            banner=not pause,
        )

    def snapshot_hud(self) -> SyntheticHud:
        s = self.s
        self._flush_pending()
        if s.mode == "loading" and self._now() >= s.loading_until:
            s.mode = "freemode"
            s.session = "invite_only"
        seed = 7 + (self._frame_id % 6 if self.animate else 0)
        hud = SyntheticHud(health=s.health, armor=s.armor, wanted=s.wanted, objective=s.objective, seed=seed)
        if s.mode == "interaction":
            hud.menu = self._menu_for_render(pause=False)
        elif s.mode == "pause":
            hud.pause = SyntheticPause(PAUSE_TABS, s.pause_tab, self._menu_for_render(pause=True))
        elif s.mode == "alert":
            hud = SyntheticHud(
                health=None, alert_lines=["Are you sure you want to find a new session?", "Yes   No"]
            )
        elif s.mode == "loading":
            hud = SyntheticHud(health=None, black_screen=True, spinner=True, spinner_text="Loading")
        return hud

    def grab(self) -> Frame | None:
        with self._lock:
            now = self._now()
            if self._last_frame is not None and any(a <= now < b for a, b in self.stall_windows):
                return self._last_frame  # frozen capture: same frame_id again
            hud = self.snapshot_hud()
            img, regions = render(hud, self.layout, self.size)
            self.last_regions = regions
            self._recent.append((img, regions))
            self._frame_id += 1
            self._last_frame = Frame(img, now, self._frame_id, "sim")
            return self._last_frame

    def regions_for(self, image: ImageBGR) -> list[TextRegion]:
        """Text the simulator drew into *this* frame (not merely the latest one)."""
        with self._lock:
            for img, regions in reversed(self._recent):
                if img is image:
                    return regions
            return self.last_regions
