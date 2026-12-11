#!/usr/bin/env python3
"""W15 tagging teamlists, read from the LIVE weekfile `List` tab.

Easy, 2026-12-10: "Take the right players. And the right scores:
List!M:M is the score for AGI".

Source of truth:
  W15-2026Fall  file_id DCHuMnKdCccm
  List          sheet_id r7mbwv

Column map (0-based, A1 notation in brackets):
  A(0)  observer       B(1)  player key YYYY-Nickname-Chinese
  C(2)  session        E(4)  team       F(5)  group
  G(6)  REC score      I(8)  INS score
  K(10) SOC score      M(12) AGI score  <-- Easy's rule
  H/J/L/N are the rating counts, never used as scores.

A clip's teamlist = the rows of the ONE List session that matches the clip's
group + shoot day + shoot time. Scores therefore belong to the same training
session as the video, not to the fixed Monday MC paste. A session with a single
dominant group (>=70% of its rows) also keeps its guests (the two PAR kids who
trained with MC on Monday); shared HB sessions are filtered to the clip's group.

Outputs:
  tagging/data/teamlist-w15.js        window.FCG_TEAMLIST (sessions + clipSessions)
  tools/data/w15-list-teamlists.json  readable audit snapshot

No writes to Tencent Docs. Safe to re-run; it only replaces local files.
"""
import collections
import datetime
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import fcg_week_flow as F  # noqa: E402

FILE_ID = "DCHuMnKdCccm"
LIST_SHEET = "r7mbwv"
PLAYERS_SHEET = "x8mhg5"
WEEK_TITLE = "W15-2026Fall"

RATING_ORDER = ["receiving", "insights-in", "social", "agility-endurance"]
SCORE_COLS = [6, 8, 10, 12]          # G / I / K / M
SCORE_LETTERS = ["G", "I", "K", "M"]
ASSESS = ["receiving", "agility-endurance"]
DAY_PREFIX = {"MON": "1-MON", "TUE": "2-TUE", "WED": "3-WED",
              "THU": "4-THU", "FRI": "5-FRI", "SAT": "6-SAT", "SUN": "7-SUN"}
TIME_RE = re.compile(r"(\d{2}:\d{2})\s*--\s*(\d{2}:\d{2})")

OUT_JS = ROOT / "tagging" / "data" / "teamlist-w15.js"
OUT_JSON = ROOT / "tools" / "data" / "w15-list-teamlists.json"
INDEX = ROOT / "tagging" / "index.html"


def cell_rows(sheet_id, r0, r1, c0, c1):
    """Exact cell alignment; numeric cells live in number_value, not string_value."""
    d = F.call("get_cell_data", {"file_id": FILE_ID, "sheet_id": sheet_id,
                                 "return_csv": False,
                                 "start_row": r0, "end_row": r1,
                                 "start_col": c0, "end_col": c1})
    rows = {}
    for c in d.get("cells") or []:
        v = c.get("string_value", "")
        if c.get("value_type") == "NUMBER":
            v = c.get("number_value")
        rows.setdefault(c["row"], {})[c["col"]] = v
    return rows


def list_row_count():
    """The List tab grows every session; a fixed 1000-row window silently
    dropped the newest sign-ups (Easy, 2026-12-11: "namelist per team is not
    updated anymore"). Read the live row count instead of guessing."""
    for s in F.sheets(FILE_ID):
        if s.get("sheet_id") == LIST_SHEET:
            return max(1, int(s.get("row_count") or 1))
    return 1000


def read_list():
    rows = {}
    last = list_row_count() - 1
    for r0 in range(0, last + 1, 200):
        rows.update(cell_rows(LIST_SHEET, r0, min(r0 + 199, last), 0, 13))
    return rows


def roster_names():
    rows = cell_rows(PLAYERS_SHEET, 0, 399, 1, 1)
    out = {}
    for r, c in rows.items():
        name = str(c.get(1, "") or "").strip()
        if name and "-" in name:
            out[name.lower()] = name
    return out


def num(v):
    if v is None or v == "":
        return None
    try:
        n = float(v)
    except (TypeError, ValueError):
        return None
    return n if n > 0 else None


def parse_player(row, canonical):
    key = str(row.get(1, "") or "").strip()
    if not key or "-" not in key:
        return None
    parts = key.split("-")
    year = parts[0]
    cn = "-".join(parts[2:]) if len(parts) > 2 else ""
    nick = parts[1] if len(parts) > 1 else key
    roster_key = canonical.get(key.lower(), key)
    if roster_key != key:
        rp = roster_key.split("-")
        if len(rp) > 1:
            nick = rp[1]                 # display the roster spelling (Max/Ethan/Lin)
    scores = [num(row.get(c)) for c in SCORE_COLS]
    return {
        "id": key,                      # verbatim List!B, so saved tags match the sheet
        "rosterId": roster_key,         # canonical Players-roster key when different
        "nickname": nick,
        "cn": cn,
        "year": year,
        "team": str(row.get(4, "") or "").strip(),
        "group": str(row.get(5, "") or "").strip(),
        "observer": str(row.get(0, "") or "").strip(),
        "current": scores[0],
        "ratings": scores,
        "ratingsByFocus": dict(zip(RATING_ORDER, scores)),
    }


def session_times(code):
    m = TIME_RE.search(code or "")
    return (m.group(1), m.group(2)) if m else ("", "")


def minutes(hhmm):
    if not hhmm or ":" not in hhmm:
        return None
    h, m = hhmm.split(":")[:2]
    try:
        return int(h) * 60 + int(m)
    except ValueError:
        return None


def pick_session(clip, sessions):
    """The ONE List session whose group/day/time matches this clip."""
    day = (clip.get("shotDay") or "").upper()
    prefix = DAY_PREFIX.get(day)
    if not prefix:
        return None
    group = (clip.get("group") or "").strip()
    cands = [code for code, s in sessions.items()
             if code.startswith(prefix) and
             any(p["group"] == group for p in s["players"])]
    if not cands:
        return None
    t = minutes(clip.get("shotTime") or "")
    if t is not None:
        def score(code):
            a, b = session_times(code)
            x, y = minutes(a), minutes(b)
            if x is not None and y is not None and x <= t <= y:
                return (0, 0)
            return (1, abs((x if x is not None else 0) - t))
        cands.sort(key=score)
    else:
        cands.sort(key=lambda code: -len(sessions[code]["players"]))
    return cands[0]


def clip_map():
    """Read the published W15 dataset without executing browser JS."""
    text = (ROOT / "tagging" / "data" / "w15-data.js").read_text(encoding="utf-8")
    start = text.find("{")
    end = text.find('\n  "roster": window.PILOT.roster')
    obj = json.loads(text[start:end].rstrip().rstrip(",") + "\n}")
    return obj["clips"]


def bust_cache(js_bytes):
    """Content hash: any List change invalidates the browser cache."""
    ver = "w15-" + hashlib.sha1(js_bytes).hexdigest()[:10]
    html = INDEX.read_text(encoding="utf-8")
    new = re.sub(r"(data/teamlist-w15\.js\?v=)[^\"]+",
                 lambda m: m.group(1) + ver, html)
    if new != html:
        INDEX.write_text(new, encoding="utf-8")
    return ver


def build():
    raw = read_list()
    canonical = roster_names()
    by_session = collections.defaultdict(list)
    for r, row in raw.items():
        if r == 0:                              # header row holds FP images
            continue
        code = str(row.get(2, "") or "").strip()
        p = parse_player(row, canonical)
        if not code or not p:
            continue
        by_session[code].append(p)

    sessions = {}
    for code, rows in by_session.items():
        day = next((d for d, pre in DAY_PREFIX.items() if code.startswith(pre)), "")
        start, end = session_times(code)
        groups = collections.Counter(p["group"] for p in rows)
        dominant, n = groups.most_common(1)[0] if groups else ("", 0)
        sessions[code] = {
            "session": code,
            "day": day,
            "start": start,
            "end": end,
            "dominantGroup": dominant,
            "keepsGuests": bool(rows) and n / len(rows) >= 0.7,
            "players": rows,
        }

    clips = clip_map()
    clip_sessions = {}
    for c in clips:
        code = pick_session(c, sessions)
        if code:
            clip_sessions[c["id"]] = code
    used = sorted(set(clip_sessions.values()))
    # Only the sessions a W15 clip actually needs. The app filters a shared
    # HB session to the clip's own group; single-group JX sessions keep guests.
    sessions = {code: sessions[code] for code in used}

    default_code = "1-MON-JX-18:35--20:10"
    default_players = sessions.get(default_code, {}).get("players", [])
    obj = {
        "week": "W15",
        "topic": "A2",
        "age": "U6",
        "phase": "ACT",
        "group": "MC",
        "session": default_code,
        "day_tag": "MON",
        "source": ("W15-2026Fall List tab (r7mbwv), pulled %s; "
                   "FP scores G/I/K/M, M = AGI" %
                   datetime.datetime.now().strftime("%Y-%m-%d %H:%M")),
        "fileId": FILE_ID,
        "listSheetId": LIST_SHEET,
        "scoreColumns": dict(zip(RATING_ORDER, SCORE_LETTERS)),
        "weeklyFocusIds": RATING_ORDER,
        "assess": ASSESS,
        "ratingOrder": RATING_ORDER,
        # Legacy single list, kept so the A2/U6 ACT context always has a fallback.
        "players": default_players,
        "sessions": sessions,
        "clipSessions": clip_sessions,
    }

    js = ("window.FCG_TEAMLIST = " +
          json.dumps(obj, ensure_ascii=False, indent=2) + ";\n").encode("utf-8")
    OUT_JS.write_bytes(js)
    OUT_JSON.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    ver = bust_cache(js)

    print("List sessions used: %d | clips mapped: %d/%d" %
          (len(sessions), len(clip_sessions), len(clips)))
    for code, s in sessions.items():
        print("  %-32s %3d rows | dominant %-4s | guests=%s" %
              (code, len(s["players"]), s["dominantGroup"], s["keepsGuests"]))
    print("MC default: %d players (guests kept=%s)" %
          (len(default_players), sessions[default_code]["keepsGuests"]))
    print("AGI source: List!M:M (col 12); cache -> %s" % ver)
    return obj


if __name__ == "__main__":
    build()
