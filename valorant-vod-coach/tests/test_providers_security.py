"""Real-provider request/response shapes (against a fake HTTP transport — NOT the real APIs),
retries, key handling and loopback binding."""
import json
import logging

import httpx
import pytest

from app.__main__ import resolve_host
from app.config import PROJECT_ROOT
from conftest import run_analysis

GEMINI_KEY = "AIzaSyTESTSECRETKEY_1234567890abcdefXYZ"
MINIMAX_KEY = "mmx-test-secret-0123456789abcdefghijkl"

MODEL_JSON = {
    "findings": [{
        "segment_index": 0, "start_sec": 6.5, "end_sec": 8.5, "category": "positioning_duel",
        "observation": "交火前角色站在開闊處，畫面同時可見兩個入口", "possible_cause": "可能想同時守兩個角度",
        "confidence": "medium", "next_action": "交火前先退到只看得到一個入口的位置",
        "evidence_frames": [], "cannot_determine": ["敵人位置"]}],
    "priorities": [{"title": "一次只對一個角度", "finding_indices": [0], "why": "片段 0 交火前暴露兩個角度"}],
    "drill": {"focus": "單角度站位", "minutes": 6, "steps": ["自訂房間練習"], "self_check": ["交火前只看得到一個入口"]},
    "notes": "",
}


class Recorder:
    def __init__(self, responder):
        self.requests: list[httpx.Request] = []
        self.responder = responder

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.responder(request)


def gemini_ok(request):
    return httpx.Response(200, json={
        "id": "v1_x", "object": "interaction", "status": "completed", "model": "gemini-4-hydrogen",
        "steps": [{"type": "thought"}, {"type": "model_output", "content": [{"type": "text", "text": json.dumps(MODEL_JSON, ensure_ascii=False)}]}],
        "usage": {"total_input_tokens": 20000, "total_output_tokens": 900, "total_thought_tokens": 600, "total_tokens": 21500},
    })


def minimax_ok(request):
    content = "<think>先看片段</think>\n```json\n" + json.dumps(MODEL_JSON, ensure_ascii=False) + "\n```"
    return httpx.Response(200, json={
        "id": "x", "object": "chat.completion", "model": "MiniMax-M3.1-Flash",
        "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content,
                                                                       "reasoning_content": "..."}}],
        "usage": {"prompt_tokens": 15000, "completion_tokens": 1500, "total_tokens": 16500},
        "base_resp": {"status_code": 0, "status_msg": ""},
    })


def test_gemini_request_shape_and_parsing(client, prepared_project, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_KEY)
    rec = Recorder(gemini_ok)
    client.app_ref.state.runner.transport = httpx.MockTransport(rec)
    a = run_analysis(client, prepared_project, "gemini", "video")
    assert a["status"] == "done", a
    req = rec.requests[0]
    assert str(req.url) == "https://generativelanguage.googleapis.com/v1beta/interactions"
    assert req.headers["x-goog-api-key"] == GEMINI_KEY and GEMINI_KEY not in str(req.url)
    body = json.loads(req.content)
    assert body["model"] == "gemini-4-hydrogen" and body["store"] is False
    assert body["response_format"]["mime_type"] == "application/json"
    vids = [x for x in body["input"] if x["type"] == "video"]
    assert len(vids) == 2 and vids[0]["mime_type"] == "video/mp4" and len(vids[0]["data"]) > 1000
    assert vids[0]["processing"]["content_layers"] == ["frames"]
    f = a["findings"][0]
    assert f["t_original"] == 12 + 6.5
    assert a["usage"]["input_tokens"] == 20000 and a["usage"]["thought_tokens"] == 600
    assert a["usage"]["cost_usd"] == pytest.approx(20000 / 1e6 * 1.5 + 1500 / 1e6 * 7.5, rel=1e-3)
    assert a["is_mock"] is False


def test_gemini_frames_mode_sends_images(client, prepared_project, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_KEY)
    rec = Recorder(gemini_ok)
    client.app_ref.state.runner.transport = httpx.MockTransport(rec)
    a = run_analysis(client, prepared_project, "gemini", "frames")
    body = json.loads(rec.requests[0].content)
    imgs = [x for x in body["input"] if x["type"] == "image"]
    assert imgs and not [x for x in body["input"] if x["type"] == "video"]
    labels = [x["text"] for x in body["input"] if x["type"] == "text" and x["text"].startswith("影格 ")]
    assert len(labels) == len(imgs)
    # MODEL_JSON has no evidence frames -> in frames mode it must be rejected, not shown
    assert a["status"] == "done" and a["findings"] == [] and a["rejected"]


def test_minimax_request_shape_and_parsing(client, prepared_project, monkeypatch):
    monkeypatch.setenv("MINIMAX_API_KEY", MINIMAX_KEY)
    rec = Recorder(minimax_ok)
    client.app_ref.state.runner.transport = httpx.MockTransport(rec)
    a = run_analysis(client, prepared_project, "minimax", "video")
    assert a["status"] == "done", a
    req = rec.requests[0]
    assert str(req.url) == "https://api.minimax.io/v1/chat/completions"
    assert req.headers["authorization"] == f"Bearer {MINIMAX_KEY}"
    body = json.loads(req.content)
    assert body["model"] == "MiniMax-M3.1-Flash" and "response_format" not in body
    parts = body["messages"][1]["content"]
    vids = [p for p in parts if p["type"] == "video_url"]
    assert len(vids) == 2 and vids[0]["video_url"]["url"].startswith("data:video/mp4;base64,")
    assert 0.2 <= vids[0]["video_url"]["fps"] <= 5
    assert a["findings"][0]["t_original"] == 18.5
    assert a["usage"]["cost_usd"] == pytest.approx(15000 / 1e6 * 0.15 + 1500 / 1e6 * 0.60, rel=1e-3)


def test_minimax_base_resp_error(client, prepared_project, monkeypatch):
    monkeypatch.setenv("MINIMAX_API_KEY", MINIMAX_KEY)
    client.app_ref.state.runner.transport = httpx.MockTransport(
        lambda r: httpx.Response(200, json={"base_resp": {"status_code": 1004, "status_msg": "authentication failed"}}))
    a = run_analysis(client, prepared_project, "minimax", "video")
    assert a["status"] == "failed" and "1004" in a["error"] and a["attempts"] == 1


def test_retries_are_capped(client, prepared_project, monkeypatch, settings):
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_KEY)
    rec = Recorder(lambda r: httpx.Response(503, json={"error": {"message": "overloaded"}}))
    client.app_ref.state.runner.transport = httpx.MockTransport(rec)
    a = run_analysis(client, prepared_project, "gemini", "video")
    assert a["status"] == "failed" and "503" in a["error"]
    assert len(rec.requests) == settings.max_retries + 1 == a["attempts"]


def test_non_retryable_error_not_retried(client, prepared_project, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_KEY)
    rec = Recorder(lambda r: httpx.Response(400, json={"error": {"message": "bad request"}}))
    client.app_ref.state.runner.transport = httpx.MockTransport(rec)
    a = run_analysis(client, prepared_project, "gemini", "video")
    assert a["status"] == "failed" and len(rec.requests) == 1


def test_provider_without_key_is_blocked(client, prepared_project):
    plan = client.get(f"/api/projects/{prepared_project}/plan", params={"provider": "gemini"}).json()
    assert not plan["ok"] and any("金鑰" in e for e in plan["errors"])
    r = client.post(f"/api/projects/{prepared_project}/analyses",
                    json={"provider": "gemini", "confirm": True, "plan_token": plan["token"]})
    assert r.status_code == 400


def test_request_size_limit_blocks_large_upload(client, prepared_project, monkeypatch, settings):
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_KEY)
    settings.max_upload_mb = 1
    plan = client.get(f"/api/projects/{prepared_project}/plan", params={"provider": "gemini", "mode": "video"}).json()
    assert not plan["ok"] and any("超過上限" in e for e in plan["errors"])


def test_unknown_model_price_is_reported_unknown(client, prepared_project, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_KEY)
    plan = client.get(f"/api/projects/{prepared_project}/plan",
                      params={"provider": "gemini", "model": "gemini-9-imaginary"}).json()
    assert "價格未知" in plan["cost"]["text"]


def test_keys_never_leak(client, prepared_project, monkeypatch, settings, caplog):
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_KEY)
    monkeypatch.setenv("MINIMAX_API_KEY", MINIMAX_KEY)

    def echo_key(request):   # a hostile/buggy upstream that echoes the key back in its error
        k = request.headers.get("x-goog-api-key") or request.headers.get("authorization")
        return httpx.Response(401, json={"error": {"message": f"API key not valid: {k}"}})

    client.app_ref.state.runner.transport = httpx.MockTransport(echo_key)
    caplog.set_level(logging.DEBUG)
    logging.getLogger("vodcoach").warning("debug dump GEMINI=%s", GEMINI_KEY)
    a1 = run_analysis(client, prepared_project, "gemini", "video")
    a2 = run_analysis(client, prepared_project, "minimax", "video")
    assert a1["status"] == a2["status"] == "failed"
    bodies = [json.dumps(a1), json.dumps(a2),
              client.get("/api/status").text,
              client.get(f"/api/projects/{prepared_project}/plan", params={"provider": "gemini"}).text,
              client.get(f"/api/projects/{prepared_project}/analyses").text,
              client.get(f"/api/projects/{prepared_project}/analyses/{a1['id']}/export", params={"fmt": "md"}).text,
              client.get(f"/api/projects/{prepared_project}/analyses/{a2['id']}/export", params={"fmt": "json"}).text,
              caplog.text]
    for b in bodies:
        assert GEMINI_KEY not in b and MINIMAX_KEY not in b
    for path in settings.data_dir.rglob("*"):
        if path.is_file() and path.suffix in (".json", ".txt"):
            t = path.read_text(encoding="utf-8", errors="ignore")
            assert GEMINI_KEY not in t and MINIMAX_KEY not in t, path
    for path in (PROJECT_ROOT / "static").rglob("*"):
        t = path.read_text(encoding="utf-8")
        assert "API_KEY" not in t and GEMINI_KEY not in t
    assert "***" in a1["error"]


def test_status_reports_only_configured_flag(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", GEMINI_KEY)
    st = client.get("/api/status").json()
    g = next(p for p in st["providers"] if p["name"] == "gemini")
    assert g["configured"] is True and g["key_source"] == "env" and g["verified_with_real_api"] is False


def test_binds_loopback_only():
    assert resolve_host("127.0.0.1") == "127.0.0.1"
    assert resolve_host("localhost") == "127.0.0.1"
    for bad in ("0.0.0.0", "192.168.1.10", "::"):
        with pytest.raises(SystemExit):
            resolve_host(bad)


def test_foreign_host_header_rejected(client):
    assert client.get("/api/status", headers={"host": "evil.example.com"}).status_code == 400
    assert client.get("/api/status", headers={"host": "127.0.0.1:8765"}).status_code == 200


def test_gitignore_excludes_secrets_and_data():
    gi = (PROJECT_ROOT / ".gitignore").read_text()
    for pat in (".env", "data/", ".venv/"):
        assert pat in gi
