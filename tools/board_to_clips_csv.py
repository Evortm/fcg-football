# -*- coding: utf-8 -*-
r"""Export the live W{n} Video board as a classic-layout Video CSV.

W8's Video tab (jcxohg) had 37 columns with two wide clip blocks, which is
what fcg-clips-sheet/scripts/build_clips_sheet.py consumes. W13+ replaced it
with a compact board (bulh23): one row per team, day/time/status triplets per
drill, plus Remark / Rating / Weiyun video. This adapter maps that board plus
the published tagging dataset back into the classic CSV, so the Clips-sheet
skill stays the single writer of the sheet.

    python tools/board_to_clips_csv.py --week W14 --out w14-video-clips.csv

One CSV row per filmed take (status non-empty, not '--'). Published tagging
clips fill Dur 1 / Link 1 with a live URL; takes with no render yet stay blank
and carry a "render pending" note (--pending-label on the builder marks them).
"""
import argparse
import csv
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "tools"))
import fcg_week_flow as F  # noqa: E402

HEADER = [
    "Session", "Team", "Team", "Group", "Drill", "Window", "Status",
    "Video file",
    "Start", "Finish", "Building block", "Rating", "Notes", "Coaching",
    "P1", "P2", "P3", "P4", "P5", "P6",
    "Start", "Finish", "Building block", "Rating", "Notes", "Coaching",
    "P1", "P2", "P3", "P4", "P4", "P5", "P6",
    "Dur 1", "Link 1", "Dur 2", "Link 2",
]
SITE = "https://www.fcgfootball.com/tagging/"
PENDING = "NEW TUE PASS - tagging render pending"


def load_dataset(week):
    p = REPO / "tagging" / "data" / ("%s-data.js" % week.lower())
    if not p.exists():
        return {}
    t = p.read_text(encoding="utf-8")
    body = t[t.find("=") + 1:t.find(";\n(function")].strip()
    body = body.replace("window.PILOT.roster", "[]")
    try:
        d = json.loads(body)
    except Exception:
        return {}
    return {(c["team"], c["drill"], c.get("shotDay", "")): c
            for c in d.get("clips", [])}


def mmss(sec):
    n = int(round(float(sec)))
    return "%d:%02d" % (n // 60, n % 60)


def num(s):
    try:
        v = float(str(s).strip())
        return v if 0 < v <= 5 else ""
    except (TypeError, ValueError):
        return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--file-id", default="")
    ap.add_argument("--board", default="")
    a = ap.parse_args()

    cfg = json.loads((REPO / "tools" / "data" / "weeks.json").read_text(encoding="utf-8"))
    w = dict(F.resolve_week(cfg, a.week))
    if a.file_id:
        w["file_id"] = a.file_id
    if a.board:
        w["board"] = a.board
    board = F.read_board(cfg, w)
    ds = load_dataset(a.week)
    teams = cfg.get("teams", {})

    out = [HEADER]
    for b in board:
        key = b["team"]                       # e.g. U08-G
        stem = teams.get(key, {}).get("stem", key)
        for d in b["drills"]:
            status = (d["status"] or "").strip()
            if not status or status == "--":
                continue
            day = (d["day"] or "").strip() or "MON"
            tm = (d["time"] or "").strip()
            clip = ds.get((key, d["drill"], day))
            remark = (b["remarks"].get(d["drill"]) or "").strip()
            if remark in ("—", "-", "–"):
                remark = ""
            parts = ["%s · %s" % (w.get("topic") or "", w.get("topic_name") or "")]
            parts.append("filmed %s%s" % (day, (" " + tm) if tm else ""))
            if remark:
                parts.append(remark)
            if not clip:
                parts.append(PENDING)
            row = [""] * len(HEADER)
            row[0] = "%s-%s" % (a.week.upper(), day)
            row[1] = b["objective"]           # Team  (age band, e.g. U8)
            row[2] = key                      # Group (full team, e.g. U08-G)
            row[3] = b["group"]               # Squad (coach code, e.g. FE)
            row[4] = d["drill"]
            row[6] = status
            row[7] = "%s-%s.mp4" % (stem, d["drill"])
            row[11] = num(b["ratings"].get(d["drill"]))
            row[12] = " | ".join(p for p in parts if p)
            if clip:
                row[33] = mmss(clip["duration"])
                row[34] = SITE + clip["file"]
            out.append(row)

    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    with open(a.out, "w", encoding="utf-8-sig", newline="") as fh:
        csv.writer(fh).writerows(out)
    print("wrote %s: %d takes (%d with published renders, %d pending)"
          % (a.out, len(out) - 1,
             sum(1 for r in out[1:] if r[34]),
             sum(1 for r in out[1:] if not r[34])))
    for r in out[1:]:
        if not r[34]:
            print("  PENDING %s %s %s %s" % (r[0], r[2], r[4], r[7]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
