"""Tiny JSON-file store under data/projects/<id>/."""
from __future__ import annotations

import json
import os
import re
import tempfile
from pathlib import Path

from .config import Settings
from .schema import Analysis, Project

_ID = re.compile(r"^[a-z0-9]{6,32}$")


class NotFound(KeyError):
    pass


class Store:
    def __init__(self, settings: Settings):
        self.root = settings.data_dir / "projects"
        self.root.mkdir(parents=True, exist_ok=True)

    def project_dir(self, pid: str) -> Path:
        if not _ID.match(pid):
            raise NotFound(pid)
        return self.root / pid

    @staticmethod
    def _write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)

    def save_project(self, p: Project) -> None:
        self._write(self.project_dir(p.id) / "project.json", p.model_dump_json(indent=2))

    def load_project(self, pid: str) -> Project:
        f = self.project_dir(pid) / "project.json"
        if not f.exists():
            raise NotFound(pid)
        return Project.model_validate_json(f.read_text(encoding="utf-8"))

    def list_projects(self) -> list[Project]:
        out = []
        for d in self.root.iterdir():
            f = d / "project.json"
            if f.exists():
                try:
                    out.append(Project.model_validate_json(f.read_text(encoding="utf-8")))
                except Exception:
                    continue
        return sorted(out, key=lambda p: -p.created_at)

    def save_analysis(self, a: Analysis, raw_text: str | None = None) -> None:
        d = self.project_dir(a.project_id) / "analyses"
        self._write(d / f"{a.id}.json", a.model_dump_json(indent=2))
        if raw_text is not None:
            self._write(d / f"{a.id}.raw.txt", raw_text)

    def load_analysis(self, pid: str, aid: str) -> Analysis:
        if not _ID.match(aid):
            raise NotFound(aid)
        f = self.project_dir(pid) / "analyses" / f"{aid}.json"
        if not f.exists():
            raise NotFound(aid)
        return Analysis.model_validate_json(f.read_text(encoding="utf-8"))

    def list_analyses(self, pid: str) -> list[Analysis]:
        d = self.project_dir(pid) / "analyses"
        if not d.exists():
            return []
        out = [Analysis.model_validate_json(f.read_text(encoding="utf-8")) for f in d.glob("*.json")]
        return sorted(out, key=lambda a: a.created_at)
