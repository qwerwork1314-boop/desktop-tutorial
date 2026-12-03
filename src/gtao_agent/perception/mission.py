"""Mission-screen perception: what kind of screen is showing, and what it says.

One ``MissionPerception.read`` call classifies a frame as loading / cutscene / phone
call / job lobby / title card / mission passed / mission failed / gameplay / unknown and
extracts the text the heist workflow acts on (objective line, help text, shard text,
lobby rows, results lines and payout).  Cheap pixel detectors run first; OCR reads only
a handful of single-line regions in one batched call.

Every region, colour and keyword here is UNVERIFIED against real GTA Online captures:
the keywords live in ``ScreenVocabulary`` so they can be corrected (or localised) without
touching the logic.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from enum import StrEnum

import cv2
import numpy as np

from gtao_agent.capture.base import Frame, ImageBGR
from gtao_agent.perception import detectors as det
from gtao_agent.perception.layout import HsvRange, HudLayout, PixelRect
from gtao_agent.perception.menu import detect_menu_rows, normalize_label, split_title
from gtao_agent.perception.minimap import minimap_crop
from gtao_agent.perception.ocr import OcrBackend, OcrResult, crop, read_regions


class ScreenKind(StrEnum):
    LOADING = "loading"
    CUTSCENE = "cutscene"
    PHONE = "phone"
    LOBBY = "lobby"
    TITLE_CARD = "title_card"
    PASSED = "passed"
    FAILED = "failed"
    GAMEPLAY = "gameplay"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class ScreenVocabulary:
    """Keywords matched case-insensitively (UNVERIFIED wording; English UI assumed)."""

    passed: tuple[str, ...] = ("mission passed", "passed")
    failed: tuple[str, ...] = ("mission failed", "failed")
    lobby_start: tuple[str, ...] = ("start mission", "play", "start")
    continue_: tuple[str, ...] = ("continue",)
    quick_restart: tuple[str, ...] = ("quick restart",)
    restart: tuple[str, ...] = ("restart",)
    quit: tuple[str, ...] = ("quit", "abort")


@dataclass(frozen=True)
class RadarBlip:
    bearing_deg: float
    distance_norm: float


@dataclass(frozen=True)
class MissionScreen:
    kind: ScreenKind
    t: float
    frame_id: int
    shard: str = ""
    shard_sub: str = ""
    objective: str = ""
    help: str = ""
    phone: str = ""
    menu_title: str = ""
    menu_rows: tuple[str, ...] = ()
    menu_selected: int | None = None
    result_lines: tuple[str, ...] = ()
    payout: int | None = None
    hud_visible: bool = False
    wanted: int = 0
    health: float | None = None
    altimeter: bool = False
    enemies: tuple[RadarBlip, ...] = ()
    police: tuple[RadarBlip, ...] = ()
    reticle_locked: bool = False
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def in_mission(self) -> bool:
        """Objective text is only shown inside a mission (freemode has none)."""
        return self.kind is ScreenKind.GAMEPLAY and bool(self.objective)

    @property
    def state_key(self) -> tuple[str, ...]:
        """Identity of the screen for "did anything change?" checks; ignores HUD noise."""
        return (
            self.kind.value,
            normalize_label(self.objective),
            normalize_label(self.help),
            normalize_label(self.shard),
            normalize_label(self.menu_title),
            str(self.menu_selected),
        )

    def summary(self) -> str:
        parts = [self.kind.value]
        for name in ("shard", "objective", "help", "menu_title", "phone"):
            value = getattr(self, name)
            if value:
                parts.append(f"{name}={value!r}")
        return " ".join(parts)


_MONEY = re.compile(r"\$\s?([0-9][0-9,\.]*)")


def parse_payout(lines: tuple[str, ...] | list[str]) -> int | None:
    """Cash amount from results lines ('Cash $500,000' -> 500000); prefers a 'cash' line."""
    best: int | None = None
    for line in sorted(lines, key=lambda s: "cash" not in s.lower()):
        m = _MONEY.search(line)
        if m:
            digits = re.sub(r"[^0-9]", "", m.group(1))
            if digits:
                best = int(digits)
                break
    return best


def _plausible(r: OcrResult, min_conf: float = 0.3) -> str:
    """Drop low-confidence reads (scene texture that slipped through as "text")."""
    text = r.text.strip()
    if not text or (0 <= r.confidence < min_conf):
        return ""
    return text


def contains_any(text: str, words: tuple[str, ...]) -> bool:
    t = normalize_label(text)
    return any(normalize_label(w) in t for w in words if w)


def letterbox(image: ImageBGR, frac: float, max_v: int = 14) -> bool:
    """Cinematic bars: top and bottom bands black, the middle not."""
    h = image.shape[0]
    band = max(2, round(h * frac * 0.8))
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    top, bottom = grey[:band], grey[h - band :]
    middle = grey[h // 3 : 2 * h // 3]
    return float(top.mean()) < max_v and float(bottom.mean()) < max_v and float(middle.mean()) > 3 * max_v


def radar_blips(
    image: ImageBGR, layout: HudLayout, ranges: list[HsvRange], min_area: int = 6
) -> tuple[RadarBlip, ...]:
    """Small round blobs of the given colours on the radar (enemies, police)."""
    roi, _ = minimap_crop(image, layout)
    if roi.size == 0:
        return ()
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    mask: np.ndarray = np.zeros(roi.shape[:2], np.uint8)
    for lo, hi in ranges:
        mask = cv2.bitwise_or(mask, cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8)))
    n, _, stats, cents = cv2.connectedComponentsWithStats(mask)
    px = layout.minimap_player[0] * roi.shape[1]
    py = layout.minimap_player[1] * roi.shape[0]
    half = min(roi.shape[:2]) / 2
    out = []
    for i in range(1, n):
        if stats[i, cv2.CC_STAT_AREA] < min_area:
            continue
        cx, cy = cents[i]
        dx, dy = cx - px, cy - py
        out.append(
            RadarBlip((math.degrees(math.atan2(dx, -dy)) + 180) % 360 - 180, math.hypot(dx, dy) / half)
        )
    return tuple(sorted(out, key=lambda b: b.distance_norm))


def reticle_locked(image: ImageBGR, layout: HudLayout, min_frac: float = 0.15) -> bool:
    """The game's own lock-on turns the reticle red over a hostile target."""
    h, w = image.shape[:2]
    roi = crop(image, layout.mission.reticle.to_px(w, h))
    if roi.size == 0:
        return False
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    red = cv2.inRange(hsv, np.array((0, 150, 150), np.uint8), np.array((8, 255, 255), np.uint8))
    red2 = cv2.inRange(hsv, np.array((172, 150, 150), np.uint8), np.array((180, 255, 255), np.uint8))
    return float(((red > 0) | (red2 > 0)).mean()) >= min_frac


class MissionPerception:
    def __init__(
        self,
        layout: HudLayout,
        ocr: OcrBackend | None,
        vocab: ScreenVocabulary | None = None,
        mission_titles: tuple[str, ...] = (),
    ) -> None:
        self.layout = layout
        self.ocr = ocr
        self.vocab = vocab or ScreenVocabulary()
        self.mission_titles = mission_titles

    def _rects(self, image: ImageBGR) -> dict[str, PixelRect]:
        h, w = image.shape[:2]
        m, L = self.layout.mission, self.layout
        return {
            "shard": m.shard.to_px(w, h),
            "shard_sub": m.shard_sub.to_px(w, h),
            "objective": L.objective.to_px(w, h),
            "help": L.help_text.to_px(w, h),
            "phone": m.phone.to_px(w, h),
            "alert": L.alert_text.to_px(w, h),
        }

    def _results_rects(self, image: ImageBGR) -> list[PixelRect]:
        h, w = image.shape[:2]
        r = self.layout.mission.results_lines.to_px(w, h)
        n = self.layout.mission.results_line_count
        lh = r.h / n
        return [PixelRect(r.x, round(r.y + i * lh), r.w, max(1, round(lh))) for i in range(n)]

    def read(self, frame: Frame) -> MissionScreen:
        img, L = frame.image, self.layout
        black = det.classify_screen(img).is_black
        spinner = det.detect_spinner(img, L).visible
        bar = det.read_bar(img, L.health)
        hud = bar is not None
        base = MissionScreen(
            ScreenKind.UNKNOWN,
            frame.t,
            frame.frame_id,
            hud_visible=hud,
            health=bar.fill if bar else None,
        )
        if black:
            return replace(base, kind=ScreenKind.LOADING, notes=("spinner",) if spinner else ())

        texts: dict[str, str] = {}
        rects = self._rects(img)
        menu_rects, menu_sel = detect_menu_rows(img, L.mission.job_menu)
        names = list(rects)
        # on-scene text (objective, shards, help, results) and menu text are read with
        # different binarisation: see ``read_regions(overlay=...)``
        overlay_regions = [rects[n] for n in names] + self._results_rects(img)
        menu_title = ""
        menu_rows: tuple[str, ...] = ()
        result_lines: tuple[str, ...] = ()
        if self.ocr is not None:
            out = read_regions(self.ocr, img, overlay_regions, overlay=True)
            for i, n in enumerate(names):
                texts[n] = _plausible(out[i])
            result_lines = tuple(t for o in out[len(names) :] if (t := _plausible(o)))
            if menu_rects:
                h, w = img.shape[:2]
                jm = L.mission.job_menu
                title_rect = PixelRect(
                    round(jm.x * w), round(jm.title_y * h), round(jm.width * w), round(jm.title_h * h)
                )
                mout = read_regions(self.ocr, img, [title_rect, *menu_rects])
                menu_title = split_title(mout[0].text)[0]
                rows = [o.text.strip() for o in mout[1:]]
                # the darkened backdrop below a short list also passes as "dark rows":
                # trailing rows without text are not options
                while len(rows) > 1 and not rows[-1] and len(rows) - 1 != menu_sel:
                    rows.pop()
                menu_rows = tuple(rows)

        shard = texts.get("shard", "")
        common = replace(
            base,
            shard=shard,
            shard_sub=texts.get("shard_sub", ""),
            objective=texts.get("objective", ""),
            help=texts.get("help", ""),
            phone=texts.get("phone", ""),
            menu_title=menu_title,
            menu_rows=menu_rows,
            menu_selected=menu_sel if menu_rects else None,
            result_lines=result_lines,
            payout=parse_payout(result_lines),
            wanted=det.count_wanted_stars(img, L) if hud else 0,
        )
        v = self.vocab
        if shard and contains_any(shard, v.failed) and not contains_any(shard, v.passed[:1]):
            return replace(common, kind=ScreenKind.FAILED)
        if shard and contains_any(shard, v.passed):
            return replace(common, kind=ScreenKind.PASSED)
        if menu_rects and menu_title:
            return replace(common, kind=ScreenKind.LOBBY)
        if letterbox(img, L.mission.letterbox_frac):
            return replace(common, kind=ScreenKind.CUTSCENE)
        if shard and self._is_title(shard):
            return replace(common, kind=ScreenKind.TITLE_CARD)
        if hud:
            return replace(
                common,
                kind=ScreenKind.PHONE if texts.get("phone") else ScreenKind.GAMEPLAY,
                altimeter=read_altimeter_safe(img, L),
                enemies=radar_blips(img, L, L.mission.enemy_hsv),
                police=radar_blips(img, L, L.mission.police_hsv),
                reticle_locked=reticle_locked(img, L),
            )
        notes = (f"alert={texts['alert']!r}",) if texts.get("alert") else ()
        return replace(common, notes=notes)

    def _is_title(self, text: str) -> bool:
        if not self.mission_titles:
            return True  # any centre text without HUD and without passed/failed
        t = normalize_label(text)
        return any(
            normalize_label(title) in t or t in normalize_label(title) for title in self.mission_titles
        )


def read_altimeter_safe(image: ImageBGR, layout: HudLayout) -> bool:
    from gtao_agent.perception.minimap import read_altimeter

    return read_altimeter(image, layout) is not None
