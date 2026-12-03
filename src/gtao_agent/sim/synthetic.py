"""Synthetic HUD renderer - SYNTHETIC test fixtures only.

Draws a GTA-*like* HUD (not GTA art, not GTA fonts) at the positions given by a
``HudLayout`` so the perception pipeline can be exercised end-to-end in CI.  Passing
on these frames proves the algorithms and plumbing, *not* accuracy on real captures.
Fixture sets written from here are always tagged ``"origin": "synthetic"``.
"""

from __future__ import annotations

import functools
import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np

from gtao_agent.capture.base import ImageBGR
from gtao_agent.perception.layout import HudLayout, MenuLayout, PixelRect

FONT = cv2.FONT_HERSHEY_SIMPLEX
WHITE = (240, 240, 240)
BLACK = (10, 10, 10)
PURPLE_ROUTE = (200, 60, 170)
YELLOW_ROUTE = (60, 200, 240)


@dataclass
class SyntheticMenu:
    title: str
    items: list[str]
    selected: int = 0  # absolute index into items
    max_rows: int = 10
    right_text: dict[int, str] = field(default_factory=dict)  # e.g. snack counts
    scroll: int = 0  # first visible absolute index (GTA-style: moves only when needed)
    focused: bool = True  # pause-menu lists show no highlight while the tab bar has focus
    banner: bool = True

    def ensure_visible(self) -> None:
        if self.selected < self.scroll:
            self.scroll = self.selected
        elif self.selected >= self.scroll + self.max_rows:
            self.scroll = self.selected - self.max_rows + 1

    def visible(self) -> list[tuple[int, str]]:
        self.ensure_visible()
        s = self.scroll
        return list(enumerate(self.items))[s : s + self.max_rows]


@dataclass
class SyntheticPause:
    tabs: list[str]
    selected_tab: int = 0
    menu: SyntheticMenu | None = None


@dataclass
class SyntheticHud:
    health: float | None = 1.0  # None hides the HUD (bars + minimap)
    armor: float = 0.0
    low_health_red: bool = False
    wanted: int = 0
    spinner: bool = False
    spinner_text: str = "Saving"
    route_heading_deg: float | None = None
    route_color: str = "purple"
    objective: str = ""
    menu: SyntheticMenu | None = None
    pause: SyntheticPause | None = None
    alert_lines: list[str] | None = None
    black_screen: bool = False
    seed: int = 0
    dark_background: bool = False


@dataclass
class TextRegion:
    rect: PixelRect
    text: str


def _background(w: int, h: int, seed: int, dark: bool) -> ImageBGR:
    return _background_cached(w, h, seed, dark).copy()


@functools.lru_cache(maxsize=16)
def _background_cached(w: int, h: int, seed: int, dark: bool) -> ImageBGR:
    rng = np.random.default_rng(seed)
    base = 40 if dark else 120
    span = 40 if dark else 110
    gy = np.linspace(0, 1, h, dtype=np.float32)[:, None]
    gx = np.linspace(0, 1, w, dtype=np.float32)[None, :]
    img = np.zeros((h, w, 3), np.float32)
    for c in range(3):
        img[:, :, c] = base + span * (0.5 * gy + 0.3 * gx * (c + 1) / 3)
    out = np.clip(img, 0, 255).astype(np.uint8)
    for _ in range(25):  # scene clutter
        x, y = int(rng.integers(0, w)), int(rng.integers(0, h // 2))
        cw, ch = int(rng.integers(20, 200)), int(rng.integers(20, 200))
        col = tuple(int(v) for v in rng.integers(base - 20, base + span, 3))
        cv2.rectangle(out, (x, y), (x + cw, y + ch), col, -1)
    noise = rng.integers(-6, 7, out.shape, dtype=np.int16)
    return np.clip(out.astype(np.int16) + noise, 0, 255).astype(np.uint8)


def _text(
    img: ImageBGR, text: str, org: tuple[int, int], scale: float, color: tuple[int, int, int], outline: bool
) -> None:
    th = max(1, round(scale * 2))
    if outline:
        cv2.putText(img, text, org, FONT, scale, BLACK, th + 3, cv2.LINE_AA)
    cv2.putText(img, text, org, FONT, scale, color, th, cv2.LINE_AA)


def _star(img: ImageBGR, cx: int, cy: int, r: int, lit: bool) -> None:
    pts = []
    for k in range(10):
        ang = -math.pi / 2 + k * math.pi / 5
        rr = r if k % 2 == 0 else r * 0.45
        pts.append((cx + rr * math.cos(ang), cy + rr * math.sin(ang)))
    poly = np.array(pts, np.int32)
    if lit:
        cv2.fillPoly(img, [poly], WHITE, cv2.LINE_AA)
    else:
        cv2.polylines(img, [poly], True, (70, 70, 70), 1, cv2.LINE_AA)


def _draw_menu(img: ImageBGR, m: SyntheticMenu, L: MenuLayout, regions: list[TextRegion]) -> None:
    h, w = img.shape[:2]
    x, mw = round(L.x * w), round(L.width * w)
    if m.banner:
        banner_top = round((L.title_y - 0.065) * h)
        cv2.rectangle(img, (x, banner_top), (x + mw, round(L.title_y * h) - 1), (160, 90, 30), -1)
    # title bar
    ty, th = round(L.title_y * h), round(L.title_h * h)
    cv2.rectangle(img, (x, ty), (x + mw, ty + th), BLACK, -1)
    counter = f"{m.selected + 1}/{len(m.items)}"
    scale = L.row_h * h / 52
    _text(img, m.title, (x + 8, ty + int(th * 0.72)), scale, WHITE, False)
    (cw, _), _ = cv2.getTextSize(counter, FONT, scale, 1)
    _text(img, counter, (x + mw - cw - 8, ty + int(th * 0.72)), scale, WHITE, False)
    regions.append(TextRegion(PixelRect(x, ty, mw, th), f"{m.title} {counter}"))
    rh = L.row_h * h
    for vis_i, (abs_i, label) in enumerate(m.visible()):
        ry = round(L.rows_top * h + vis_i * rh)
        rr = PixelRect(x, ry, mw, max(1, round(rh) - 1))
        roi = img[rr.y : rr.y2, rr.x : rr.x2]
        if abs_i == m.selected and m.focused:
            roi[:] = (235, 235, 235)
            color = BLACK
        else:
            roi[:] = (roi.astype(np.float32) * 0.22).astype(np.uint8)
            color = WHITE
        _text(img, label, (x + 8, ry + int(rh * 0.7)), scale, color, False)
        full = label
        if abs_i in m.right_text:
            rt = m.right_text[abs_i]
            (rw, _), _ = cv2.getTextSize(rt, FONT, scale, 1)
            _text(img, rt, (x + mw - rw - 10, ry + int(rh * 0.7)), scale, color, False)
            full = f"{label} {rt}"
        regions.append(TextRegion(rr, full))


def render(
    state: SyntheticHud, layout: HudLayout | None = None, size: tuple[int, int] = (1920, 1080)
) -> tuple[ImageBGR, list[TextRegion]]:
    L = layout or HudLayout()
    w, h = size
    regions: list[TextRegion] = []
    if state.black_screen or state.alert_lines:
        img = np.full((h, w, 3), 4, np.uint8)
        if state.alert_lines:
            ar = L.alert_text.to_px(w, h)
            for i, line in enumerate(state.alert_lines):
                scale = ar.h / 45
                (tw, _), _ = cv2.getTextSize(line, FONT, scale, 2)
                y = ar.y + int(ar.h * 0.7) + i * int(ar.h * 1.1)
                _text(img, line, (ar.x + (ar.w - tw) // 2, y), scale, WHITE, False)
                regions.append(TextRegion(PixelRect(ar.x, y - int(ar.h * 0.7), ar.w, ar.h), line))
        if state.spinner:
            _draw_spinner(img, L, state.spinner_text, regions)
        return img, regions
    img = _background(w, h, state.seed, state.dark_background)

    if state.health is not None:
        mm = L.minimap.to_px(w, h)
        cv2.rectangle(img, (mm.x, mm.y), (mm.x2, mm.y2), (58, 66, 56), -1)
        rng = np.random.default_rng(state.seed + 1)
        for _ in range(6):
            p1 = (int(rng.integers(mm.x, mm.x2)), int(rng.integers(mm.y, mm.y2)))
            p2 = (int(rng.integers(mm.x, mm.x2)), int(rng.integers(mm.y, mm.y2)))
            cv2.line(img, p1, p2, (125, 125, 125), 3)
        px = mm.x + int(L.minimap_player[0] * mm.w)
        py = mm.y + int(L.minimap_player[1] * mm.h)
        if state.route_heading_deg is not None:
            color = PURPLE_ROUTE if state.route_color == "purple" else YELLOW_ROUTE
            a = math.radians(state.route_heading_deg)
            length = 0.35 * min(mm.w, mm.h)
            ex, ey = px + length * math.sin(a), py - length * math.cos(a)
            cv2.line(img, (px, py), (int(ex), int(ey)), color, 4, cv2.LINE_AA)
        cv2.fillPoly(img, [np.array([(px, py - 7), (px - 5, py + 5), (px + 5, py + 5)], np.int32)], WHITE)
        _bar(
            img,
            L.health.rect.to_px(w, h),
            state.health,
            L.health.filled_bgr[1 if state.low_health_red else 0],
            L.health.empty_bgr[1 if state.low_health_red else 0],
        )
        _bar(img, L.armor.rect.to_px(w, h), state.armor, L.armor.filled_bgr[0], L.armor.empty_bgr[0])

    wr = L.wanted.to_px(w, h)
    slot_w = wr.w / L.wanted_slots
    if state.wanted > 0:
        for i in range(L.wanted_slots):
            cx = int(wr.x + slot_w * (i + 0.5))
            _star(
                img,
                cx,
                wr.y + wr.h // 2,
                int(min(slot_w, wr.h) * 0.42),
                lit=i >= L.wanted_slots - state.wanted,
            )

    if state.spinner:
        _draw_spinner(img, L, state.spinner_text, regions)

    if state.objective:
        orc = L.objective.to_px(w, h)
        scale = orc.h / 40
        (tw, _), _ = cv2.getTextSize(state.objective, FONT, scale, 2)
        org = (orc.x + (orc.w - tw) // 2, orc.y + int(orc.h * 0.72))
        _text(img, state.objective, org, scale, WHITE, True)
        regions.append(TextRegion(orc, state.objective))

    if state.menu is not None:
        _draw_menu(img, state.menu, L.interaction_menu, regions)
    if state.pause is not None:
        _draw_pause(img, state.pause, L, regions)
    return img, regions


def _draw_pause(img: ImageBGR, p: SyntheticPause, L: HudLayout, regions: list[TextRegion]) -> None:
    h, w = img.shape[:2]
    img[:] = (img.astype(np.float32) * 0.35).astype(np.uint8)
    tr = L.pause_tabs.to_px(w, h)
    tab_w = tr.w // max(1, len(p.tabs))
    scale = tr.h / 50
    for i, name in enumerate(p.tabs):
        x0 = tr.x + i * tab_w
        sel = i == p.selected_tab
        cv2.rectangle(
            img, (x0 + 2, tr.y), (x0 + tab_w - 3, tr.y2), (235, 235, 235) if sel else (25, 25, 25), -1
        )
        (tw, _), _ = cv2.getTextSize(name, FONT, scale, 1)
        _text(
            img, name, (x0 + (tab_w - tw) // 2, tr.y + int(tr.h * 0.7)), scale, BLACK if sel else WHITE, False
        )
        regions.append(TextRegion(PixelRect(x0 + 2, tr.y, tab_w - 5, tr.h), name))
    if p.menu is not None:
        _draw_menu(img, p.menu, L.pause_menu_list, regions)


def _bar(
    img: ImageBGR, r: PixelRect, fill: float, filled: tuple[int, int, int], empty: tuple[int, int, int]
) -> None:
    cv2.rectangle(img, (r.x, r.y), (r.x2 - 1, r.y2 - 1), empty, -1)
    fx = r.x + round(max(0.0, min(1.0, fill)) * r.w)
    if fx > r.x:
        cv2.rectangle(img, (r.x, r.y), (fx - 1, r.y2 - 1), filled, -1)


def _draw_spinner(img: ImageBGR, L: HudLayout, text: str, regions: list[TextRegion]) -> None:
    h, w = img.shape[:2]
    sr = L.spinner.to_px(w, h)
    rad = int(sr.h * 0.35)
    cx, cy = sr.x2 - rad - 10, sr.y + sr.h // 2
    cv2.ellipse(img, (cx, cy), (rad, rad), 0, 0, 290, WHITE, max(2, rad // 4), cv2.LINE_AA)
    scale = sr.h / 75
    (tw, _), _ = cv2.getTextSize(text, FONT, scale, 1)
    _text(img, text, (cx - rad - 12 - tw, cy + int(sr.h * 0.12)), scale, WHITE, False)
    regions.append(TextRegion(PixelRect(cx - rad - 12 - tw, sr.y, tw, sr.h), text))


def write_fixture_set(root: Path, states: list[SyntheticHud], layout: HudLayout | None = None) -> Path:
    """Render ``states`` to PNGs + a manifest tagged ``origin: synthetic``."""
    root.mkdir(parents=True, exist_ok=True)
    frames = []
    for i, st in enumerate(states):
        img, _ = render(st, layout)
        name = f"{i:04d}.png"
        cv2.imwrite(str(root / name), img)
        labels = asdict(st)
        labels.pop("menu")
        if st.menu is not None:
            labels["menu"] = {
                "title": st.menu.title,
                "selected_abs": st.menu.selected,
                "items": st.menu.items,
            }
        frames.append({"file": name, "labels": labels})
    (root / "manifest.json").write_text(
        json.dumps({"origin": "synthetic", "frames": frames}, indent=1), encoding="utf-8"
    )
    return root
