"""W15: erase ratings when a team/phase gets a new video.

Run this as part of every video update: link the new takes into
SesVid/CURRENT, rebuild with `build_w15_track1.py parts --force`, then:

  python tools/w15_footage_reset.py plan     # dry run: what will be erased
  python tools/w15_footage_reset.py apply    # erase locally, emit SQL
  python tools/w15_footage_reset.py sql      # print the cloud SQL only

`init` is a one-time setup: it records the current takes as the baseline and
stamps them onto the rating rows WITHOUT erasing anything.

Resets are recorded in track1/w15-footage-resets.json. tools/sync_w15_ratings.py
pull honours that ledger, so a later Tencent-sheet refresh cannot bring the old
scores back. The published page also enforces it at runtime (w15.html).
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from w15_footprint import OUT, load_grid, footage_map, footage_epoch

BASELINE = OUT / "w15-footage-state.json"
LEDGER = OUT / "w15-footage-resets.json"
PLAN = OUT / "w15-reset-plan.json"
SQL = OUT / "w15-rating-reset.sql"
GRID_JSON = OUT / "w15-grid.json"
GRID_JS = OUT / "w15-grid.js"
RATINGS_JSON = OUT / "w15-ratings.json"
RATINGS_JS = OUT / "w15-ratings.js"

PART_TO_PHASE = {"activation": "ACT", "drill1": "D1",
                 "drill2": "D2", "drill3": "D3"}
PHASE_TO_PART = {v: k for k, v in PART_TO_PHASE.items()}
WEEK, TOPIC = "W15", "A2"


def load(path, default=None):
    if not Path(path).exists():
        return default
    return json.loads(Path(path).read_text(encoding="utf-8"))


def dump(path, obj, indent=2):
    Path(path).write_text(json.dumps(obj, ensure_ascii=False, indent=indent), encoding="utf-8")


def write_ratings(obj):
    dump(RATINGS_JSON, obj)
    RATINGS_JS.write_text(
        "window.W15_RATINGS = " + json.dumps(obj, ensure_ascii=False) + ";\n",
        encoding="utf-8")


def patch_grid(m, epoch):
    G = load_grid()
    for ph in G["phases"]:
        for t in G["parts"][ph]["teams"]:
            t["take"] = m.get(t["key"] + "|" + ph)
    G["teams"] = G["parts"]["ACT"]["teams"]
    G["footageEpoch"] = epoch
    dump(GRID_JSON, G)
    GRID_JS.write_text(
        "window.W15_GRID = " + json.dumps(G, ensure_ascii=False) + ";\n",
        encoding="utf-8")


def stamp_ratings(m, epoch):
    R = load(RATINGS_JSON)
    if not R:
        raise SystemExit("w15-ratings.json missing - run sync_w15_ratings.py pull first")
    for t in R["teams"]:
        for r in t["rows"]:
            ph = PART_TO_PHASE.get(r["part"])
            r["take"] = m.get(t["key"] + "|" + ph) if ph else None
    R["footageEpoch"] = epoch
    write_ratings(R)


def changed_rows(cur, base):
    """Only rows that now HAVE footage and whose take changed (or is new)."""
    out = []
    for k in sorted(cur):
        if cur[k] and cur[k] != base.get(k):
            team, ph = k.split("|")
            out.append({"key": k, "team": team, "phase": ph,
                        "part": PHASE_TO_PART[ph],
                        "oldTake": base.get(k), "newTake": cur[k]})
    return out


def scores_for(team, part):
    R = load(RATINGS_JSON, {})
    for t in R.get("teams", []):
        if t["key"] != team:
            continue
        for r in t["rows"]:
            if r["part"] == part:
                return list(r.get("scores", [])), r.get("remark", "")
    return [], ""


def where(rows):
    if not rows:
        return ""
    return " OR ".join(
        f"(team_key='{r['team']}' AND part='{r['part']}')" for r in rows)


def sql_statements(rows):
    w = where(rows)
    cols = ("organization=0, learning_time=0, focus_points=0, "
            "inspire_engage=0, remark='', updated_by='footage-reset', "
            "updated_at=now()")
    return [
        f"UPDATE fcg_training_reviews SET {cols} "
        f"WHERE week='{WEEK}' AND topic='{TOPIC}' AND ({w});",
        f"UPDATE fcg_w15_ratings SET {cols} WHERE ({w});",
    ]


def init():
    cur = footage_map(load_grid())
    epoch = footage_epoch(cur)
    dump(BASELINE, {"week": WEEK, "topic": TOPIC, "footageEpoch": epoch,
                    "takes": cur, "initializedAt": now()})
    if not LEDGER.exists():
        dump(LEDGER, [])
    patch_grid(cur, epoch)
    stamp_ratings(cur, epoch)
    print(f"baseline set: {sum(1 for v in cur.values() if v)}/48 takes, epoch {epoch}")
    print("no ratings erased - run 'plan' after the next rebuild.")


def plan(write=True):
    base = load(BASELINE)
    if not base:
        raise SystemExit("no baseline - run w15_footage_reset.py init first")
    cur = footage_map(load_grid())
    rows = changed_rows(cur, base.get("takes", {}))
    for r in rows:
        sc, remark = scores_for(r["team"], r["part"])
        r["scores"] = sc
        r["remark"] = remark
    if write:
        dump(PLAN, {"checkedAt": now(), "footageEpoch": footage_epoch(cur),
                    "rows": rows})
    return rows, cur, base


def apply():
    rows, cur, base = plan(write=False)
    if not rows:
        print("no new footage - nothing to erase")
        return
    stamp_ratings(cur, footage_epoch(cur))
    R = load(RATINGS_JSON)
    ledger = load(LEDGER, [])
    for r in rows:
        for t in R["teams"]:
            if t["key"] != r["team"]:
                continue
            for row in t["rows"]:
                if row["part"] != r["part"]:
                    continue
                r["erasedScores"] = list(row.get("scores", []))
                r["erasedRemark"] = row.get("remark", "")
                row["scores"] = [0, 0, 0, 0]
                row["remark"] = ""
                row["sheetAverage"] = 0
                row["take"] = r["newTake"]
                break
        ledger.append({"team": r["team"], "part": r["part"],
                       "phase": r["phase"], "take": r["newTake"],
                       "previousTake": r["oldTake"], "resetAt": now(),
                       "erasedScores": r["erasedScores"],
                       "erasedRemark": r["erasedRemark"]})
    R["footageEpoch"] = footage_epoch(cur)
    R["lastFootageReset"] = now()
    write_ratings(R)
    dump(LEDGER, ledger)
    dump(PLAN, {"appliedAt": now(), "rows": rows})
    base["takes"] = cur
    base["footageEpoch"] = footage_epoch(cur)
    base["updatedAt"] = now()
    dump(BASELINE, base)
    patch_grid(cur, footage_epoch(cur))
    stmts = sql_statements(rows)
    SQL.write_text("\n\n".join(stmts) + "\n", encoding="utf-8")
    print(f"erased {len(rows)} rows locally; cloud SQL -> {SQL.name}")
    for r in rows:
        print(f"  {r['team']:5s} {r['phase']:3s}  {r['erasedScores']}  "
              f"remark={r['erasedRemark']!r}")
    print("\nrun both statements with the cloud SQL tool (one per call).")


def now():
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", nargs="?", default="plan",
                    choices=["init", "plan", "apply", "sql"])
    a = ap.parse_args()
    if a.mode == "init":
        init()
    elif a.mode == "apply":
        apply()
    elif a.mode == "sql":
        rows, _, _ = plan(write=False)
        print("\n\n".join(sql_statements(rows)) if rows else "-- no new footage")
    else:
        rows, _, _ = plan()
        print(f"{len(rows)} row(s) would be erased:")
        for r in rows:
            print(f"  {r['team']:5s} {r['phase']:3s}  scores={r['scores']}  "
                  f"remark={r['remark']!r}")


if __name__ == "__main__":
    main()
