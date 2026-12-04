"""End-to-end API flow with the Mock provider: import → segments → prepare → plan → analyze → seek → export."""
import json
import time

from conftest import run_analysis, wait_done
from make_test_video import EVENT_TIMES


def test_full_mock_flow_video_mode(client, prepared_project):
    pid = prepared_project
    proj = client.get(f"/api/projects/{pid}").json()
    assert "/" not in proj["source_path"] and "\\" not in proj["source_path"]   # local path not echoed

    plan = client.get(f"/api/projects/{pid}/plan", params={"provider": "mock", "mode": "video"}).json()
    assert plan["ok"] and plan["is_mock"] and not plan["sends_network_request"]
    assert [i["original_start"] for i in plan["items"]] == [12, 40]
    assert all(i["audio_removed"] for i in plan["items"])
    assert plan["whole_match_uploaded"] is False

    a = run_analysis(client, pid, "mock", "video")
    assert a["status"] == "done", a
    assert a["is_mock"] and a["warnings"][0].startswith("這是 Mock 結果")
    assert a["findings"]
    segs = {s["index"]: s for s in proj["segments"]}
    for f in a["findings"]:
        # jump target is ORIGINAL video time = segment start + clip-relative time
        assert abs(f["t_original"] - (segs[f["segment_index"]]["start"] + f["clip_start"])) < 1e-6
        assert segs[f["segment_index"]]["start"] <= f["t_original"] <= segs[f["segment_index"]]["end"]
    peaks = [f["t_original"] + 1.0 for f in a["findings"] if f["category"] == "crosshair_timing"]
    for ev in EVENT_TIMES[:2]:
        assert any(abs(p - ev) <= 1.0 for p in peaks), (ev, peaks)
    assert len(a["priorities"]) <= 3
    assert a["drill"] and 5 <= a["drill"]["minutes"] <= 10

    md = client.get(f"/api/projects/{pid}/analyses/{a['id']}/export", params={"fmt": "md"})
    assert md.status_code == 200 and "attachment" in md.headers["content-disposition"]
    assert "Mock" in md.text and "原片 00:19.00" in md.text
    js = client.get(f"/api/projects/{pid}/analyses/{a['id']}/export", params={"fmt": "json"}).json()
    assert js["analysis"]["findings"][0]["t_original"] == a["findings"][0]["t_original"]

    # flag one finding as wrong; compare against ground truth
    fid = a["findings"][0]["id"]
    r = client.post(f"/api/projects/{pid}/analyses/{a['id']}/findings/{fid}/flag", json={"flag": "wrong"})
    assert r.status_code == 200
    client.put(f"/api/projects/{pid}/ground_truth", json={"events": [{"t_original": t} for t in EVENT_TIMES[:2]]})
    a2 = run_analysis(client, pid, "mock", "frames")
    assert a2["status"] == "done" and a2["mode"] == "frames"
    assert all(f["evidence_frames"] for f in a2["findings"])
    cmp = client.get(f"/api/projects/{pid}/compare").json()
    assert len(cmp["rows"]) == 2
    row = next(r for r in cmp["rows"] if r["analysis_id"] == a["id"])
    assert row["user_marked_wrong"] == 1 and row["gt_matched"] == 2
    assert row["mean_abs_time_error_s"] is not None and row["mean_abs_time_error_s"] <= 1.0


def test_files_endpoint_serves_frames_and_blocks_traversal(client, prepared_project):
    pid = prepared_project
    proj = client.get(f"/api/projects/{pid}").json()
    fr = proj["prepared"][0]["frames"][0]
    assert client.get(f"/api/projects/{pid}/files/{fr['path']}").status_code == 200
    assert client.get(f"/api/projects/{pid}/files/../../etc/passwd").status_code == 404
    assert client.get(f"/api/projects/{pid}/files/project.json").status_code == 404


def test_video_supports_range_requests(client, prepared_project):
    r = client.get(f"/api/projects/{prepared_project}/video", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100


def test_confirmation_required(client, prepared_project):
    pid = prepared_project
    plan = client.get(f"/api/projects/{pid}/plan", params={"provider": "mock"}).json()
    r = client.post(f"/api/projects/{pid}/analyses", json={"provider": "mock", "plan_token": plan["token"]})
    assert r.status_code == 400
    r = client.post(f"/api/projects/{pid}/analyses", json={"provider": "mock", "confirm": True, "plan_token": "stale"})
    assert r.status_code == 409


def test_plan_token_changes_when_segments_change(client, prepared_project):
    pid = prepared_project
    t1 = client.get(f"/api/projects/{pid}/plan", params={"provider": "mock"}).json()["token"]
    client.put(f"/api/projects/{pid}/segments", json={"segments": [{"start": 12, "end": 29}]})
    assert client.get(f"/api/projects/{pid}/plan", params={"provider": "mock"}).status_code == 400  # must re-prepare
    client.post(f"/api/projects/{pid}/prepare")
    t2 = client.get(f"/api/projects/{pid}/plan", params={"provider": "mock"}).json()["token"]
    assert t1 != t2


def test_segment_limits(client, sample_video, settings):
    pid = client.post("/api/projects", json={"path": str(sample_video)}).json()["id"]
    put = lambda segs: client.put(f"/api/projects/{pid}/segments", json={"segments": segs})
    assert put([{"start": 0, "end": settings.max_segment_seconds + 5}]).status_code == 400
    assert put([{"start": 0, "end": 10}, {"start": 5, "end": 15}]).status_code == 400          # overlap
    assert put([{"start": s, "end": s + 5} for s in range(0, 30, 6)]).status_code == 400       # 5 segments
    assert put([{"start": 50, "end": 70}]).status_code == 400                                # beyond duration
    assert put([{"start": 0, "end": 0.5}]).status_code == 400                                # too short
    assert put([{"start": 2, "end": 10}, {"start": 20, "end": 30}]).status_code == 200


def test_total_upload_limit(client, sample_video, settings):
    settings.max_total_upload_seconds = 20
    pid = client.post("/api/projects", json={"path": str(sample_video)}).json()["id"]
    r = client.put(f"/api/projects/{pid}/segments", json={"segments": [{"start": 0, "end": 15}, {"start": 20, "end": 35}]})
    assert r.status_code == 400 and "上限" in r.json()["detail"]


def test_short_import(client, short_video, sample_video, settings):
    r = client.post("/api/projects", json={"path": str(short_video), "short_import": True})
    assert r.status_code == 200
    p = r.json()
    assert len(p["segments"]) == 1 and p["segments"][0]["start"] == 0
    assert client.post(f"/api/projects/{p['id']}/prepare").status_code == 200
    a = run_analysis(client, p["id"])
    assert a["status"] == "done"
    settings.max_segment_seconds = 45
    assert client.post("/api/projects", json={"path": str(sample_video), "short_import": True}).status_code == 400


def test_upload_import(client, short_video):
    with open(short_video, "rb") as fh:
        r = client.post("/api/projects/upload", files={"file": ("clip.mp4", fh, "video/mp4")},
                        data={"short_import": "true", "map": "Bind", "side": "defense"})
    assert r.status_code == 200, r.text
    assert r.json()["meta"]["map"] == "Bind"


def test_bad_json_from_model(client, prepared_project):
    a = run_analysis(client, prepared_project, mock_scenario="bad_json")
    assert a["status"] == "failed" and "JSON" in a["error"]
    assert a["findings"] == []


def test_invalid_findings_are_not_shown_as_valid(client, prepared_project):
    a = run_analysis(client, prepared_project, mock_scenario="invalid")
    assert a["status"] == "done"
    reasons = " | ".join(r["reason"] for r in a["rejected"])
    for needle in ("超出片段範圍", "證據", "不存在", "重複"):
        assert needle in reasons, (needle, reasons)
    assert len(a["priorities"]) <= 3
    assert a["drill"]["minutes"] == 10
    assert any("總分" in w for w in a["warnings"])
    assert not ({"score", "overall_score", "rating", "grade"} & set(a))   # no total score surfaced


def test_timeout(client, prepared_project):
    a = run_analysis(client, prepared_project, mock_scenario="slow", timeout_seconds=0.5)
    assert a["status"] == "timeout" and "逾時" in a["error"]


def test_cancel(client, prepared_project):
    pid = prepared_project
    plan = client.get(f"/api/projects/{pid}/plan", params={"provider": "mock"}).json()
    aid = client.post(f"/api/projects/{pid}/analyses", json={"provider": "mock", "confirm": True,
                                                             "plan_token": plan["token"], "mock_scenario": "slow"}).json()["id"]
    time.sleep(0.3)
    assert client.post(f"/api/projects/{pid}/analyses/{aid}/cancel").json()["cancelled"] is True
    a = wait_done(client, pid, aid)
    assert a["status"] == "cancelled"


def test_retry_then_success_is_bounded(client, prepared_project):
    a = run_analysis(client, prepared_project, mock_scenario="flaky")
    assert a["status"] == "done" and a["attempts"] == 2


def test_empty_result_lists_nothing(client, prepared_project):
    a = run_analysis(client, prepared_project, mock_scenario="empty")
    assert a["status"] == "done" and a["findings"] == [] and a["priorities"] == [] and a["drill"] is None
