"""Generate a synthetic first-person-ish test video (no game footage needed).

- 1280x720 @30fps with a moving test pattern as "background"
- a fixed crosshair in the centre and a grey "minimap" box top-left
- red-box + white-flash "engagements" in the centre at EVENT_TIMES
- a sine audio track (so we can verify that clips have audio removed)

Usage:  python scripts/make_test_video.py [out.mp4] [duration_seconds]
"""
from __future__ import annotations

import os
import subprocess
import sys

EVENT_TIMES = [20.0, 47.0, 70.0]   # seconds in the original video
EVENT_LEN = 1.5


def build(out: str, duration: float = 90.0, ffmpeg: str | None = None) -> str:
    ffmpeg = ffmpeg or os.environ.get("FFMPEG_BIN", "ffmpeg")
    boxes = []
    for t in EVENT_TIMES:
        if t + EVENT_LEN > duration:
            continue
        en = f"between(t\\,{t}\\,{t + EVENT_LEN})"
        boxes.append(f"drawbox=x=540:y=285:w=200:h=150:color=red@1:t=fill:enable='{en}'")
        boxes.append(f"drawbox=x=610:y=330:w=60:h=60:color=white@1:t=fill:enable='{en}'")
    vf = ",".join([
        "eq=brightness=-0.25:saturation=0.4",
        "drawbox=x=0:y=20:w=290:h=290:color=gray@0.8:t=fill",      # minimap area
        *boxes,
        "drawbox=x=636:y=356:w=8:h=8:color=0x00ff66@1:t=fill",     # crosshair
    ])
    cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y",
           "-f", "lavfi", "-i", f"testsrc2=size=1280x720:rate=30:duration={duration}",
           "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
           "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-pix_fmt", "yuv420p",
           "-c:a", "aac", "-shortest", out]
    subprocess.run(cmd, check=True)
    return out


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "sample_vod.mp4"
    dur = float(sys.argv[2]) if len(sys.argv) > 2 else 90.0
    build(out, dur)
    print(f"wrote {out}; engagements at {EVENT_TIMES}")
