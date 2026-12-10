#!/usr/bin/env python3
"""Full club roster for the tagging "not on the list" dropdown.

Easy, 2026-12-10: "can we have a dropdown for a player tag if that one is not
on the list? One dropdown for all the 300+ possible players. Then we dont miss
out on tags who aren't signed up."

The daily Teamlist only holds the players signed up for ONE List session. This
script reads the club-wide dropdown source instead:

  W15-2026Fall  file_id DCHuMnKdCccm
  Players       sheet_id x8mhg5
    B(1) Player Full Name = YYYY-Nickname-中文名  (the canonical roster key)
    D(3) Fall Team        E(4) Fall Group        G(6) Fall Status

Every roster key is kept verbatim (case-sensitive) — List!B and the weekfile
XLOOKUPs use exactly this spelling. Inactive kids (Pause/Quit) stay in the
list but are flagged, so nobody who turns up unannounced is missed.

Outputs:
  tagging/data/players.js        window.FCG_PLAYERS
  tools/data/players-roster.json readable audit snapshot

No writes to Tencent Docs. Safe to re-run; the index.html cache token is a
content hash, so a roster change always reaches the browser.
"""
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
PLAYERS_SHEET = "x8mhg5"
LIST_SHEET = "r7mbwv"
WEEK_TITLE = "W15-2026Fall"
CHUNK = 100
MAX_ROW = 800

OUT_JS = ROOT / "tagging" / "data" / "players.js"
OUT_JSON = ROOT / "tools" / "data" / "players-roster.json"
INDEX = ROOT / "tagging" / "index.html"


def sheet_rows():
    info = F.call("get_sheet_info", {"file_id": FILE_ID})
    for s in info.get("sheets") or []:
        if s.get("sheet_id") == PLAYERS_SHEET or s.get("sheet_name") == "Players":
            for key in ("row_count", "rowCount", "rows", "max_row"):
                if key in s:
                    return min(int(s[key]), MAX_ROW)
    return MAX_ROW


def cell_rows(r0, r1, c0, c1):
    """Exact cell alignment; numeric cells live in number_value."""
    d = F.call("get_cell_data", {"file_id": FILE_ID, "sheet_id": PLAYERS_SHEET,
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


def read_players(last_row):
    rows = {}
    r0 = 0
    while r0 <= last_row:
        r1 = min(r0 + CHUNK - 1, last_row)
        try:
            rows.update(cell_rows(r0, r1, 0, 6))
        except RuntimeError as exc:
            # The API rejects ranges past the used grid. Keep what we have.
            print("  stop at rows %d-%d: %s" % (r0, r1, exc), flush=True)
            break
        r0 = r1 + 1
    return rows


def read_list_keys():
    """Trial kids are in List!B but not in the Players dropdown. Merge them so
    the tagging dropdown really covers every player who can turn up."""
    rows = {}
    for r0 in range(0, 1000, 200):
        try:
            d = F.call("get_cell_data", {"file_id": FILE_ID, "sheet_id": LIST_SHEET,
                                         "return_csv": False, "start_row": r0,
                                         "end_row": r0 + 199, "start_col": 0,
                                         "end_col": 5})
        except RuntimeError:
            break
        for c in d.get("cells") or []:
            v = c.get("string_value", "")
            if c.get("value_type") == "NUMBER":
                v = c.get("number_value")
            rows.setdefault(c["row"], {})[c["col"]] = v
    out = {}
    for r, row in sorted(rows.items()):
        if r == 0:
            continue
        key = text(row.get(1))
        if not key or "-" not in key or not re.match(r"^\d{4}-", key):
            continue
        if key not in out:
            out[key] = {"team": text(row.get(4)), "group": text(row.get(5))}
    return out


def text(v):
    return "" if v is None else str(v).strip()


def parse(row):
    key = text(row.get(1))
    if not key or "-" not in key or not re.match(r"^\d{4}-", key):
        return None
    parts = key.split("-")
    status = text(row.get(6))
    inactive = bool(status and status not in ("0", "0.0"))
    return {
        "id": key,                       # verbatim Players!B / dropdown key
        "nickname": parts[1] if len(parts) > 1 else key,
        "cn": "-".join(parts[2:]) if len(parts) > 2 else "",
        "year": parts[0],
        "team": text(row.get(3)),
        "group": text(row.get(4)),
        "status": status,
        "inactive": inactive,
        "trial": False,
        "source": "Players",
    }


def bust_cache(js_bytes):
    ver = "players-" + hashlib.sha1(js_bytes).hexdigest()[:10]
    html = INDEX.read_text(encoding="utf-8")
    new = re.sub(r"(data/players\.js\?v=)[^\"]+",
                 lambda m: m.group(1) + ver, html)
    if new != html:
        INDEX.write_text(new, encoding="utf-8")
    return ver


def build():
    last_row = sheet_rows()
    raw = read_players(last_row)
    by_id = {}
    for r, row in sorted(raw.items()):
        if r == 0:                        # header
            continue
        p = parse(row)
        if p and p["id"] not in by_id:
            by_id[p["id"]] = p
    roster_count = len(by_id)
    # The List sheet is hand-keyed, so it contains case typos and Chinese-name
    # variants of roster kids (2018-ADAI-…, 2016-Barton-何宸昊). Those are NOT
    # extra players: the case-sensitive roster spelling is the only key the
    # weekfile XLOOKUP resolves. Only genuinely unknown keys become trials.
    by_lower = {}
    by_year_nick = {}
    for p in by_id.values():
        by_lower.setdefault(p["id"].lower(), []).append(p["id"])
        by_year_nick.setdefault((p["year"], p["nickname"].lower()), []).append(p["id"])
    trials = read_list_keys()
    for key, meta in trials.items():
        parts = key.split("-")
        nick = parts[1] if len(parts) > 1 else ""
        year = parts[0]
        if (key in by_id or
                len(by_lower.get(key.lower(), [])) == 1 or
                len(by_year_nick.get((year, nick.lower()), [])) == 1):
            continue
        by_id[key] = {
            "id": key,
            "nickname": parts[1] if len(parts) > 1 else key,
            "cn": "-".join(parts[2:]) if len(parts) > 2 else "",
            "year": parts[0],
            "team": meta["team"],
            "group": meta["group"],
            "status": "Trial",
            "inactive": False,
            "trial": True,
            "source": "List",
        }
    players = sorted(by_id.values(), key=lambda p: (
        p["nickname"].lower(), p["year"], p["cn"]))
    active = sum(1 for p in players if not p["inactive"])
    obj = {
        "week": "W15",
        "source": ("%s Players tab (x8mhg5) + List!B trial keys, pulled %s" %
                   (WEEK_TITLE, datetime.datetime.now().strftime("%Y-%m-%d %H:%M"))),
        "fileId": FILE_ID,
        "playersSheetId": PLAYERS_SHEET,
        "listSheetId": LIST_SHEET,
        "count": len(players),
        "rosterCount": roster_count,
        "trialCount": len(players) - roster_count,
        "activeCount": active,
        "players": players,
    }
    js = ("window.FCG_PLAYERS = " +
          json.dumps(obj, ensure_ascii=False, indent=2) + ";\n").encode("utf-8")
    OUT_JS.write_bytes(js)
    OUT_JSON.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    ver = bust_cache(js)
    print("Players rows read: %d (sheet rows %d) | roster keys: %d | "
          "List trial keys: %d | total: %d | active: %d" %
          (len(raw), last_row, roster_count, obj["trialCount"],
           len(players), active), flush=True)
    print("trials: %s" % ", ".join(p["id"] for p in players if p["trial"])[:400],
          flush=True)
    print("first: %s | last: %s | cache -> %s" %
          (players[0]["id"] if players else "-",
           players[-1]["id"] if players else "-", ver), flush=True)
    return obj


if __name__ == "__main__":
    build()
