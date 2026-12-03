"""HUD layout profile: normalized regions + reference colours.

Default values approximate GTA V's 16:9 HUD at the default safe-zone.  They are
UNVERIFIED against real captures - run ``gtao-agent calibrate --image <capture.png>``
to render the regions over your own screenshot and adjust a JSON profile.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from gtao_agent.status import Verification


@dataclass(frozen=True)
class PixelRect:
    x: int
    y: int
    w: int
    h: int

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h


class NRect(BaseModel):
    """Normalized rectangle (fractions of frame width/height)."""

    x: float
    y: float
    w: float
    h: float

    def to_px(self, width: int, height: int) -> PixelRect:
        x = round(self.x * width)
        y = round(self.y * height)
        return PixelRect(x, y, max(1, round(self.w * width)), max(1, round(self.h * height)))


BGR = tuple[int, int, int]


class BarSpec(BaseModel):
    rect: NRect
    filled_bgr: list[BGR]  # any of these counts as "filled" (e.g. health turns red when low)
    empty_bgr: list[BGR]
    tolerance: float = 60.0  # max colour distance to match a reference


class MenuLayout(BaseModel):
    x: float
    width: float
    title_y: float  # sub-header bar (page title)
    title_h: float
    rows_top: float
    row_h: float
    max_rows: int = 10
    selected_min_v: int = 190  # selected row is drawn on a white background
    row_max_v: int = 120  # unselected rows are dark translucent


class FingerprintLayout(BaseModel):
    """Cayo Perico fingerprint cloner screen (UNVERIFIED positions)."""

    target: NRect = NRect(x=0.560, y=0.180, w=0.220, h=0.640)  # full target print (right)
    clone: NRect = NRect(x=0.220, y=0.180, w=0.220, h=0.640)  # 8 cyclable strips (left)
    selector: NRect = NRect(x=0.205, y=0.180, w=0.008, h=0.640)  # bright marker beside the selected strip
    rows: int = 8
    variants: int = 8


HsvRange = tuple[tuple[int, int, int], tuple[int, int, int]]


class MissionLayout(BaseModel):
    """Mission UI regions and colours (UNVERIFIED positions: calibrate on real captures).

    ``shard`` is the large centre text used for MISSION PASSED / MISSION FAILED and the
    mission title card; ``job_menu`` is the list menu of the mission lobby and of the
    post-failure options (Quick Restart / Restart / Quit)."""

    shard: NRect = NRect(x=0.280, y=0.300, w=0.440, h=0.090)
    shard_sub: NRect = NRect(x=0.280, y=0.400, w=0.440, h=0.040)
    results_lines: NRect = NRect(x=0.330, y=0.470, w=0.340, h=0.200)
    results_line_count: int = 5
    phone: NRect = NRect(x=0.780, y=0.520, w=0.170, h=0.040)  # caller name on the phone
    #: kept clear of the centre shard regions so one OCR crop never holds both
    job_menu: MenuLayout = MenuLayout(
        x=0.030, width=0.240, title_y=0.250, title_h=0.035, rows_top=0.285, row_h=0.035, max_rows=8
    )
    reticle: NRect = NRect(x=0.4925, y=0.4875, w=0.0150, h=0.0250)
    letterbox_frac: float = 0.09  # cutscene bars: this fraction of the height, top and bottom
    enemy_hsv: list[HsvRange] = Field(
        default_factory=lambda: [((0, 150, 150), (8, 255, 255)), ((172, 150, 150), (180, 255, 255))]
    )
    police_hsv: list[HsvRange] = Field(default_factory=lambda: [((100, 150, 150), (125, 255, 255))])


class HudLayout(BaseModel):
    name: str = "gta5_16x9_default"
    verification: Verification = Verification.UNVERIFIED
    aspect: float = 16 / 9
    minimap: NRect = NRect(x=0.0145, y=0.773, w=0.141, h=0.170)
    #: player arrow position inside the minimap (fractions of minimap rect)
    minimap_player: tuple[float, float] = (0.5, 0.62)
    #: aircraft altimeter bar drawn at the minimap's left edge (fractions of minimap rect)
    altimeter: NRect = NRect(x=0.0, y=0.0, w=0.035, h=1.0)
    #: objective blip colours (HSV ranges): yellow mission blip, green pickup/destination
    blip_hsv: list[tuple[tuple[int, int, int], tuple[int, int, int]]] = Field(
        default_factory=lambda: [
            ((18, 120, 150), (32, 255, 255)),
            ((50, 120, 120), (75, 255, 255)),
        ]
    )
    health: BarSpec = BarSpec(
        rect=NRect(x=0.0150, y=0.9480, w=0.0690, h=0.0074),
        filled_bgr=[(93, 173, 100), (60, 60, 190)],
        empty_bgr=[(36, 66, 40), (30, 30, 80)],
    )
    armor: BarSpec = BarSpec(
        rect=NRect(x=0.0860, y=0.9480, w=0.0345, h=0.0074),
        filled_bgr=[(229, 182, 93)],
        empty_bgr=[(88, 70, 38)],
    )
    wanted: NRect = NRect(x=0.832, y=0.075, w=0.155, h=0.040)
    wanted_slots: int = 5
    spinner: NRect = NRect(x=0.840, y=0.925, w=0.150, h=0.055)
    objective: NRect = NRect(x=0.200, y=0.890, w=0.600, h=0.045)
    help_text: NRect = NRect(x=0.010, y=0.010, w=0.280, h=0.120)
    route_hsv: list[tuple[tuple[int, int, int], tuple[int, int, int]]] = Field(
        default_factory=lambda: [
            ((130, 80, 120), (165, 255, 255)),  # purple waypoint route
            ((18, 120, 150), (32, 255, 255)),  # yellow mission route
        ]
    )
    fingerprint: FingerprintLayout = Field(default_factory=FingerprintLayout)
    mission: MissionLayout = Field(default_factory=MissionLayout)
    interaction_menu: MenuLayout = MenuLayout(
        x=0.0145, width=0.225, title_y=0.105, title_h=0.0296, rows_top=0.1346, row_h=0.0296
    )
    pause_tabs: NRect = NRect(x=0.165, y=0.105, w=0.670, h=0.032)
    alert_text: NRect = NRect(x=0.150, y=0.400, w=0.700, h=0.060)
    pause_menu_list: MenuLayout = MenuLayout(
        x=0.165, width=0.220, title_y=0.150, title_h=0.0296, rows_top=0.1800, row_h=0.0296, max_rows=14
    )

    @classmethod
    def load(cls, path: Path | None = None) -> HudLayout:
        if path is None:
            return cls()
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return cls.model_validate(data)

    def warn_aspect(self, width: int, height: int) -> str | None:
        actual = width / height
        if abs(actual - self.aspect) > 0.02:
            return (
                f"frame aspect {actual:.3f} differs from layout '{self.name}' ({self.aspect:.3f}); "
                "calibrate a profile for this resolution"
            )
        return None


@dataclass
class OverlayBox:
    rect: PixelRect
    label: str
    color: BGR = (0, 255, 255)
    extra: dict[str, Any] = field(default_factory=dict)
