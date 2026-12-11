"""Numeric QA for the W15 12-cell Track 1 master.

Checks duration / geometry, then samples one frame per cell: a live cell must
show picture (mean > 12, sd > 8) while a black cell must stay near zero.
The chrome band and the per-cell text strips must be non-blank too.
"""
import json
import re
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageStat
import imageio_ffmpeg

FF = imageio_ffmpeg.get_ffmpeg_exe()
ROOT = Path(r"C:\Users\munni\WorkBuddy\2026-11-15-18-51-29\fcg-football")
MASTER = Path(r"C:\Users\munni\Documents\Dashboard\SesVid\A2-W15\Track1\W15-A2-TRACK1-12grid.mp4")
GRID_JS = ROOT / "track1" / "w15-grid.json"
FRAME = ROOT / "track1" / "_qa-frame.png"


def probe(path):
    r = subprocess.run([FF, "-hide_banner", "-i", str(path)],
                       capture_output=True, text=True, errors="ignore")
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else -1
    v = re.search(r"Video: .*?, (\d{3,5})x(\d{3,5})", r.stderr)
    size = (int(v.group(1)), int(v.group(2))) if v else (0, 0)
    return dur, size


def stat(img, box):
    s = ImageStat.Stat(img.crop(box).convert("L"))
    return round(s.mean[0], 1), round(s.stddev[0], 1)


def main():
    if not MASTER.exists():
        raise SystemExit("master missing: %s" % MASTER)
    dur, size = probe(MASTER)
    print("master  : %.2fs  %dx%d  %.1f MB" % (dur, size[0], size[1], MASTER.stat().st_size / 1e6))
    ok = 169.5 <= dur <= 170.6 and size == (2560, 1440)
    print("geometry:", "OK" if ok else "FAIL")

    subprocess.run([FF, "-y", "-hide_banner", "-loglevel", "error", "-ss", "30",
                    "-i", str(MASTER), "-frames:v", "1", str(FRAME)], check=True)
    img = Image.open(FRAME).convert("RGB")
    head_mean, head_sd = stat(img, (0, 0, 2560, 60))
    print("header  : mean %.1f sd %.1f -> %s" % (head_mean, head_sd, "OK" if head_sd > 10 else "FAIL"))
    ok = ok and head_sd > 10

    teams = json.loads(GRID_JS.read_text(encoding="utf-8"))["teams"]
    bad = []
    for i, t in enumerate(teams):
        row, col = divmod(i, 4)
        x0, y0 = col * 640, 60 + row * 460
        mean, sd = stat(img, (x0 + 10, y0 + 10, x0 + 630, y0 + 350))
        strip_mean, strip_sd = stat(img, (x0, y0 + 360, x0 + 640, y0 + 460))
        live = t["hasVideo"]
        passed = (mean > 12 and sd > 8) if live else (mean < 12)
        passed = passed and strip_sd > 6
        if not passed:
            bad.append(t["key"])
        print("%-5s %-5s mean %6.1f sd %5.1f | strip sd %5.1f -> %s" %
              (t["key"], "LIVE" if live else "BLACK", mean, sd, strip_sd, "OK" if passed else "FAIL"))
    FRAME.unlink(missing_ok=True)
    print("cells   : %d/%d OK%s" % (12 - len(bad), 12, "" if not bad else "  bad=" + ",".join(bad)))
    sys.exit(0 if ok and not bad else 1)


if __name__ == "__main__":
    main()
