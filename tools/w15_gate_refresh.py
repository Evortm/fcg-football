"""One-command W15 review-gate refresh (Easy, 2026-12-11).

Input is the cloud DB dump of the live WATCH & RATE scores, shaped like the
result of:

  SELECT json_agg(json_build_object(
    'k', team_key || '|' || part,
    'a', CASE WHEN organization+learning_time+focus_points+inspire_engage = 0
              THEN NULL ELSE round((organization+...)/4.0, 2) END,
    'r', remark,
    's', json_build_array(organization, learning_time, focus_points, inspire_engage)
  )) FROM fcg_training_reviews WHERE week='W15' AND topic='A2';

Pass that JSON on stdin (or with --review <file>). The driver then:
  1. writes tools/data/w15-review-db.json (the app-facing snapshot),
  2. pre-encodes any new/retaken 540p clips in parallel,
  3. rebuilds tagging/data/w15-data.js with the live gate,
  4. bumps ALL ?v= cache versions in tagging/index.html.

It never touches Tencent Docs, CURRENT, the ratings site or git.

Usage:
  cat review.json | python tools/w15_gate_refresh.py
  python tools/w15_gate_refresh.py --review review.json --skip-encode
"""
import argparse
import datetime
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
SNAPSHOT = TOOLS / "data/w15-review-db.json"
INDEX = ROOT / "tagging/index.html"


def read_rows(src):
    raw = Path(src).read_text(encoding="utf-8") if src else sys.stdin.read()
    obj = json.loads(raw)
    if isinstance(obj, dict):
        if "rows" in obj and isinstance(obj["rows"], list) and obj["rows"] and isinstance(obj["rows"][0], dict) and "a" in obj["rows"][0]:
            rows = obj["rows"]                 # already a snapshot
        elif "rows" in obj and isinstance(obj["rows"], list):
            rows = obj["rows"]                 # {"rows": <sql json_agg>}
            if len(rows) == 1 and isinstance(rows[0], dict) and "rows" in rows[0]:
                rows = rows[0]["rows"]         # MCP-style [{"rows": [...]}]
        else:
            rows = [obj]
    else:
        rows = obj
        if len(rows) == 1 and isinstance(rows[0], dict) and "rows" in rows[0]:
            rows = rows[0]["rows"]
    if not isinstance(rows, list) or not rows or "k" not in rows[0]:
        raise SystemExit("Expected a list of {k,a,r,s} review rows")
    return rows


def run(cmd):
    print(">>", " ".join(str(c) for c in cmd), flush=True)
    subprocess.run([str(c) for c in cmd], cwd=str(ROOT), check=True)


def bump_versions(stamp):
    s = INDEX.read_text(encoding="utf-8")
    tag = "w15g-" + stamp
    s = re.sub(r"(\?v=)[^\"]+", lambda m: m.group(1) + tag, s)
    INDEX.write_text(s, encoding="utf-8")
    print("cache versions ->", tag, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--review", default="", help="file with the DB dump (default: stdin)")
    ap.add_argument("--skip-encode", action="store_true")
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()

    rows = read_rows(args.review)
    now = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S+08:00")
    payload = {
        "_comment": "Live W15/A2 ratings snapshot from fcg_training_reviews; "
                    "refresh with tools/w15_gate_refresh.py.",
        "updated_at": now,
        "rows": rows,
    }
    SNAPSHOT.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    stamp = hashlib.sha1(json.dumps(rows, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:10]
    print("snapshot: %d rows, %s" % (len(rows), now), flush=True)

    if not args.skip_encode:
        run([sys.executable, TOOLS / "w15_gate_encode.py", "--workers", str(args.workers)])
    run([sys.executable, TOOLS / "fcg_week_flow.py", "data", "--week", "W15", "--gate",
         "--review", SNAPSHOT])
    bump_versions(stamp)
    print("done", flush=True)


if __name__ == "__main__":
    main()
