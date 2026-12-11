"""Pre-encode the W15 footage-gated tagging clips in parallel.

`fcg_week_flow.py data --week W15 --gate` reuses copies that are fresh and
duration-matching, but its manifest check still re-encodes a retake whose
pinned filename existed before. This driver produces the exact same filenames
AND writes the same manifest entries, so the dataset refresh needs no encodes.

Usage: python tools/w15_gate_encode.py [--workers 4]
"""
import argparse
import concurrent.futures
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import fcg_week_flow as F  # noqa: E402

WEEK = "W15"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    cfg = json.loads((ROOT / "tools/data/weeks.json").read_text(encoding="utf-8"))
    w = F.resolve_week(cfg, WEEK)
    rows = F.read_board(cfg, w)
    teams = cfg["teams"]
    footage, _ = F.load_footage(WEEK)
    _, templates = F.load_existing_data(WEEK)
    _, bak = F.load_existing_data(WEEK, F.TAG_DATA / ("%s-data.js.bak" % WEEK.lower()))
    prev_by_key = {(c.get("team"), c.get("drill")): c for c in templates.values()}
    for c in bak.values():
        prev_by_key.setdefault((c.get("team"), c.get("drill")), c)

    out_dir = ROOT / "tagging" / "media" / w["media_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = F.TOOLS_DATA / ("%s-media.json" % WEEK.lower())
    manifest = (json.loads(manifest_path.read_text(encoding="utf-8"))
                if manifest_path.exists() else {})
    ff = F.ffmpeg_exe()

    jobs, seen = [], set()
    for b, d in F.iter_board(rows):
        if d["status"] == F.REDO:
            continue
        tm = teams.get(b["team"])
        if not tm:
            continue
        info = footage.get((tm["stem"], d["drill"]))
        if not info or not info.get("hasVideo"):
            continue
        src = F.find_source(cfg, w, tm["stem"], d["drill"], d["day"])
        if not src:
            print("no raw take:", b["team"], d["drill"], flush=True)
            continue
        prev = prev_by_key.get((b["team"], d["drill"]))
        out_name = (Path(prev["file"]).name if prev and prev.get("file")
                    else (w.get("clip_name") or "").format(
                        topic=w["topic"], drill=d["drill"], stem=tm["stem"],
                        day=w.get("day_tag") or d["day"] or "MON"))
        out = out_dir / out_name
        if out in seen:
            continue
        seen.add(out)
        st = src.stat()
        fp = {"ino": getattr(st, "st_ino", 0), "size": st.st_size,
              "mtime_ns": getattr(st, "st_mtime_ns", 0)}
        src_dur = F.probe_duration(ff, src)
        out_dur = F.probe_duration(ff, out) if out.exists() else None
        entry = manifest.get(out_name)
        fresh = (out_dur is not None and entry is not None
                 and entry.get("fp") == fp and abs(out_dur - src_dur) <= 0.05
                 and st.st_mtime <= out.stat().st_mtime + 1)
        if fresh:
            print("fresh:", out_name, flush=True)
            continue
        jobs.append((src, out, out_name, fp, src_dur,
                     (d["day"] or w.get("day_tag") or "MON").upper(),
                     d["time"] or ""))

    print("to encode: %d (workers=%d)" % (len(jobs), args.workers), flush=True)

    def one(job):
        src, out, name, fp, dur, day, tm_str = job
        F.encode(ff, src, out, cfg["video_height"], cfg["video_crf"])
        got = F.probe_duration(ff, out)
        if abs(got - dur) > 0.05:
            raise RuntimeError("duration mismatch %s: %.3f vs %.3f" % (name, got, dur))
        return name, {"fp": fp, "duration": round(got, 3),
                      "day": day, "time": tm_str}, out.stat().st_size

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        for name, meta, size in ex.map(one, jobs):
            manifest[name] = meta
            print("encoded %s (%.1f MB)" % (name, size / 1048576.0), flush=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2),
                             encoding="utf-8")
    print("done: %d encoded, %d manifest entries" % (len(jobs), len(manifest)), flush=True)


if __name__ == "__main__":
    main()
