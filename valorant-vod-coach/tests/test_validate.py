"""Validator unit tests: bad JSON, out-of-range, evidence, duplicates, priorities, drill, offsets."""
import pytest

from app.schema import FrameInfo, PreparedSegment, Segment
from app.validate import OutputParseError, extract_json, validate_output


def prepared():
    segs = [Segment(index=0, start=100.0, end=120.0), Segment(index=1, start=300.0, end=310.0)]
    out = []
    for s in segs:
        frames = [FrameInfo(id=f"s{s.index}_f{n}", segment_index=s.index, t_rel=float(n), t_original=s.start + n,
                            path=f"x/{n}.jpg") for n in range(0, int(s.duration) + 1, 2)]
        out.append(PreparedSegment(segment=s, clip_path="c.mp4", clip_bytes=1, clip_has_audio=False, width=1280,
                                   height=720, frames=frames))
    return out


def finding(**kw):
    base = {"segment_index": 0, "start_sec": 4.0, "end_sec": 6.0, "category": "crosshair_timing",
            "observation": "準星在交火前停在地板高度", "possible_cause": "預瞄位置偏低", "confidence": "medium",
            "next_action": "轉角前把準星抬到頭線", "evidence_frames": ["s0_f4"], "cannot_determine": []}
    base.update(kw)
    return base


@pytest.mark.parametrize("text", ["", "not json at all", '{"findings": [1,,]}', "[1,2,3]"])
def test_bad_json_raises(text):
    with pytest.raises(OutputParseError):
        extract_json(text)


def test_json_with_fences_and_think_block():
    obj = extract_json('<think>hmm {"x":1}</think>\n```json\n{"findings": []}\n```')
    assert obj == {"findings": []}


def test_missing_findings_array():
    with pytest.raises(OutputParseError):
        validate_output({"priorities": []}, prepared(), "video")


def test_original_offset_applied():
    valid, rejected, *_ = validate_output({"findings": [finding(segment_index=1, start_sec=2.5, end_sec=3.0,
                                                                 evidence_frames=["s1_f2"])]}, prepared(), "video")
    assert not rejected
    assert valid[0].t_original == 302.5          # 300 + 2.5, not 2.5
    assert valid[0].clip_start == 2.5


def test_out_of_range_and_unknown_segment_rejected():
    valid, rejected, *_ = validate_output({"findings": [
        finding(start_sec=25, end_sec=27),             # segment 0 is 20 s long
        finding(segment_index=7),
        finding(start_sec=-3, end_sec=1),
    ]}, prepared(), "video")
    assert not valid
    reasons = " ".join(r.reason for r in rejected)
    assert "超出片段範圍" in reasons and "不存在" in reasons


def test_evidence_required_in_frames_mode():
    valid, rejected, _, _, _, warnings = validate_output({"findings": [
        finding(evidence_frames=[]),
        finding(start_sec=10, end_sec=12, evidence_frames=["nope", "s0_f18"]),   # s0_f18 too far from 10–12 s
        finding(start_sec=14, end_sec=15, evidence_frames=["s0_f14", "fake"], category="utility_team"),
    ]}, prepared(), "frames")
    assert len(valid) == 1 and valid[0].evidence_frames == ["s0_f14"]
    assert len(rejected) == 2
    assert any("fake" in w for w in warnings)


def test_empty_observation_rejected():
    valid, rejected, *_ = validate_output({"findings": [finding(observation="  ")]}, prepared(), "video")
    assert not valid and "證據" in rejected[0].reason


def test_duplicates_rejected():
    f = finding()
    valid, rejected, *_ = validate_output({"findings": [f, dict(f), finding(start_sec=4.5, end_sec=6.0)]},
                                          prepared(), "video")
    assert len(valid) == 1
    assert all("重複" in r.reason for r in rejected) and len(rejected) == 2


def test_priorities_limited_and_linked_drill_clamped_score_ignored():
    obj = {"findings": [finding(), finding(start_sec=12, end_sec=13, category="positioning_duel",
                                           observation="同時暴露在兩個角度", evidence_frames=["s0_f12"])],
           "priorities": [{"title": f"p{i}", "finding_indices": [i % 2], "why": "w"} for i in range(5)]
           + [{"title": "dangling", "finding_indices": [42], "why": ""}],
           "drill": {"focus": "頭線", "minutes": 25, "steps": ["a"], "self_check": ["b"]},
           "score": 72}
    valid, rejected, prios, drill, notes, warnings = validate_output(obj, prepared(), "video")
    assert len(prios) == 3
    assert prios[0].finding_ids == ["f1"]
    assert drill.minutes == 10
    assert any("總分" in w for w in warnings)
    assert any("dangling" in w for w in warnings)


def test_no_priorities_means_no_drill():
    obj = {"findings": [], "priorities": [], "drill": {"focus": "x", "minutes": 8, "steps": [], "self_check": []}}
    _, _, prios, drill, _, warnings = validate_output(obj, prepared(), "video")
    assert prios == [] and drill is None


def test_high_confidence_on_unobservable_cause_downgraded():
    valid, *_ , warnings = validate_output({"findings": [finding(confidence="high", possible_cause="沒有急停就開槍")]},
                                           prepared(), "video")
    assert valid[0].confidence == "medium"
    assert warnings
