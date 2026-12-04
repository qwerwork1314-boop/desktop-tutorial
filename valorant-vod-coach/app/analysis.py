"""Plan → confirm → run. The plan lists exactly what would be sent; running requires the plan token."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import time
import uuid

import httpx

from .config import Settings
from .providers import get_provider
from .providers.base import AnalysisRequest, Provider, ProviderError
from .schema import MODE_ZH, Analysis, Project, Usage
from .secrets_store import redact
from .store import Store
from .validate import OutputParseError, extract_json, validate_output

log = logging.getLogger("vodcoach")


class PlanError(ValueError):
    pass


def _fmt_mb(n: int) -> float:
    return round(n / 1_048_576, 2)


def build_request(settings: Settings, store: Store, project: Project, mode: str, model: str) -> AnalysisRequest:
    return AnalysisRequest(project_dir=store.project_dir(project.id), prepared=project.prepared, meta=project.meta,
                           mode=mode, model=model, max_frames=settings.max_frames_per_request)


def make_plan(settings: Settings, store: Store, project: Project, provider_name: str, model: str | None,
              mode: str | None) -> dict:
    if not project.prepared:
        raise PlanError("請先完成「本機切片與掃描」")
    try:
        provider = get_provider(provider_name, settings)
    except KeyError:
        raise PlanError(f"未知的供應商：{provider_name}")
    model = model or provider.default_model()
    info = provider.model_info(model)
    mode = mode or info.modes[0]
    errors: list[str] = []
    if mode not in ("video", "frames"):
        raise PlanError("分析模式只能是 video 或 frames")
    if mode not in info.modes:
        errors.append(f"{model} 不支援{MODE_ZH[mode]}，請改選其他模式（本工具不會自動切換）")

    req = build_request(settings, store, project, mode, model)
    est = provider.estimate(req)
    total_secs = sum(p.segment.duration for p in project.prepared)
    if total_secs > settings.max_total_upload_seconds + 1e-6:
        errors.append(f"總長 {total_secs:.1f} 秒超過單次上限 {settings.max_total_upload_seconds:g} 秒")
    limit_mb = min(provider.request_size_limit_mb(mode), settings.max_upload_mb)
    if not provider.is_mock and est["request_bytes"] > limit_mb * 1_048_576:
        errors.append(f"預估請求大小 {_fmt_mb(est['request_bytes'])} MB 超過上限 {limit_mb:g} MB；"
                      "請減少片段、縮短長度、調低 VOD_CLIP_MAX_HEIGHT，或改用影格模式")
    if not provider.configured():
        errors.append(f"尚未設定 {provider.label} 的 API 金鑰（只從後端環境變數或系統憑證庫讀取）")

    lo, hi = est["output_tokens_range"]
    if info.input_usd_per_m is None:
        cost = {"text": "價格未知（此模型沒有查核過的價格）", "low": None, "high": None}
    else:
        c_lo = est["input_tokens"] / 1e6 * info.input_usd_per_m + lo / 1e6 * info.output_usd_per_m
        c_hi = est["input_tokens"] / 1e6 * info.input_usd_per_m + hi / 1e6 * info.output_usd_per_m
        cost = {"text": "不計費" if provider.is_mock else f"約 US${c_lo:.4f}–{c_hi:.4f}（{info.price_source}）",
                "low": round(c_lo, 5), "high": round(c_hi, 5)}

    if mode == "video":
        items = [{"segment_index": p.segment.index, "original_start": p.segment.start, "original_end": p.segment.end,
                  "duration": round(p.segment.duration, 3), "what": "去音軌短片", "mb": _fmt_mb(p.clip_bytes),
                  "audio_removed": not p.clip_has_audio} for p in project.prepared]
        frame_count = 0
    else:
        from .providers.base import select_frames
        frames = select_frames(req)
        frame_count = len(frames)
        items = []
        for p in project.prepared:
            fs = [f for f in frames if f.segment_index == p.segment.index]
            items.append({"segment_index": p.segment.index, "original_start": p.segment.start,
                          "original_end": p.segment.end, "duration": round(p.segment.duration, 3),
                          "what": f"{len(fs)} 張帶時間戳影格", "frame_times": [f.t_original for f in fs],
                          "audio_removed": True})
    plan = {
        "provider": provider.name, "provider_label": provider.label, "is_mock": provider.is_mock,
        "model": model, "model_label": info.label, "mode": mode, "mode_zh": MODE_ZH[mode],
        "items": items, "total_seconds": round(total_secs, 3), "frame_count": frame_count,
        "media_mb": _fmt_mb(est["media_bytes"]), "request_mb": _fmt_mb(est["request_bytes"]),
        "limit_mb": limit_mb, "estimate": est, "cost": cost, "price_source": info.price_source,
        "timeout_seconds": settings.analysis_timeout_seconds, "max_retries": settings.max_retries,
        "audio": "已移除音軌", "whole_match_uploaded": False,
        "sends_network_request": not provider.is_mock, "errors": errors,
    }
    sig_src = json.dumps({k: plan[k] for k in ("provider", "model", "mode", "items", "frame_count")},
                         sort_keys=True, ensure_ascii=False) + project.prepared_signature
    plan["token"] = hashlib.sha256(sig_src.encode()).hexdigest()[:24]
    plan["ok"] = not errors
    return plan


class Runner:
    """Holds running analysis tasks so they can be cancelled."""

    def __init__(self, settings: Settings, store: Store):
        self.settings = settings
        self.store = store
        self.tasks: dict[str, asyncio.Task] = {}
        self.provider_overrides: dict[str, Provider] = {}   # used by tests
        self.transport: httpx.AsyncBaseTransport | None = None  # used by tests

    def start(self, project: Project, plan: dict, options: dict | None = None) -> Analysis:
        a = Analysis(id=uuid.uuid4().hex[:16], project_id=project.id, provider=plan["provider"],
                     model=plan["model"], mode=plan["mode"], status="queued", created_at=time.time(),
                     plan={k: v for k, v in plan.items() if k != "estimate"} | {"estimate": plan["estimate"]},
                     is_mock=plan["is_mock"])
        self.store.save_analysis(a)
        self.tasks[a.id] = asyncio.create_task(self._run(project, a, options or {}))
        return a

    def cancel(self, aid: str) -> bool:
        t = self.tasks.get(aid)
        if t and not t.done():
            t.cancel()
            return True
        return False

    async def _attempts(self, provider: Provider, payload: dict, a: Analysis, deadline: float):
        last: Exception | None = None
        for attempt in range(self.settings.max_retries + 1):
            a.attempts = attempt + 1
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise asyncio.TimeoutError()
            timeout = httpx.Timeout(remaining, connect=min(15.0, remaining))
            async with httpx.AsyncClient(timeout=timeout, transport=self.transport) as client:
                try:
                    return await provider.send(client, payload, a.model)
                except ProviderError as e:
                    last = e
                    if not e.retryable or attempt >= self.settings.max_retries:
                        raise
                    log.warning("analysis %s attempt %d failed (retryable): %s", a.id, attempt + 1, e)
                    await asyncio.sleep(min(2.0 * (attempt + 1), max(0.0, deadline - time.monotonic())))
        raise last or ProviderError("未知錯誤")

    async def _run(self, project: Project, a: Analysis, options: dict) -> None:
        provider = self.provider_overrides.get(a.provider) or get_provider(a.provider, self.settings)
        a.status = "running"
        self.store.save_analysis(a)
        started = time.monotonic()
        raw_text = None
        timeout_s = float(options.get("timeout_seconds") or self.settings.analysis_timeout_seconds)
        try:
            req = build_request(self.settings, self.store, project, a.mode, a.model)
            payload = await asyncio.to_thread(provider.build_payload, req)
            if provider.is_mock and options.get("mock_scenario"):
                payload["_scenario"] = options["mock_scenario"]
            deadline = started + timeout_s
            result = await asyncio.wait_for(self._attempts(provider, payload, a, deadline), timeout=timeout_s)
            del payload
            raw_text = result.text
            a.usage = result.usage
            obj = extract_json(result.text)
            (a.findings, a.rejected, a.priorities, a.drill, a.notes, a.warnings) = validate_output(
                obj, project.prepared, a.mode)
            if provider.is_mock:
                a.warnings.insert(0, "這是 Mock 結果：由本機規則產生，不代表任何 AI 模型的判斷")
            a.status = "done"
        except asyncio.CancelledError:
            a.status, a.error = "cancelled", "使用者已取消分析"
        except asyncio.TimeoutError:
            a.status, a.error = "timeout", f"分析逾時（超過 {timeout_s:g} 秒）"
        except OutputParseError as e:
            a.status, a.error = "failed", f"模型輸出無法使用：{e}"
        except ProviderError as e:
            a.status, a.error = "failed", redact(e)
        except Exception as e:  # noqa: BLE001
            log.exception("analysis %s crashed", a.id)
            a.status, a.error = "failed", redact(f"內部錯誤：{type(e).__name__}: {e}")
        finally:
            a.latency_seconds = round(time.monotonic() - started, 3)
            a.finished_at = time.time()
            if a.usage is None:
                a.usage = Usage()
            self.store.save_analysis(a, raw_text=redact(raw_text) if raw_text is not None else None)
            self.tasks.pop(a.id, None)
