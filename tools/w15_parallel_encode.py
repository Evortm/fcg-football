"""Pre-encode the W15/A2 PASS takes to 540p tagging copies, 4 at a time.

`fcg_week_flow.py data --week W15` checks the output file's mtime and duration;
fresh, duration-matching copies are reused instead of being encoded again, so
this script only has to produce the exact `clip_name` files. It deliberately
does NOT touch the Tencent Docs Video/Tags tabs.

Usage: python tools/w15_parallel_encode.py [--workers 4]
"""
import argparse
import concurrent.futures
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import fcg_week_flow as F  # noqa: E402

WEEK, TOPIC = "W15", "A2"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    cfg = json.loads((ROOT / "tools/data/weeks.json").read_text(encoding="utf-8"))
    cfg["weeks"][WEEK]["topic"] = TOPIC
    cfg["weeks"][WEEK]["topic_code"] = TOPIC + "F"
    w = F.resolve_week(cfg, WEEK)
    rows = F.read_board(cfg, w)
    teams = cfg["teams"]
    out_dir = ROOT / "tagging" / "media" / w["media_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    ff = F.ffmpeg_exe()

    jobs, seen = [], set()
    for b, d in F.iter_board(rows):
        if d["status"] != F.PASS:
            continue
        tm = teams.get(b["team"])
        if not tm:
            continue
        src = F.find_source(cfg, w, tm["stem"], d["drill"], d["day"])
        if not src:
            print("no take:", b["team"], d["drill"])
            continue
        name = w["clip_name"].format(
            topic=w["topic"], drill=d["drill"], stem=tm["stem"],
            day=w.get("day_tag") or d["day"] or "MON")
        out = out_dir / name
        if out in seen:
            continue
        seen.add(out)
        if out.exists():
            print("exists:", out.name)
            continue
        jobs.append((src, out))

    print("to encode: %d (workers=%d)" % (len(jobs), args.workers), flush=True)

    def one(pair):
        src, out = pair
        F.encode(ff, src, out, cfg["video_height"], cfg["video_crf"])
        return out.name, out.stat().st_size

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        for name, size in ex.map(one, jobs):
            print("encoded %s (%.1f MB)" % (name, size / 1048576.0), flush=True)
    print("done: %d files in %s" % (len(jobs), out_dir), flush=True)


if __name__ == "__main__":
    main()
