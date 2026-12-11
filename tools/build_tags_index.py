#!/usr/bin/env python3
"""Build the CLIPS/TAGS week folders and the dashboard index from Track 3 data.

Reads (nothing is typed by hand):
  tools/data/weeks.json                     week metadata
  tools/data/wNN-weiyun-links.json         event_id -> filename + Weiyun share URL
  tools/data/wNN-<team>-weiyun-links.json  mid-week per-team additions
  ../track3-staging/rendered/manifest.json  event_id -> team/player/comment/duration
  ../track3-staging/weiyun/<WEEK>/          readable final mp4s

Writes:
  <root>/tags-index.json                  the only file the dashboard reads
  <root>/<WEEK>/tags.json                 per-week slice
  <root>/<WEEK>/<filename>.mp4             hardlinks (zero extra disk)
  <root>/_archive/                        home for superseded re-tags

Safe to re-run: existing files are never deleted or overwritten. Hardlinks that
already point at the same source are left alone; conflicting names are reported.
"""
import argparse
import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DATA = REPO / "tools" / "data"
STAGING = REPO.parent / "track3-staging"
DEFAULT_ROOT = Path(r"C:\Users\munni\Documents\Dashboard\CLIPS\TAGS")

FN_RE = re.compile(
    r"^(?P<week>W\d+)-(?P<team>U\d+[A-Z]?)-"
    r"(?P<drill>ACT|AC|D1|D2|D3|WEEK-COMPILATION)"
    r"(?:-(?P<player>.+))?\.mp4$", re.I)
DAY_RE = re.compile(r"-(MON|TUE|WED|THU|FRI|SAT|SUN)-", re.I)


def load(path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def parse_filename(name):
    m = FN_RE.match(name)
    if not m:
        return {}
    d = m.groupdict()
    team = d["team"].upper()
    if len(team) >= 3 and team[-1] in "GBW" and "-" not in team:
        team = team[:-1] + "-" + team[-1]
    return {"week": d["week"].upper(), "team": team,
            "drill": d["drill"].upper(), "player": d["player"]}


def collect_comps(d, comps):
    """`overview` can be a flat object; `overviews` is keyed by team. Dedupe by filename."""
    for key in ("overview", "overviews"):
        obj = d.get(key) or {}
        if not isinstance(obj, dict):
            continue
        if obj.get("filename"):
            comps.setdefault(obj["filename"], (key, obj))
            continue
        for k, v in obj.items():
            if isinstance(v, dict) and v.get("filename"):
                comps.setdefault(v["filename"], (k, v))


def merge_links(week):
    """Main link file wins; per-team files add events not in the main file."""
    wl = week.lower()
    main_path = DATA / ("%s-weiyun-links.json" % wl)
    main = load(main_path)
    if main is None:
        return None
    files = dict(main.get("files", {}))
    comps = {}
    collect_comps(main, comps)
    extra = 0
    for p in sorted(DATA.glob("%s-*-weiyun-links.json" % wl)):
        if p == main_path:
            continue
        d = load(p, {}) or {}
        for eid, v in (d.get("files") or {}).items():
            if eid not in files:
                files[eid] = v
                extra += 1
        collect_comps(d, comps)
    return {"main": main, "files": files, "comps": comps, "extra": extra}


def shot_date(meta, week_cfg):
    vid = meta.get("video_id") or ""
    m = DAY_RE.search(vid)
    if not m:
        return None
    return (week_cfg.get("session_dates") or {}).get(m.group(1).upper())


def build(args):
    root = Path(args.root)
    weeks_cfg = (load(DATA / "weeks.json", {}) or {}).get("weeks", {})
    rendered = load(STAGING / "rendered" / "manifest.json", {}) or {}
    entries = rendered.get("entries", {})
    if args.weeks:
        weeks = args.weeks
    else:
        found = set()
        for p in DATA.glob("w*-weiyun-links.json"):
            m = re.match(r"^(w\d+)-weiyun-links\.json$", p.name, re.I)
            if m:
                found.add(m.group(1).upper())
        planned = [w for w, c in weeks_cfg.items() if c.get("state") == "planned"]
        if planned:
            found.add(min(planned))
        weeks = sorted(found, key=lambda w: int(w[1:]))

    (root / "_archive").mkdir(parents=True, exist_ok=True)
    all_tags, all_comps, week_summary, report = [], [], {}, []

    for week in weeks:
        (root / week).mkdir(parents=True, exist_ok=True)
        cfg = weeks_cfg.get(week, {})
        topic = cfg.get("topic")
        bundle = merge_links(week)
        files, comps = (bundle["files"], bundle["comps"]) if bundle else ({}, {})
        linked = skipped = conflict = missing = 0

        def place(info, dst):
            nonlocal linked, skipped, conflict, missing
            src = info.get("local")
            if not src or not os.path.isfile(src):
                missing += 1
                return False
            if dst.exists():
                if os.path.samefile(src, dst):
                    skipped += 1
                    return True
                conflict += 1
                return False
            os.link(src, dst)
            if not os.path.samefile(src, dst):
                conflict += 1
                return False
            linked += 1
            return True

        for event_id, info in sorted(files.items()):
            fn = info.get("filename") or ""
            meta = entries.get(event_id, {})
            p = parse_filename(fn)
            dst = root / week / fn
            ok = place(info, dst) if fn else False
            all_tags.append({
                "event_id": event_id,
                "week": week,
                "topic": topic,
                "team": meta.get("team") or p.get("team"),
                "drill": (meta.get("phase") or p.get("drill") or "").upper(),
                "player": meta.get("player") or p.get("player"),
                "player_id": meta.get("player_id"),
                "file": "%s/%s" % (week, fn),
                "weiyun_url": info.get("share_url"),
                "weiyun_file_id": info.get("file_id"),
                "folder_share_url": bundle["main"].get("folder_share_url") if bundle else None,
                "duration": meta.get("seconds"),
                "bytes": info.get("size") or meta.get("bytes"),
                "sha256": info.get("sha256"),
                "shot_date": shot_date(meta, cfg),
                "shot_day": (DAY_RE.search(meta.get("video_id") or "").group(1).upper()
                             if DAY_RE.search(meta.get("video_id") or "") else None),
                "video_id": meta.get("video_id"),
                "source": meta.get("source"),
                "comment": meta.get("comment"),
                "observations": meta.get("observations"),
                "reviewer": meta.get("reviewer"),
                "confirmation": meta.get("confirmation"),
                "drillbox": bool(meta.get("drillbox")),
                "local_available": ok,
            })

        for fn, (key, info) in sorted(comps.items()):
            p = parse_filename(fn)
            dst = root / week / fn
            ok = place(info, dst)
            all_comps.append({
                "week": week,
                "topic": topic,
                "team": p.get("team") or (key if re.match(r"^U\d+[-A-Z]", key) else None),
                "file": "%s/%s" % (week, fn),
                "weiyun_url": info.get("share_url"),
                "weiyun_file_id": info.get("file_id"),
                "folder_share_url": bundle["main"].get("folder_share_url") if bundle else None,
                "bytes": info.get("size"),
                "sha256": info.get("sha256"),
                "local_available": ok,
            })

        wtags = [t for t in all_tags if t["week"] == week]
        wcomps = [c for c in all_comps if c["week"] == week]
        (root / week / "tags.json").write_text(json.dumps({
            "version": 1, "week": week, "topic": topic,
            "folder_share_url": bundle["main"].get("folder_share_url") if bundle else None,
            "tags": wtags, "compilations": wcomps,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        week_summary[week] = {
            "topic": topic,
            "topic_name": cfg.get("topic_name"),
            "state": cfg.get("state"),
            "session_dates": cfg.get("session_dates"),
            "tags": len(wtags), "compilations": len(wcomps),
            "folder_share_url": bundle["main"].get("folder_share_url") if bundle else None,
        }
        report.append((week, len(wtags), len(wcomps), linked, skipped, conflict, missing,
                      bundle["extra"] if bundle else 0))

    index = {
        "version": 1,
        "updated": datetime.now().astimezone().isoformat(timespec="seconds"),
        "convention": "TAGS/<WEEK>/<filename> — week-first, flat files; metadata lives here",
        "rules": [
            "Player-tagged Track 3 moments stay WEIYUN only; never publish tagged-videos/ on Pages",
            "Drillbox opt-ins live in CLIPS/DRILLBOX/<topic> and drillbox-videos/",
            "Team / drill / player are metadata fields, never folder levels",
            "Re-tags: move the superseded clip into _archive/<WEEK>/, never overwrite in place",
        ],
        "sources": {
            "weeks": "fcg-football/tools/data/weeks.json",
            "links": "fcg-football/tools/data/wNN-weiyun-links.json",
            "rendered_manifest": "track3-staging/rendered/manifest.json",
        },
        "weeks": week_summary,
        "tags": all_tags,
        "compilations": all_comps,
    }
    (root / "tags-index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")

    print("week  tags comps linked present conflict missing extra")
    for row in report:
        print("%-5s %4d %5d %6d %7d %8d %7d %5d" % row)
    print("index -> %s (%d tags, %d compilations)" %
          (root / "tags-index.json", len(all_tags), len(all_comps)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(DEFAULT_ROOT))
    ap.add_argument("--weeks", nargs="+", default=None,
                    help="default: auto-discover weeks from link files + next planned week")
    build(ap.parse_args())


if __name__ == "__main__":
    main()
