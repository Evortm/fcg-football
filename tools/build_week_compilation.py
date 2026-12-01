#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Build ONE team's WEEK COMPILATION from already-rendered Track 3 clips.

Rules (Easy, 2026-11-29, revised):
  * Drillbox cuts are EXCLUDED. Bare DRILLBOX rows never reach Track 3;
    legacy #drillbox PLAYER opt-ins are dropped here too.
  * Intro is EXACTLY 1.3 s: week number + real shoot dates, topic code + name
    (e.g. "D1 · Pressing the goalkeeper") and
    "FC Greenfield 深圳绿茵场足球俱乐部". No clip-count / cut-cue sentence.
  * 0.70 s lime-chevron cut cue between consecutive clips. NO outro/summary.
  * Clips play in session running order: ACT -> D1 -> D2 -> D3 -> TG, then
    start time. Inputs are the rendered <event_id>.mp4 files, so the concat
    is a lossless stream copy (no re-encode).

This is the standalone fast path: it rebuilds ONLY the compilation from clips
that already exist. The full chain (render -> compilation -> Weiyun -> sheet)
is `fcg_week_flow.py moments --week Wnn --overview <TEAM>`.

Examples:
  python tools/build_week_compilation.py --week W13 --squad RSB --dry-run
  python tools/build_week_compilation.py --week W13 --squad RSB
  python tools/build_week_compilation.py --week W13 --team U12-G --transition 0.4
"""
import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build_tag_moments as M  # noqa: E402

CONFIG = M.REPO / "tools" / "data" / "weeks.json"


def resolve_team(team, squad):
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    teams = cfg.get("teams", {})
    if squad:
        sq = squad.strip().upper()
        hits = [k for k, v in teams.items()
                if (v.get("group") or "").upper() == sq]
        if len(hits) != 1:
            raise SystemExit("squad %r resolves to %s" % (squad, hits or "no team"))
        return hits[0], sq
    if not team or not team.strip():
        raise SystemExit("pass --team U12-G or --squad RSB")
    t = team.strip()
    return t, (teams.get(t, {}).get("group") or "")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", default="W13")
    ap.add_argument("--team", default="", help="e.g. U12-G")
    ap.add_argument("--squad", default="", help="coach/group code, e.g. RSB")
    ap.add_argument("--transition", type=float, default=M.TRANSITION_S,
                    help="split-second cut cue between clips (0 disables)")
    ap.add_argument("--intro", type=float, default=M.INTRO_S,
                    help="intro slate seconds (spec: exactly 1.3)")
    ap.add_argument("--crf", type=int, default=28)
    ap.add_argument("--tags", default="")
    ap.add_argument("--data", default="")
    ap.add_argument("--source", default="",
                    help="CURRENT takes (defaults to SesVid/CURRENT); needed "
                         "to cut one merged clip for identical windows")
    ap.add_argument("--keep-duplicates", action="store_true",
                    help="do NOT merge tags with identical windows")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    wk = args.week.strip().upper()
    team, squad = resolve_team(args.team, args.squad)
    tags_path = (Path(args.tags) if args.tags else
                 M.REPO / "tools" / "data" / ("%s-tags-tab.csv" % wk.lower()))
    data_path = (Path(args.data) if args.data else
                 M.REPO / "tagging" / "data" / ("%s-data.js" % wk.lower()))
    tags = M.load_tags(tags_path)
    dataset = M.load_dataset(data_path)
    for t in tags:
        t["team"] = dataset[t["video_id"]]["team"]
    topic = dataset[tags[0]["video_id"]].get("topic", "").split("—")[0].strip() or wk

    picks = [t for t in tags if t["team"] == team and not t["drillbox"]
             and str(t["player_id"]).upper() != M.DRILLBOX_PLAYER_ID]
    picks.sort(key=lambda t: (M.PHASE_ORDER.get(t["phase"], 9), t["start"],
                              t["event_id"]))
    excluded = [t for t in tags if t["team"] == team and t["drillbox"]]
    bare = 0  # bare DRILLBOX rows never reach load_tags(); counted from the CSV
    import csv
    with open(tags_path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if ((r.get("player_id") or "").strip().upper() == "DRILLBOX"
                    and team.replace("-", "") in (r.get("video_id") or "")):
                bare += 1

    out_dir = M.OUT_ROOT / wk
    print("WEEK COMPILATION %s | %s (%s) | topic %s" % (wk, team, squad or "-", topic))
    print("  Drillbox excluded: %d bare rows + %d #drillbox player tags"
          % (bare, len(excluded)))
    print("  intro %.2f s | %s | %s · %s"
          % (args.intro, M.CLUB_NAME, wk, M.week_dates_label(wk)))
    print("  topic %s · %s" % (topic, M.topic_label(wk, topic)))
    groups = (M.compilation_groups(picks) if not args.keep_duplicates else
              [{"video_id": t["video_id"], "start": t["start"],
                "end": t["end"], "tags": [t]} for t in picks])
    merged = sum(1 for g in groups if len(g["tags"]) > 1)
    print("  %d clip(s) from %d player tags (%d identical windows merged), "
          "%.2f s cut cue, NO outro/summary"
          % (len(groups), len(picks), merged, args.transition))
    total = 0.0
    for i, g in enumerate(groups, 1):
        first = g["tags"][0]
        if len(g["tags"]) == 1:
            p = out_dir / ("%s.mp4" % first["event_id"])
            sec = M.duration_of(p) if p.exists() else first["seconds"]
            label = first["player"]
            note = "" if p.exists() else "   [MISSING RENDER]"
        else:
            sec = first["seconds"]
            label = " + ".join(t["player"] for t in g["tags"])
            note = "   [ONE CUT / ALL NAMES]"
        total += sec
        print("  %2d. %-8s %-18s %6.2fs  %s%s"
              % (i, first["phase"], first["t_start"], sec, label, note))
    expected = args.intro + total + max(0, len(groups) - 1) * args.transition
    print("  expected runtime ~ %.2f s (%.2f s of footage, no outro)"
          % (expected, total))
    if args.dry_run:
        return
    if not picks:
        raise SystemExit("no non-Drillbox clips for %s" % team)
    missing = [str(out_dir / ("%s.mp4" % t["event_id"])) for t in picks
               if not (out_dir / ("%s.mp4" % t["event_id"])).exists()]
    if missing:
        raise SystemExit("render the moments first; missing:\n  " + "\n  ".join(missing))

    tmp = tempfile.TemporaryDirectory(prefix="fcg-comp-")
    try:
        dst, used = M.build_compilation(
            team, tags, out_dir, wk, topic, args.crf, tmp.name,
            transition_s=args.transition, intro_s=args.intro,
            squad=squad, dataset=dataset,
            source_root=Path(args.source) if args.source else M.DEFAULT_SOURCE,
            merge_identical=not args.keep_duplicates)
    finally:
        tmp.cleanup()
    seconds = M.duration_of(dst)
    print("  -> %s  %.2f s, %.1f MB" % (dst.name, seconds, dst.stat().st_size / 1048576))
    if abs(seconds - expected) > 1.0:
        print("  WARNING: runtime deviates from the expected %.2f s" % expected)

    # Stage under the readable Weiyun filename and register it for the uploader.
    stage_dir = M.WEIYUN_ROOT / wk
    stage_dir.mkdir(parents=True, exist_ok=True)
    name = "%s-%s-WEEK-COMPILATION.mp4" % (wk, team.replace("-", ""))
    staged_path = stage_dir / name
    if staged_path.resolve() != dst.resolve():
        shutil.copy2(dst, staged_path)
    stage_json = M.REPO / "tools" / "data" / ("%s-weiyun-staging.json" % wk.lower())
    manifest = json.loads(stage_json.read_text(encoding="utf-8")) if stage_json.exists() else {}
    manifest["overview"] = str(staged_path)
    stage_json.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                          encoding="utf-8")
    print("  staged -> %s" % staged_path)
    print("  uploader input -> %s (key 'overview')" % stage_json)


if __name__ == "__main__":
    main()
