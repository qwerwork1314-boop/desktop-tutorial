"""FFmpeg-based local preprocessing.

All times stored on frames/candidates are in ORIGINAL video seconds (``t_original``),
plus the offset relative to the segment (``t_rel``). The cut clip itself starts at 0,
so ``t_original = segment.start + t_rel`` is the single conversion rule used everywhere.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from .config import Settings
from .schema import Candidate, FrameInfo, PreparedSegment, Segment

SCAN_W, SCAN_H = 96, 54


class MediaError(RuntimeError):
    pass


def _run(cmd: list[str], timeout: float = 300, capture_bytes: bool = False) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, check=True, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=not capture_bytes)
    except FileNotFoundError as e:
        raise MediaError(f"找不到 {cmd[0]}，請先安裝 FFmpeg 並加入 PATH（或在 .env 設定 FFMPEG_BIN / FFPROBE_BIN）") from e
    except subprocess.CalledProcessError as e:
        err = e.stderr if isinstance(e.stderr, str) else (e.stderr or b"").decode("utf-8", "ignore")
        raise MediaError(f"FFmpeg 執行失敗：{err.strip()[-600:]}") from e
    except subprocess.TimeoutExpired as e:
        raise MediaError("FFmpeg 執行逾時") from e


def check_ffmpeg(settings: Settings) -> dict:
    return {"ffmpeg": shutil.which(settings.ffmpeg) is not None or Path(settings.ffmpeg).exists(),
            "ffprobe": shutil.which(settings.ffprobe) is not None or Path(settings.ffprobe).exists()}


def probe(settings: Settings, path: Path) -> dict:
    out = _run([settings.ffprobe, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)],
               timeout=60).stdout
    info = json.loads(out)
    v = next((s for s in info.get("streams", []) if s.get("codec_type") == "video"), None)
    if not v:
        raise MediaError("檔案沒有視訊軌")
    dur = float(info.get("format", {}).get("duration") or v.get("duration") or 0)
    if dur <= 0:
        raise MediaError("無法取得影片長度")
    fr = v.get("avg_frame_rate") or v.get("r_frame_rate") or "0/1"
    try:
        n, d = fr.split("/")
        fps = float(n) / float(d) if float(d) else 0.0
    except Exception:
        fps = 0.0
    return {
        "duration": dur,
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "fps": fps,
        "has_audio": any(s.get("codec_type") == "audio" for s in info.get("streams", [])),
    }


def cut_clip(settings: Settings, src: Path, seg: Segment, out: Path) -> None:
    """Frame-accurate cut, audio removed (-an), scaled down to max height, faststart."""
    vf = f"scale=-2:'min({settings.clip_max_height},ih)':flags=lanczos"
    _run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
          "-ss", f"{seg.start:.3f}", "-i", str(src), "-t", f"{seg.duration:.3f}",
          "-map", "0:v:0", "-an", "-sn", "-dn", "-map_metadata", "-1",
          "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "21",
          "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(out)])


def _scan_frames(settings: Settings, clip: Path) -> list[bytes]:
    proc = _run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-i", str(clip),
                 "-vf", f"fps={settings.scan_fps},scale={SCAN_W}:{SCAN_H}", "-f", "rawvideo",
                 "-pix_fmt", "rgb24", "-"], capture_bytes=True)
    size = SCAN_W * SCAN_H * 3
    data = proc.stdout
    return [data[i:i + size] for i in range(0, len(data) - size + 1, size)]


def _activity(prev: bytes | None, cur: bytes) -> float:
    """Cheap activity score: global motion + centre (crosshair area) motion + centre red/flash ratio."""
    cx0, cx1 = int(SCAN_W * 0.35), int(SCAN_W * 0.65)
    cy0, cy1 = int(SCAN_H * 0.30), int(SCAN_H * 0.70)
    g = c = 0
    gn = cn = 0
    red = bright = 0
    for y in range(0, SCAN_H, 2):
        row = y * SCAN_W * 3
        in_cy = cy0 <= y < cy1
        for x in range(0, SCAN_W, 2):
            i = row + x * 3
            r, gg, b = cur[i], cur[i + 1], cur[i + 2]
            if prev is not None:
                d = abs(r - prev[i]) + abs(gg - prev[i + 1]) + abs(b - prev[i + 2])
                g += d
                gn += 1
                if in_cy and cx0 <= x < cx1:
                    c += d
                    cn += 1
            if in_cy and cx0 <= x < cx1:
                if r > 150 and r > gg * 1.6 and r > b * 1.6:
                    red += 1
                if r + gg + b > 690:
                    bright += 1
    centre_px = max(1, ((cy1 - cy0) // 2) * ((cx1 - cx0) // 2))
    gm = g / gn if gn else 0.0
    cm = c / cn if cn else 0.0
    return round(0.4 * gm + 1.0 * cm + 300.0 * (red + bright) / centre_px, 3)


def find_candidates(scan: list[tuple[float, float]], seg: Segment, settings: Settings) -> list[Candidate]:
    if not scan:
        return []
    scores = sorted(s for _, s in scan)
    median = scores[len(scores) // 2]
    mad = sorted(abs(s - median) for s in scores)[len(scores) // 2] or 1.0
    threshold = median + 2.5 * mad
    order = sorted(range(len(scan)), key=lambda i: scan[i][1], reverse=True)
    picked: list[int] = []
    for i in order:
        if scan[i][1] < threshold and picked:
            break
        if all(abs(scan[i][0] - scan[j][0]) >= 4.0 for j in picked):
            picked.append(i)
        if len(picked) >= settings.max_candidates_per_segment:
            break
    out = []
    for i in sorted(picked, key=lambda k: scan[k][0]):
        t, s = scan[i]
        strong = s >= threshold
        out.append(Candidate(
            segment_index=seg.index, peak_original=round(t, 3),
            start_original=round(max(seg.start, t - settings.dense_window_before), 3),
            end_original=round(min(seg.end, t + settings.dense_window_after), 3),
            score=s,
            reason="畫面中央變化／閃光明顯（疑似交火）" if strong else "片段中活動度最高時段（無明顯峰值）",
        ))
    return out


def _extract_dense(settings: Settings, clip: Path, rel_start: float, dur: float, fps: float,
                   out_dir: Path, prefix: str) -> list[Path]:
    pattern = out_dir / f"{prefix}_%03d.jpg"
    _run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
          "-ss", f"{rel_start:.3f}", "-i", str(clip), "-t", f"{dur:.3f}",
          "-vf", f"fps={fps}", "-q:v", "3", str(pattern)])
    return sorted(out_dir.glob(f"{prefix}_*.jpg"))


def _crop(settings: Settings, src: Path, out: Path, crop: str, scale: str) -> None:
    _run([settings.ffmpeg, "-hide_banner", "-loglevel", "error", "-y", "-i", str(src),
          "-vf", f"crop={crop},scale={scale}:flags=lanczos", "-q:v", "2", str(out)])


def prepare_segment(settings: Settings, project_dir: Path, src: Path, seg: Segment) -> PreparedSegment:
    seg_dir = project_dir / f"seg{seg.index}"
    if seg_dir.exists():
        shutil.rmtree(seg_dir)
    (seg_dir / "frames").mkdir(parents=True)
    clip = seg_dir / "clip.mp4"
    cut_clip(settings, src, seg, clip)
    info = probe(settings, clip)

    # 1) low-frequency scan
    raw = _scan_frames(settings, clip)
    scan: list[tuple[float, float]] = []
    prev = None
    for k, fr in enumerate(raw):
        t_rel = k / settings.scan_fps
        if t_rel > seg.duration:
            break
        scan.append((round(seg.start + t_rel, 3), _activity(prev, fr)))
        prev = fr
    if scan:
        scan[0] = (scan[0][0], scan[1][1] if len(scan) > 1 else 0.0)  # first sample has no diff
    candidates = find_candidates(scan, seg, settings)

    # 2) dense re-check around each candidate (+ HUD crops at the peak)
    frames: list[FrameInfo] = []
    fdir = seg_dir / "frames"
    w, h = info["width"], info["height"]
    for ci, cand in enumerate(candidates):
        rel_start = cand.start_original - seg.start
        dur = cand.end_original - cand.start_original
        paths = _extract_dense(settings, clip, rel_start, dur, settings.dense_fps, fdir, f"c{ci}")
        best, best_d = None, 1e9
        for n, p in enumerate(paths):
            t_rel = round(rel_start + n / settings.dense_fps, 3)
            if t_rel > seg.duration:
                p.unlink(missing_ok=True)
                continue
            fid = f"s{seg.index}_c{ci}_{n:03d}"
            frames.append(FrameInfo(id=fid, segment_index=seg.index, t_rel=t_rel,
                                    t_original=round(seg.start + t_rel, 3),
                                    path=str(p.relative_to(project_dir)).replace("\\", "/"),
                                    candidate_index=ci))
            d = abs(seg.start + t_rel - cand.peak_original)
            if d < best_d:
                best, best_d = frames[-1], d
        if best is not None and w and h:
            peak_img = project_dir / best.path
            cw, ch = (w // 4) // 2 * 2, (h // 4) // 2 * 2
            xh = fdir / f"c{ci}_crosshair.jpg"
            _crop(settings, peak_img, xh, f"{cw}:{ch}:{(w - cw) // 2}:{(h - ch) // 2}", f"{cw * 2}:{ch * 2}")
            frames.append(best.model_copy(update={"id": f"s{seg.index}_c{ci}_crosshair", "kind": "crosshair",
                                                  "path": str(xh.relative_to(project_dir)).replace("\\", "/")}))
            mw, mh = int(w * 0.24) // 2 * 2, int(h * 0.42) // 2 * 2
            mm = fdir / f"c{ci}_minimap.jpg"
            _crop(settings, peak_img, mm, f"{mw}:{mh}:0:0", f"{mw * 2}:{mh * 2}")
            frames.append(best.model_copy(update={"id": f"s{seg.index}_c{ci}_minimap", "kind": "minimap",
                                                  "path": str(mm.relative_to(project_dir)).replace("\\", "/")}))

    # 3) sparse context frames outside the candidate windows (every 3 s)
    ctx = _extract_dense(settings, clip, 0, seg.duration, 1 / 3, fdir, "ctx")
    for n, p in enumerate(ctx):
        t_rel = round(n * 3.0, 3)
        t_orig = seg.start + t_rel
        if t_rel > seg.duration or any(c.start_original <= t_orig <= c.end_original for c in candidates):
            p.unlink(missing_ok=True)
            continue
        frames.append(FrameInfo(id=f"s{seg.index}_ctx_{n:03d}", segment_index=seg.index, t_rel=t_rel,
                                t_original=round(t_orig, 3),
                                path=str(p.relative_to(project_dir)).replace("\\", "/")))
    frames.sort(key=lambda f: (f.t_rel, f.kind))

    return PreparedSegment(segment=seg, clip_path=str(clip.relative_to(project_dir)).replace("\\", "/"),
                           clip_bytes=clip.stat().st_size, clip_has_audio=info["has_audio"],
                           width=w, height=h, scan=scan, candidates=candidates, frames=frames)
