"""Local preprocessing: offsets, audio removal, scan accuracy, frame/time alignment."""
import subprocess

from app.media import probe, prepare_segment
from app.schema import Segment
from make_test_video import EVENT_LEN, EVENT_TIMES


def _center_rgb(path):
    """Average RGB of a 10x10 patch right of centre (inside the red box, outside the white flash) (uses ffmpeg so no imaging deps)."""
    info = probe_size(path)
    w, h = info
    out = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-vf",
                          f"crop=10:10:{w // 2 + 55}:{h // 2 - 5},scale=1:1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         check=True, capture_output=True).stdout
    return out[0], out[1], out[2]


def probe_size(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                          "-of", "csv=p=0", str(path)], check=True, capture_output=True, text=True).stdout.strip()
    w, h = out.split(",")[:2]
    return int(w), int(h)


def test_source_has_audio_but_clip_does_not(settings, sample_video, tmp_path):
    assert probe(settings, sample_video)["has_audio"] is True
    p = prepare_segment(settings, tmp_path, sample_video, Segment(index=0, start=12, end=30))
    clip_info = probe(settings, tmp_path / p.clip_path)
    assert clip_info["has_audio"] is False
    assert p.clip_has_audio is False
    assert abs(clip_info["duration"] - 18.0) < 0.15


def test_scan_finds_engagement_at_original_time(settings, sample_video, tmp_path):
    seg = Segment(index=1, start=40, end=58)
    p = prepare_segment(settings, tmp_path, sample_video, seg)
    assert p.candidates, "scan should find the synthetic engagement"
    peak = p.candidates[0].peak_original
    assert abs(peak - EVENT_TIMES[1]) <= 1.0          # 47.0 in the ORIGINAL video, not 7.0
    assert p.candidates[0].start_original >= seg.start
    assert p.candidates[0].end_original <= seg.end


def test_frame_timestamps_match_content(settings, sample_video, tmp_path):
    """A frame labelled inside the event must show the red box; one labelled before must not."""
    seg = Segment(index=0, start=12, end=30)
    p = prepare_segment(settings, tmp_path, sample_video, seg)
    ev = EVENT_TIMES[0]
    full = [f for f in p.frames if f.kind == "full"]
    for f in full:
        assert abs(f.t_original - (seg.start + f.t_rel)) < 1e-6
    inside = [f for f in full if ev + 0.2 <= f.t_original <= ev + EVENT_LEN - 0.2]
    before = [f for f in full if ev - 2.5 <= f.t_original <= ev - 0.5]
    assert inside and before
    for f in inside:
        r, g, b = _center_rgb(tmp_path / f.path)
        assert r > 150 and g < 90, (f.id, f.t_original, (r, g, b))
    for f in before:
        r, g, b = _center_rgb(tmp_path / f.path)
        assert not (r > 150 and g < 90), (f.id, f.t_original, (r, g, b))


def test_hud_crops_generated(settings, sample_video, tmp_path):
    p = prepare_segment(settings, tmp_path, sample_video, Segment(index=0, start=12, end=30))
    kinds = {f.kind for f in p.frames}
    assert {"full", "crosshair", "minimap"} <= kinds
    for f in p.frames:
        assert (tmp_path / f.path).is_file()
