"""Heist definitions loaded from ``data/heists/<id>.json`` (UNVERIFIED game facts)."""

from __future__ import annotations

import json
from functools import cache
from importlib import resources
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

Mode = Literal["on_foot", "vehicle", "aircraft"]


class MissionDef(BaseModel):
    id: str
    title: str
    kind: Literal["setup", "finale"] = "setup"
    timeout_s: float = 1800.0


class HeistDef(BaseModel):
    id: str
    name: str
    verification: str = "UNVERIFIED"
    notes: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)
    contact: str = ""
    #: how the player travels to a mission start in freemode (assumption)
    freemode_mode: Mode = "vehicle"
    #: where the player is when a mission begins (assumption; objectives correct it)
    mission_start_mode: Mode = "on_foot"
    missions: list[MissionDef]

    @property
    def titles(self) -> tuple[str, ...]:
        return tuple(m.title for m in self.missions)

    def mission(self, mission_id: str) -> MissionDef:
        for m in self.missions:
            if m.id == mission_id:
                return m
        raise KeyError(mission_id)

    def by_title(self, text: str) -> MissionDef | None:
        """Mission whose title appears in ``text`` (OCR of a title card / lobby / shard)."""
        from gtao_agent.perception.menu import normalize_label

        t = normalize_label(text)
        if not t:
            return None
        hits = [m for m in self.missions if normalize_label(m.title) in t]
        if hits:
            return max(hits, key=lambda m: len(m.title))
        from gtao_agent.perception.menu import fuzzy_index

        i = fuzzy_index([normalize_label(m.title) for m in self.missions], t, cutoff=0.8)
        return None if i is None else self.missions[i]


@cache
def load_heist(heist_id: str) -> HeistDef:
    raw = resources.files("gtao_agent").joinpath(f"data/heists/{heist_id}.json").read_text(encoding="utf-8")
    return HeistDef.model_validate(json.loads(raw))


def load_heist_file(path: Path) -> HeistDef:
    return HeistDef.model_validate(json.loads(path.read_text(encoding="utf-8")))


def available_heists() -> list[str]:
    root = resources.files("gtao_agent").joinpath("data/heists")
    return sorted(p.name.removesuffix(".json") for p in root.iterdir() if p.name.endswith(".json"))
