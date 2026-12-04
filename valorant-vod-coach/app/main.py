"""FastAPI app. Run with `python -m app` (binds 127.0.0.1 only)."""
from __future__ import annotations

import hashlib
import logging
import shutil
import time
import uuid
from pathlib import Path
from typing import Literal, Optional

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from . import media
from .analysis import PlanError, Runner, make_plan
from .config import PROJECT_ROOT, Settings, get_settings
from .providers import PROVIDERS, get_provider
from .report import compare, to_json, to_markdown
from .schema import GroundTruthEvent, MatchMeta, Project, Segment
from .secrets_store import install_log_redaction, key_source, redact
from .store import NotFound, Store

log = logging.getLogger("vodcoach")
VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi"}


class ImportBody(BaseModel):
    path: str
    name: str = ""
    meta: MatchMeta = MatchMeta()
    short_import: bool = False


class SegmentBody(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    label: str = ""


class SegmentsBody(BaseModel):
    segments: list[SegmentBody]


class AnalyzeBody(BaseModel):
    provider: str
    model: Optional[str] = None
    mode: Optional[Literal["video", "frames"]] = None
    confirm: bool = False
    plan_token: str = ""
    mock_scenario: Optional[str] = None
    timeout_seconds: Optional[float] = Field(default=None, gt=0, le=1800)


class FlagBody(BaseModel):
    flag: Literal["", "correct", "wrong"]


class GroundTruthBody(BaseModel):
    events: list[GroundTruthEvent]


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    settings.ensure_dirs()
    install_log_redaction()
    store = Store(settings)
    runner = Runner(settings, store)

    app = FastAPI(title="VALORANT VOD Coach", docs_url=None, redoc_url=None, openapi_url=None)
    # Reject requests whose Host header is not loopback (DNS-rebinding guard).
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "[::1]", "testserver"])
    app.state.settings, app.state.store, app.state.runner = settings, store, runner

    @app.exception_handler(NotFound)
    async def _nf(_: Request, exc: NotFound):
        return JSONResponse({"detail": "找不到資料"}, status_code=404)

    @app.exception_handler(media.MediaError)
    async def _me(_: Request, exc: media.MediaError):
        return JSONResponse({"detail": redact(exc)}, status_code=400)

    # ------------------------------------------------------------ status
    @app.get("/api/status")
    def status():
        provs = []
        for name in PROVIDERS:
            p = get_provider(name, settings)
            provs.append({
                "name": name, "label": p.label, "is_mock": p.is_mock,
                "configured": p.configured(), "key_source": "n/a" if p.is_mock else key_source(name),
                "verified_with_real_api": False if not p.is_mock else None,
                "models": [{"id": m.id, "label": m.label, "modes": m.modes,
                            "price_known": m.input_usd_per_m is not None, "price_source": m.price_source}
                           for m in p.models()],
            })
        return {"ffmpeg": media.check_ffmpeg(settings), "providers": provs,
                "limits": {"max_segments": settings.max_segments, "max_segment_seconds": settings.max_segment_seconds,
                           "max_total_upload_seconds": settings.max_total_upload_seconds,
                           "max_upload_mb": settings.max_upload_mb,
                           "analysis_timeout_seconds": settings.analysis_timeout_seconds,
                           "max_retries": settings.max_retries}}

    # ------------------------------------------------------------ projects
    def _new_project(src: Path, name: str, meta: MatchMeta, short_import: bool, pid: str | None = None) -> Project:
        info = media.probe(settings, src)
        p = Project(id=pid or uuid.uuid4().hex[:16], name=name or src.stem, source_path=str(src),
                    source_duration=info["duration"], source_width=info["width"], source_height=info["height"],
                    source_has_audio=info["has_audio"], is_short_import=short_import, meta=meta,
                    created_at=time.time())
        if short_import:
            if info["duration"] > settings.max_segment_seconds:
                raise HTTPException(400, f"短片模式的影片長度需 ≤ {settings.max_segment_seconds:g} 秒，"
                                         "較長的錄像請用播放器框選回合")
            p.segments = [Segment(index=0, start=0.0, end=round(info["duration"], 3), label="整段短片")]
        store.save_project(p)
        return p

    @app.post("/api/projects")
    def import_by_path(body: ImportBody):
        src = Path(body.path.strip().strip('"')).expanduser()
        if not src.is_file():
            raise HTTPException(400, "找不到檔案，請確認路徑")
        if src.suffix.lower() not in VIDEO_EXT:
            raise HTTPException(400, "只支援 MP4／MOV／MKV／WEBM／AVI")
        return _new_project(src.resolve(), body.name, body.meta, body.short_import)

    @app.post("/api/projects/upload")
    def import_by_upload(file: UploadFile = File(...), name: str = Form(""), map: str = Form(""),
                         agent: str = Form(""), side: str = Form(""), rank: str = Form(""),
                         short_import: bool = Form(False)):
        ext = Path(file.filename or "").suffix.lower()
        if ext not in VIDEO_EXT:
            raise HTTPException(400, "只支援 MP4／MOV／MKV／WEBM／AVI")
        pid = uuid.uuid4().hex[:16]
        d = store.project_dir(pid)
        d.mkdir(parents=True)
        dst = d / f"source{ext}"
        with dst.open("wb") as f:
            shutil.copyfileobj(file.file, f, length=1024 * 1024)
        meta = MatchMeta(map=map, agent=agent, side=side if side in ("attack", "defense") else "", rank=rank)
        try:
            return _new_project(dst, name or Path(file.filename or "video").stem, meta, short_import, pid=pid)
        except Exception:
            shutil.rmtree(d, ignore_errors=True)
            raise

    @app.get("/api/projects")
    def list_projects():
        return [{"id": p.id, "name": p.name, "duration": p.source_duration, "created_at": p.created_at}
                for p in store.list_projects()]

    @app.get("/api/projects/{pid}")
    def get_project(pid: str):
        p = store.load_project(pid)
        d = p.model_dump()
        d["source_path"] = Path(p.source_path).name   # don't echo full local path
        return d

    @app.patch("/api/projects/{pid}/meta")
    def set_meta(pid: str, meta: MatchMeta):
        p = store.load_project(pid)
        p.meta = meta
        store.save_project(p)
        return p.meta

    @app.get("/api/projects/{pid}/video")
    def video(pid: str):
        p = store.load_project(pid)
        src = Path(p.source_path)
        if not src.is_file():
            raise HTTPException(404, "原始影片已移動或刪除")
        return FileResponse(src, media_type="video/mp4" if src.suffix.lower() == ".mp4" else None)

    @app.get("/api/projects/{pid}/files/{rel:path}")
    def project_file(pid: str, rel: str):
        base = store.project_dir(pid).resolve()
        target = (base / rel).resolve()
        if base not in target.parents or target.suffix.lower() not in (".jpg", ".mp4"):
            raise HTTPException(404)
        if not target.is_file():
            raise HTTPException(404)
        return FileResponse(target)

    @app.put("/api/projects/{pid}/segments")
    def set_segments(pid: str, body: SegmentsBody):
        p = store.load_project(pid)
        segs = sorted(body.segments, key=lambda s: s.start)
        if not 1 <= len(segs) <= settings.max_segments:
            raise HTTPException(400, f"請選 1–{settings.max_segments} 個片段（建議 2–4 個回合）")
        total = 0.0
        for i, s in enumerate(segs):
            dur = s.end - s.start
            if dur < 1.0:
                raise HTTPException(400, f"片段 {i + 1} 太短（至少 1 秒）")
            if dur > settings.max_segment_seconds + 1e-6:
                raise HTTPException(400, f"片段 {i + 1} 長 {dur:.1f} 秒，超過單段上限 {settings.max_segment_seconds:g} 秒")
            if s.end > p.source_duration + 0.05:
                raise HTTPException(400, f"片段 {i + 1} 超出影片長度")
            if i and s.start < segs[i - 1].end:
                raise HTTPException(400, "片段不可重疊")
            total += dur
        if total > settings.max_total_upload_seconds + 1e-6:
            raise HTTPException(400, f"片段總長 {total:.1f} 秒超過單次上限 {settings.max_total_upload_seconds:g} 秒")
        p.segments = [Segment(index=i, start=round(s.start, 3), end=round(min(s.end, p.source_duration), 3),
                              label=s.label) for i, s in enumerate(segs)]
        p.prepared, p.prepared_signature = [], ""
        store.save_project(p)
        return p.segments

    @app.post("/api/projects/{pid}/prepare")
    def prepare(pid: str):
        p = store.load_project(pid)
        if not p.segments:
            raise HTTPException(400, "請先選擇片段")
        d = store.project_dir(pid)
        src = Path(p.source_path)
        if not src.is_file():
            raise HTTPException(404, "原始影片已移動或刪除")
        t0 = time.monotonic()
        p.prepared = [media.prepare_segment(settings, d, src, s) for s in p.segments]
        p.prepared_signature = hashlib.sha256(
            "|".join(f"{s.start}-{s.end}" for s in p.segments).encode()).hexdigest()[:16]
        store.save_project(p)
        return {"seconds": round(time.monotonic() - t0, 2), "prepared": [x.model_dump() for x in p.prepared]}

    @app.put("/api/projects/{pid}/ground_truth")
    def set_gt(pid: str, body: GroundTruthBody):
        p = store.load_project(pid)
        p.ground_truth = sorted(body.events, key=lambda e: e.t_original)
        store.save_project(p)
        return p.ground_truth

    # ------------------------------------------------------------ analysis
    @app.get("/api/projects/{pid}/plan")
    def plan(pid: str, provider: str = "mock", model: Optional[str] = None, mode: Optional[str] = None):
        p = store.load_project(pid)
        try:
            return make_plan(settings, store, p, provider, model, mode)
        except PlanError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/projects/{pid}/analyses")
    async def analyze(pid: str, body: AnalyzeBody):
        p = store.load_project(pid)
        try:
            pl = make_plan(settings, store, p, body.provider, body.model, body.mode)
        except PlanError as e:
            raise HTTPException(400, str(e))
        if not body.confirm:
            raise HTTPException(400, "需要先確認送出內容（confirm=true）")
        if body.plan_token != pl["token"]:
            raise HTTPException(409, "送出內容已變更，請重新檢視分析計畫後再確認")
        if not pl["ok"]:
            raise HTTPException(400, "；".join(pl["errors"]))
        opts = {"mock_scenario": body.mock_scenario, "timeout_seconds": body.timeout_seconds}
        a = runner.start(p, pl, opts)
        return a

    @app.get("/api/projects/{pid}/analyses")
    def list_analyses(pid: str):
        return store.list_analyses(pid)

    @app.get("/api/projects/{pid}/analyses/{aid}")
    def get_analysis(pid: str, aid: str):
        return store.load_analysis(pid, aid)

    @app.post("/api/projects/{pid}/analyses/{aid}/cancel")
    def cancel(pid: str, aid: str):
        store.load_analysis(pid, aid)
        return {"cancelled": runner.cancel(aid)}

    @app.post("/api/projects/{pid}/analyses/{aid}/findings/{fid}/flag")
    def flag(pid: str, aid: str, fid: str, body: FlagBody):
        a = store.load_analysis(pid, aid)
        for f in a.findings:
            if f.id == fid:
                f.user_flag = body.flag
                store.save_analysis(a)
                return f
        raise HTTPException(404, "找不到這條發現")

    @app.get("/api/projects/{pid}/analyses/{aid}/export")
    def export(pid: str, aid: str, fmt: Literal["md", "json"] = "md"):
        p, a = store.load_project(pid), store.load_analysis(pid, aid)
        fname = f"vod-coach-{p.id}-{a.id}.{fmt}"
        headers = {"Content-Disposition": f'attachment; filename="{fname}"'}
        if fmt == "json":
            return Response(to_json(p, a), media_type="application/json; charset=utf-8", headers=headers)
        return PlainTextResponse(to_markdown(p, a), media_type="text/markdown; charset=utf-8", headers=headers)

    @app.get("/api/projects/{pid}/compare")
    def compare_view(pid: str, ids: str = ""):
        p = store.load_project(pid)
        wanted = [x for x in ids.split(",") if x] if ids else None
        ans = [a for a in store.list_analyses(pid) if wanted is None or a.id in wanted]
        return compare(p, ans)

    # ------------------------------------------------------------ frontend
    static_dir = PROJECT_ROOT / "static"
    app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.get("/")
    def index():
        return FileResponse(static_dir / "index.html")

    return app
