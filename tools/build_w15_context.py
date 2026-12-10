#!/usr/bin/env python3
"""Build the A2 drill context + W15 MC teamlist consumed by the tagging app
and by both overlay renderers.

Sources (nothing invented):
  tools/data/a2-data.json          snapshot of https://drillbox.fcgfootball.com/a2/data.json
                                   (revision 1722, "Published 7 December 2026")
  W15-2026Fall / List tab          LIVE, via tools/w15_list_teamlists.py

Outputs:
  tools/data/a2-drill-text.json    Python-side (overlay renderers)
  tagging/data/drill-text.js       window.FCG_DRILL_TEXT
  tagging/data/teamlist-w15.js     window.FCG_TEAMLIST (live List pull)

Easy, 2026-12-10: "Take the right players. And the right scores:
List!M:M is the score for AGI". The teamlist is now read from the live
weekfile List tab per clip/session; the old w15-mc-teamlist.json paste is
only an offline fallback. Run again after a new drillbox revision or a
List edit. No publishing, no Tencent Docs writes.
"""
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
DATA = REPO / "tools" / "data"
TAGDATA = REPO / "tagging" / "data"

# Verbatim from /a2/app.js `const names={...}` — the "Focus points · Assess" labels.
FOCUS_NAMES = {
    "receiving": "Actions with ball · Receiving",
    "insights-in": "Game Insight · In possession",
    "agility-endurance": "PD & GK · Agility / Endurance",
    "passing": "Actions with ball · Passing",
    "finishing": "Actions with ball · Finishing",
    "without-ball-in": "Actions without ball · In possession",
    "strength-reaction": "PD & GK · Strength & Reaction",
    "motivation": "Mindset · Motivation",
    "technical": "Communication · Technical",
    "social": "Communication · Social",
    "goalkeeping": "PD & GK · Goalkeeping",
}
PARTS = {"Activation": "ACT", "Drill 1": "D1", "Drill 2": "D2", "Drill 3": "D3"}


def js(filename, varname, obj):
    (TAGDATA / filename).write_text(
        "window.%s = %s;\n" % (varname, json.dumps(obj, ensure_ascii=False, indent=2)),
        encoding="utf-8")


def main():
    raw = json.loads((DATA / "a2-data.json").read_text(encoding="utf-8"))
    out = {"topic": raw["topic"], "revision": raw["revision"], "date": raw["date"],
           "source": "https://drillbox.fcgfootball.com/a2/data.json",
           "focusNames": FOCUS_NAMES, "ages": {}}
    count = 0
    for age in raw["ages"]:
        key = "U%d" % age["age"]
        per_phase = {}
        for drill in age["drills"]:
            phase = PARTS.get(drill.get("part"))
            if not phase:
                continue
            focus = [{"id": o["focusId"],
                      "label": FOCUS_NAMES.get(o["focusId"], o["focusId"]),
                      "text": o["text"]}
                     for o in (drill.get("observations") or [])]
            per_phase[phase] = {
                "title": drill.get("title", ""),
                "objective": drill.get("goal", ""),
                "success": drill.get("success", ""),
                "focus": focus,
                "assess": [f["id"] for f in focus],
                "weekFocusIds": drill.get("weekFocusIds") or age.get("weeklyFocusIds", []),
                "inactive": drill.get("inactiveFocusTexts", {}),
            }
            count += 1
        out["ages"][key] = {"weekFocusIds": age.get("weeklyFocusIds", []),
                            "phases": per_phase}
    (DATA / "a2-drill-text.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    js("drill-text.js", "FCG_DRILL_TEXT", out)

    # LIVE List pull: per-clip/session rosters, FP scores G/I/K/M (M = AGI).
    # w15_list_teamlists.py also content-hash busts the teamlist loader.
    try:
        import w15_list_teamlists
        tl = w15_list_teamlists.build()
    except Exception as exc:                     # offline fallback, never invented
        print("  ! live List pull failed (%s); using the saved MC paste" % exc,
              file=sys.stderr)
        tl = json.loads((DATA / "w15-mc-teamlist.json").read_text(encoding="utf-8"))
        order = tl["ratingOrder"]
        tl["players"] = [dict(p, ratingsByFocus=dict(zip(order, p["ratings"])))
                         for p in tl["players"]]
        js("teamlist-w15.js", "FCG_TEAMLIST", tl)
    (DATA / "w15-teamlist-resolved.json").write_text(
        json.dumps(tl, ensure_ascii=False, indent=2), encoding="utf-8")

    u6 = out["ages"]["U6"]["phases"]["ACT"]
    print("drill text: %d age/phase cells, revision %s" % (count, out["revision"]))
    print("U6 ACT objective: %s" % u6["objective"])
    print("U6 ACT success:   %s" % u6["success"])
    for f in u6["focus"]:
        print("  assess: %-20s %s / %s" % (f["id"], f["label"], f["text"]))
    print("teamlist: %d default players, %s %s, %d clip rosters" %
          (len(tl["players"]), tl["week"], tl["session"],
           len(tl.get("clipSessions", {}))))


if __name__ == "__main__":
    main()
