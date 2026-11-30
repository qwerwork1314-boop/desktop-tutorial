"""PerceptionEngine: frame -> HudObservation, and blackboard publishing.

Cheap detectors run every frame; OCR of the objective line is throttled because a
CPU Tesseract call costs tens of milliseconds.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from gtao_agent.capture.base import Frame
from gtao_agent.core.blackboard import Blackboard
from gtao_agent.perception import detectors as det
from gtao_agent.perception.layout import HudLayout, OverlayBox
from gtao_agent.perception.menu import MenuObservation, detect_menu_rows, parse_menu
from gtao_agent.perception.ocr import OcrBackend


@dataclass(frozen=True)
class HudObservation:
    t: float
    frame_id: int
    health: float | None
    armor: float | None
    wanted_level: int
    spinner: bool
    gps_heading_deg: float | None
    black_screen: bool
    menu_open: bool
    objective_text: str | None  # None = not read this frame (throttled)
    confidence: float
    timings_ms: dict[str, float] = field(default_factory=dict)
    overlay: tuple[OverlayBox, ...] = ()

    @property
    def hud_visible(self) -> bool:
        return self.health is not None


class PerceptionEngine:
    def __init__(self, layout: HudLayout, ocr: OcrBackend | None, objective_period_s: float = 0.5) -> None:
        self.layout = layout
        self.ocr = ocr
        self.objective_period_s = objective_period_s
        self._last_objective_t = -1e9

    def analyze(self, frame: Frame, want_overlay: bool = False) -> HudObservation:
        img, L = frame.image, self.layout
        timings: dict[str, float] = {}

        def timed(name: str, fn):  # type: ignore[no-untyped-def]
            t0 = time.perf_counter()
            out = fn()
            timings[name] = (time.perf_counter() - t0) * 1000
            return out

        screen = timed("screen", lambda: det.classify_screen(img))
        health = timed("health", lambda: det.read_bar(img, L.health))
        armor = timed("armor", lambda: det.read_bar(img, L.armor))
        wanted = timed("wanted", lambda: det.count_wanted_stars(img, L))
        spinner = timed("spinner", lambda: det.detect_spinner(img, L))
        heading = timed("gps", lambda: det.gps_heading(img, L)) if health is not None else None
        rows, sel = timed("menu", lambda: detect_menu_rows(img, L.interaction_menu))

        objective: str | None = None
        if (
            self.ocr is not None
            and health is not None
            and frame.t - self._last_objective_t >= self.objective_period_s
        ):
            self._last_objective_t = frame.t
            objective = timed(
                "objective_ocr", lambda: self.ocr.read_region(img, det.region_px(img, L.objective)).text
            )  # type: ignore[union-attr]

        conf = 0.0 if health is None else (health.confidence + (armor.confidence if armor else 0.0)) / 2
        overlay: tuple[OverlayBox, ...] = ()
        if want_overlay:
            boxes = [
                OverlayBox(det.region_px(img, L.minimap), "minimap", (255, 200, 0)),
                OverlayBox(
                    det.region_px(img, L.health.rect),
                    f"hp {health.fill:.2f}" if health else "hp ?",
                    (0, 255, 0),
                ),
                OverlayBox(
                    det.region_px(img, L.armor.rect),
                    f"ar {armor.fill:.2f}" if armor else "ar ?",
                    (255, 128, 0),
                ),
                OverlayBox(det.region_px(img, L.wanted), f"wanted {wanted}", (0, 0, 255)),
                OverlayBox(
                    det.region_px(img, L.spinner), "spinner" if spinner.visible else "", (255, 255, 255)
                ),
                OverlayBox(det.region_px(img, L.objective), "objective", (0, 255, 255)),
            ]
            boxes += [OverlayBox(r, "sel" if i == sel else "row", (0, 255, 255)) for i, r in enumerate(rows)]
            overlay = tuple(boxes)

        return HudObservation(
            t=frame.t,
            frame_id=frame.frame_id,
            health=health.fill if health else None,
            armor=armor.fill if armor else None,
            wanted_level=wanted,
            spinner=spinner.visible,
            gps_heading_deg=heading,
            black_screen=screen.is_black,
            menu_open=bool(rows),
            objective_text=objective,
            confidence=conf,
            timings_ms=timings,
            overlay=overlay,
        )

    def read_menu(self, frame: Frame, pause_menu: bool = False, read_rows: bool = True) -> MenuObservation:
        layout = self.layout.pause_menu_list if pause_menu else self.layout.interaction_menu
        return parse_menu(frame.image, layout, self.ocr, read_rows=read_rows)


def publish(bb: Blackboard, obs: HudObservation) -> None:
    """Write a HudObservation into the blackboard's player section."""
    changes: dict[str, object] = dict(
        health=obs.health,
        armor=obs.armor,
        wanted_level=obs.wanted_level if obs.hud_visible else bb.snapshot().player.wanted_level,
        minimap_visible=obs.hud_visible,
        gps_heading_deg=obs.gps_heading_deg,
        perception_confidence=obs.confidence,
    )
    if obs.objective_text is not None:
        changes["objective_text"] = obs.objective_text
    bb.update("player", **changes)
