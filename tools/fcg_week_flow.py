# -*- coding: utf-8 -*-
"""FCG weekly video flow - one repeatable chain for W13..W20.

The chain (process point 2: PASS -> tagging):

    status      read-only snapshot of the week
    tags        pull the week workbook Tags tab into tools/data/wNN-tags-tab.csv
                (the input for build_drillbox.py --tags: #drillbox opt-ins only)
    moments     render EVERY tagged moment + a team week overview (Track 3),
                upload the non-#drillbox ones to WEIYUN (never the website),
                then link them from the Tags tab (columns S, T, U)
    focus       extract the 4 standard focus points per age from the week
                workbook FP tab -> tools/data/wNN-focus.json
    data        refresh tagging/data/wNN-data.js from the LIVE Video board
                (only Pass clips; encode any missing 540p tagging copies)
    clean       move rejected (Redo) takes out of SesVid/CURRENT into
                SesVid/_rejected/WNN/ - reversible, hardlink-safe
    restore     undo `clean` (re-hardlink the quarantined takes)
    queue       refresh the TAG WNN tab from Video + Tags + wNN-data.js
    report      build the compact WNN report tab (live CHAR(10) formulas)
    all         data -> clean -> queue

Usage:
    python tools/fcg_week_flow.py status --week W13
    python tools/fcg_week_flow.py focus  --week W13
    python tools/fcg_week_flow.py all    --week W13
    python tools/fcg_week_flow.py all    --week W14 --topic D2 --topic-file d2-data.json --set-default

Rules encoded here (agreed with Easy, Nov 2026):
  * PASS = watched AND >= 3.0 stars. Only Pass goes into the tagging list.
  * Track 1 improves trainers; a rejected take is NOT a judgement.
  * Redo -> Pass happens in the SAME cell (no extra rows).
  * Rejected takes leave the working set before tagging and are purged at
    week end. `clean` only quarantines; it never destroys data.
  * Week workbooks that do not exist yet are discovered by title, never by
    guessed file ids.
  * Focus points come from the WEEK workbook (FP tab, current-topic column),
    never from the generic observe lines in a topic file. Every clip of a team
    gets the SAME standard four (PA / OB / TW / AE) for its board objective age.
  * Track 2 (#drillbox opt-ins) is the ONLY tagged footage on GitHub Pages.
    Track 3 player moments + the team week overview go to WEIYUN, never to the
    website repo. `moments` renders outside the repo and uploads from staging.
  * The tagging app has TWO distinct modes, both writing the same 18-column
    A-R row (S/T/U hold share links). "Player tag" needs a player, the four
    quality ratings and a comment; "Drillbox" needs ONLY a >= 20 s window and
    writes player_id=DRILLBOX, no ratings, no comment, plus the #drillbox
    mark. build_drillbox.py cuts those rows; build_tag_moments.py skips them.
    Legacy player tags that carry #drillbox keep their details and their mark.
"""
import argparse
import base64
import csv
import glob
import io
import json
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
TOOLS_DATA = REPO / "tools" / "data"
TAG_DATA = REPO / "tagging" / "data"
CONFIG = TOOLS_DATA / "weeks.json"
DRILLS = ("ACT", "D1", "D2", "D3")
PASS, REDO = "Pass", "Redo"
FOCUS = (("passing", "PA", "Actions with ball · Passing"),
         ("without-ball-out", "OB", "Actions without ball · Out of possession"),
         ("teamwork", "TW", "Mindset · Teamwork"),
         ("agility-endurance", "AE", "PD & GK · Agility & Endurance"))
# The FP tab marks the four weekly focus blocks in the current-topic column.
FP_SECTIONS = {"Passing": "passing", "Actions -": "without-ball-out",
               "Teamwork": "teamwork", "Agility / Endurance": "agility-endurance"}
# Each topic selects four blocks from the FP matrix and may rename them
# (W14/A1 uses Actions +, Technical communication, Goalkeeper). The four
# rating codes PA/OB/TW/AE stay fixed; only the header text changes.
FP_SECTION_ALIASES = dict(FP_SECTIONS, **{
    "Actions +": "without-ball-out",
    "Technical communication": "teamwork",
    "Goalkeeper": "agility-endurance",
})
FP_ROWS = 122


# --------------------------------------------------------------------------
# Tencent Docs SDK (version-independent discovery)
# --------------------------------------------------------------------------
def _sdk():
    pat = r"C:\Users\munni\.workbuddy\plugins\cache\workbuddy-builtin\tencent-docs-plugin\*\skills\tencent-docs"
    cands = [p for p in glob.glob(pat) if (Path(p) / "tencentdocs.py").exists()]
    if not cands:
        raise RuntimeError("Tencent Docs SDK not found: " + pat)
    def version(p):
        m = re.search(r"tencent-docs-plugin\\([0-9.]+)", p)
        return tuple(int(x) for x in m.group(1).split(".")) if m else (0,)
    return max(cands, key=version)


sys.path.insert(0, _sdk())
import tencentdocs as td  # noqa: E402

b64 = lambda s: base64.b64encode(str(s).encode("utf-8")).decode()


def call(tool, args, server="sheet-mcp"):
    r, e = td.call_tool(server, tool, args)
    if e:
        raise RuntimeError("%s: %s" % (tool, e))
    if "error" in r:
        raise RuntimeError("%s: %s" % (tool, json.dumps(r["error"], ensure_ascii=False)))
    return r["result"]["structuredContent"]


def grid(file_id, sheet_id, r0, r1, c0, c1, raw=False):
    d = call("get_cell_data", {"file_id": file_id, "sheet_id": sheet_id,
                               "return_csv": not raw, "start_row": r0,
                               "end_row": r1, "start_col": c0, "end_col": c1})
    if raw:
        out = {}
        for c in d.get("cells") or []:
            out.setdefault(c["row"], {})[c["col"]] = c.get("string_value") or ""
        return out
    return list(csv.reader(io.StringIO(d["csv_data"])))


def sheets(file_id):
    return call("get_sheet_info", {"file_id": file_id})["sheets"]


def sheet_by_name(file_id, name):
    for s in sheets(file_id):
        if s["sheet_name"] == name:
            return s["sheet_id"]
    return None


def ensure_sheet(file_id, name):
    found = sheet_by_name(file_id, name)
    if found:
        return found
    d = call("add_sheet", {"file_id": file_id, "name": name,
                           "append_index": True})
    sid = d.get("sheet_id") or d.get("sheetId") or d.get("id")
    if not sid:
        sid = sheet_by_name(file_id, name)
    if not sid:
        raise RuntimeError("add_sheet returned no id: %s" % json.dumps(d)[:300])
    return sid


def resolve_week(cfg, week):
    w = dict(cfg["weeks"][week])
    if not w.get("file_id"):
        d = call("manage.search_file",
                 {"search_key": w["title"], "size": 20, "file_types": ["sheet"]},
                 server="tencent-docs")
        files = d.get("files") or d.get("list") or d.get("items") or []
        hit = next((f for f in files
                    if (f.get("title") or f.get("name")) == w["title"]), None)
        if not hit:
            raise RuntimeError("Week workbook %r not found yet in Tencent Docs. "
                               "Create/copy it first, then re-run." % w["title"])
        w["file_id"] = hit.get("file_id") or hit.get("id")
    w["board"] = w.get("board") or sheet_by_name(w["file_id"], "Video")
    w["tags"] = w.get("tags") or sheet_by_name(w["file_id"], "Tags")
    rs = sheets(cfg["report_file_id"])
    if not w.get("report_detail"):
        cand = [s["sheet_name"] for s in rs
                if s["sheet_name"].endswith("-" + week) and "NEW" not in s["sheet_name"]]
        w["report_detail"] = cand[0] if cand else None
    if not w.get("report_compact"):
        w["report_compact"] = "%s-%s-NEW" % (w.get("topic") or "T", week)
    if not w.get("topic"):
        m = re.match(r"([A-Z][0-9]+)-", w.get("report_detail") or "")
        w["topic"] = m.group(1) if m else None
    if not w.get("topic_code"):
        w["topic_code"] = (w["topic"] or "T") + "F"
    if not w.get("day_tag"):
        w["day_tag"] = None
    return w


# --------------------------------------------------------------------------
# Board
# --------------------------------------------------------------------------
def read_board(cfg, w):
    """Return ordered rows: 12 teams with day/time/status + combined feedback."""
    by = grid(w["file_id"], w["board"], 0, 14, 0, 17, raw=True)
    rows = []
    for r in range(2, 14):
        row = by.get(r, {})
        team = row.get(1, "").strip()
        if not team:
            continue
        drills = []
        for k, drill in enumerate(DRILLS):
            drills.append({"drill": drill,
                           "day": row.get(3 + 3 * k, "").strip(),
                           "time": row.get(4 + 3 * k, "").strip(),
                           "status": row.get(5 + 3 * k, "").strip()})
        def split_lines(col):
            out = {}
            for line in (row.get(col, "") or "").split("\n"):
                m = re.match(r"\s*(ACT|D1|D2|D3)\s*:\s*(.*)", line)
                if m:
                    out[m.group(1)] = m.group(2).strip()
            return out
        rows.append({"team": team, "objective": row.get(0, "").strip(),
                     "group": row.get(2, "").strip(),
                     "drills": drills,
                     "remarks": split_lines(15), "ratings": split_lines(16)})
    return rows


def iter_board(rows):
    for b in rows:
        for d in b["drills"]:
            yield b, d


def rejected(rows):
    return [(b, d) for b, d in iter_board(rows) if d["status"] == REDO]


# --------------------------------------------------------------------------
# data: tagging app dataset
# --------------------------------------------------------------------------
def load_existing_data(week, path=None):
    p = Path(path) if path else TAG_DATA / ("%s-data.js" % week.lower())
    if not p.exists():
        return None, {}
    t = p.read_text(encoding="utf-8")
    m = re.match(r"window\.FCG_W\d+\s*=\s*", t)
    if not m:
        return None, {}
    start = t.find("{", m.end() - 1)
    # JS objects here are JSON except for "roster": window.PILOT.roster
    body = t[start:]
    end = body.find('\n  "roster": window.PILOT.roster')
    if end < 0:
        return None, {}
    head = body[:end].rstrip().rstrip(",") + "\n}"
    obj = json.loads(head)
    dm = re.search(r'"defaultClip"\s*:\s*"([^"]+)"', t)
    if dm:
        obj["defaultClip"] = dm.group(1)
    return obj, {c["id"]: c for c in obj.get("clips", [])}


def focus_path(week, focus_file=None):
    return TOOLS_DATA / (focus_file or ("%s-focus.json" % week.lower()))


def cmd_focus(cfg, week, args):
    """Read the four weekly focus points per age from the week workbook FP tab.

    Column F (`D1` in W13, `A1` in W14) mirrors the CURRENT topic of the FP
    matrix. Its section headers delimit the four SELECTED building blocks and
    are week-specific (W13: Passing / Actions - / Teamwork / Agility /
    Endurance; W14: Passing / Actions + / Technical communication /
    Goalkeeper). Each U5..U12 row holds that week's actual text. The displayed
    label is also week-specific (column A category + column F header), while
    the four rating codes PA/OB/TW/AE stay fixed. Single source of truth.
    """
    w = resolve_week(cfg, week)
    sid = w.get("fp_sheet") or sheet_by_name(w["file_id"], "FP")
    if not sid:
        raise RuntimeError("Week %s has no FP tab" % week)
    rows = grid(w["file_id"], sid, 0, FP_ROWS, 0, 7)
    header = rows[0][5].strip() if rows and len(rows[0]) > 5 else ""
    topic = (w.get("topic") or "").upper()
    if topic and header and header.upper().split()[0] != topic:
        raise RuntimeError(
            "FP tab header is %r but %s expects topic %s - refusing to "
            "overwrite the week's focus file. Restore the current-topic "
            "column first." % (header, week, topic))
    section, by_age, labels = None, {}, {}
    for row in rows:
        cell = lambda i: (row[i].strip() if i < len(row) else "")
        if cell(5) in FP_SECTION_ALIASES and not cell(4):
            section = FP_SECTION_ALIASES[cell(5)]
            cat = cell(0)
            labels[section] = (cat + " · " + cell(5)) if cat else cell(5)
            continue
        m = re.fullmatch(r"U(\d+)", cell(4))
        if section and m and cell(5):
            by_age.setdefault(int(m.group(1)), {})[section] = cell(5)
    ages = {a: v for a, v in by_age.items() if len(v) == len(FOCUS)}
    missing = sorted(set(range(5, 13)) - set(ages))
    if missing:
        raise RuntimeError("FP tab: no complete 4-focus set for U%s" %
                           ", U".join(map(str, missing)))
    payload = {
        "week": week,
        "topic": w.get("topic"),
        "source": "%s · FP tab (%s) · current-topic column" % (w["title"], sid),
        "file_id": w["file_id"],
        "sheet_id": sid,
        "sections": FP_SECTIONS,
        "labels": labels,
        "focus": {str(a): ages[a] for a in sorted(ages)},
    }
    p = focus_path(week, w.get("focus_file"))
    p.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("FOCUS %s | %d ages x %d = %d focus points -> %s" %
          (week, len(ages), len(FOCUS), len(ages) * len(FOCUS), p.name))
    for fid, _, generic in FOCUS:
        print("  %-3s %s" % (fid, labels.get(fid, generic)))
    for a in sorted(ages):
        print("  U%-2d %s" % (a, " | ".join(ages[a][f] for f, _, _ in FOCUS)))


def focus_library(topic, topic_file, week, focus_file=None):
    """Four standard focus points per age, from the WEEK workbook FP tab.

    Fallback (only when `focus` has not been run for that week): the topic
    file's gameAssessment - that is the same FP column. The generic
    `path.observe` lines are deliberately NOT used as primary text.
    """
    out = []
    fp = focus_path(week, focus_file)
    if fp.exists():
        src = json.loads(fp.read_text(encoding="utf-8"))
        week_labels = src.get("labels") or {}
        for age, texts in sorted(((int(a), t) for a, t in src["focus"].items())):
            for fid, suffix, label in FOCUS:
                out.append({"code": "%sU%d%s" % (topic, age, suffix),
                            "label": week_labels.get(fid, label),
                            "topic": "%s · %s · U%d" % (topic, week, age),
                            "desc": texts.get(fid, "")})
        return out
    p = TOOLS_DATA / (topic_file or ("%s-data.json" % (topic or "").lower()))
    if not p.exists():
        raise RuntimeError("Focus source missing: run `focus --week %s` "
                           "or provide %s" % (week, p.name))
    d = json.loads(p.read_text(encoding="utf-8"))
    for entry in d["ages"]:
        age = entry["age"]
        observes = [x.strip() for x in
                    entry["path"].get("observe", "").splitlines() if x.strip()]
        assess = {g.get("focusId"): g.get("text", "")
                  for g in entry.get("gameAssessment", [])}
        for i, (fid, suffix, label) in enumerate(FOCUS):
            desc = (assess.get(fid) or
                    (observes[i] if i < len(observes) else label))
            out.append({"code": "%sU%d%s" % (topic, age, suffix),
                        "label": label,
                        "topic": "%s · %s · U%d" % (topic, week, age),
                        "desc": desc})
    return out


def ffmpeg_exe():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def probe_duration(ff, path):
    p = subprocess.run([ff, "-hide_banner", "-i", str(path)],
                       capture_output=True, text=True)
    for line in p.stderr.splitlines():
        if "Duration:" in line:
            h, m, s = line.split("Duration:")[1].split(",")[0].strip().split(":")
            return round(int(h) * 3600 + int(m) * 60 + float(s), 3)
    return 0.0


def encode(ff, src, dst, height, crf):
    cmd = [ff, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src),
           "-map", "0:v:0", "-map", "0:a:0?", "-vf", "scale=-2:%d" % height,
           "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
           "-pix_fmt", "yuv420p", "-threads", "4", "-c:a", "aac",
           "-b:a", "64k", "-ac", "2", "-movflags", "+faststart", str(dst)]
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg: " + (p.stderr or "")[-400:])


def load_pilot():
    t = (TAG_DATA / "pilot-data.js").read_text(encoding="utf-8").strip()
    return json.loads(t[len("window.PILOT = "):].rstrip().rstrip(";"))


def clip_id(w, b, d, tm):
    age = int(tm["age"][1:])
    day = w.get("day_tag") or d["day"] or "MON"
    return "VID-FCG-%s-%s-U%02d%s-%s-01" % (w["topic_code"], d["drill"],
                                            age, tm["variant"], day)


def resolve_clip_id(prev, w, b, d, tm):
    """Clip identity is (team, drill) - a reshoot on another day never changes it.

    Without this, W14-W20 (which have no pinned day_tag) would generate a new
    video_id after a reshoot and every tag saved on a coach's device would be
    orphaned. The day in the ID is only a pinned filename slug.
    """
    return prev["id"] if prev else clip_id(w, b, d, tm)


def find_source(cfg, w, stem, drill, day):
    root = Path(cfg["source_root"])
    cands = [root / "CURRENT" / ("%s-%s.mp4" % (stem, drill))]
    if w.get("week_folder"):
        wf = root / w["week_folder"]
        cands += [wf / day.upper() / ("%s-%s.mp4" % (stem, drill)),
                  wf / "MON" / ("%s-%s.mp4" % (stem, drill)),
                  wf / ("%s-%s.mp4" % (stem, drill))]
    for p in cands:
        if p.exists():
            return p
    return None


"""W15 footage + live-review gate (Easy, 2026-12-11).

A REDO erases the four WATCH & RATE scores, so the live average is the single
source of truth for "may coaches tag this take?". Every take present in the
footage grid enters the tagging dataset; the clip is LOCKED until the average
of the four scores reaches GATE_THRESHOLD. Board status is informational only
(a retake can be `Shot` on the board yet already rated above the threshold).
Clip identity stays pinned to (team, drill) - rule 8 - so a retake never
orphans tags already saved on a coach's device.
"""
GATE_THRESHOLD = 3.0
GATE_RATINGS_URL = "https://fcg-w15-ratings.app.workbuddy.host/?sharecode=XL2NZY7V2G"
GATE_PART = {"ACT": "activation", "D1": "drill1", "D2": "drill2", "D3": "drill3"}


def load_review(week, override=""):
    p = Path(override) if override else TOOLS_DATA / ("%s-review-db.json" % week.lower())
    if not p.exists():
        raise RuntimeError("Live ratings snapshot missing: %s" % p)
    obj = json.loads(p.read_text(encoding="utf-8"))
    rows = obj["rows"] if isinstance(obj, dict) else obj
    return ({r["k"]: r for r in rows},
            obj.get("updated_at", "") if isinstance(obj, dict) else "")


def load_footage(week):
    """(stem, drill) -> grid team, from the published WATCH & RATE footage grid."""
    p = REPO / "track1" / ("%s-grid.js" % week.lower())
    if not p.exists():
        raise RuntimeError("Footage grid missing: %s" % p)
    t = p.read_text(encoding="utf-8")
    obj, _ = json.JSONDecoder().raw_decode(t[t.index("=") + 1:].lstrip())
    out = {}
    for ph, part in obj.get("parts", {}).items():
        for c in part.get("teams", []):
            out[(c.get("stem") or c["key"], ph)] = c
    return out, obj.get("footageEpoch", "")


def cmd_data(cfg, week, args):
    w = resolve_week(cfg, week)
    if not w.get("topic"):
        raise RuntimeError("No topic for %s - pass --topic D2" % week)
    rows = read_board(cfg, w)
    pilot = load_pilot()
    roster = pilot["roster"]
    # GROUP is leading, not TEAM+GROUP. One training group can serve two
    # registered teams (CEL = U06-G + U07-W, MC = U07-G + U08-B, MA =
    # U09-W + U09-B). Every player of the group must be taggable on every clip
    # of that group, no matter which of those teams he is registered under.
    # The old team+group filter silently dropped kids registered on the
    # "other" team of the same group (Henry 包, Lewis, Henrik, Jacky, Steven).
    group_roster, group_teams = {}, {}
    for p in roster:
        g = str(p.get("group", "")).strip().upper()
        group_roster.setdefault(g, []).append(p["id"])
        group_teams.setdefault(g, set()).add(p["team"])
    # Optional escape hatch: a kid who trained with a DIFFERENT group that day
    # (source: week workbook List tab attendance) can still be added per group.
    additions = {str(k).strip().upper(): v
                 for k, v in (w.get("roster_additions") or {}).items()}
    known_ids = {p["id"] for p in roster}
    for grp, ids in additions.items():
        unknown = [x for x in ids if x not in known_ids]
        if unknown:
            raise RuntimeError("roster_additions for %s/%s contain IDs missing "
                               "from pilot-data.js roster: %s" %
                               (week, grp, ", ".join(unknown)))
    lib = focus_library(w["topic"], args.topic_file or w.get("topic_file"),
                        week, w.get("focus_file"))
    codes = {f["code"] for f in lib}
    old, templates = load_existing_data(week)
    # A clip's identity is (team, drill) - NEVER the day it was shot. When a
    # take is re-recorded on another day, keep the existing id/prefix/filename
    # so tags already saved on coaches' devices stay attached. W13 pins the
    # day to MON; W14-W20 have no day_tag, so this matters even more there.
    prev_by_key = {(c.get("team"), c.get("drill")): c
                   for c in templates.values()}
    out_dir = REPO / "tagging" / "media" / w["media_dir"]
    out_dir.mkdir(parents=True, exist_ok=True)
    dur_path = TOOLS_DATA / ("%s-durations.json" % week.lower())
    durations = json.loads(dur_path.read_text(encoding="utf-8")) if dur_path.exists() else {}
    # Which raw take each 540p copy was encoded from. A re-recording replaces
    # the CURRENT hardlink; without this, a stale Monday copy survives forever
    # because the -MON filename already exists.
    manifest_path = TOOLS_DATA / ("%s-media.json" % week.lower())
    manifest = (json.loads(manifest_path.read_text(encoding="utf-8"))
                if manifest_path.exists() else {})
    ff = ffmpeg_exe()

    teams = cfg["teams"]
    gate_mode = bool(getattr(args, "gate", False))
    review, review_updated, footage, footage_epoch = {}, "", {}, ""
    if gate_mode:
        review, review_updated = load_review(week, getattr(args, "review", ""))
        footage, footage_epoch = load_footage(week)
        # A plain `data` refresh drops clips whose board row is no longer
        # Pass. Their pinned (team, drill) identity lives in the .bak, so a
        # later retake can reappear without orphaning tags on coaches' devices.
        _, bak = load_existing_data(week, TAG_DATA / ("%s-data.js.bak" % week.lower()))
        for c in bak.values():
            prev_by_key.setdefault((c.get("team"), c.get("drill")), c)
            templates.setdefault(c["id"], c)
    clips, skipped, encoded = [], [], []
    for b, d in iter_board(rows):
        if not gate_mode and d["status"] != PASS:
            continue
        tm = teams.get(b["team"])
        if not tm:
            skipped.append((b["team"], d["drill"], "no team mapping"))
            continue
        gate_info, rk, rv = None, "", {}
        if gate_mode:
            if d["status"] == REDO:
                continue
            gate_info = footage.get((tm["stem"], d["drill"]))
            if not gate_info or not gate_info.get("hasVideo"):
                skipped.append((b["team"], d["drill"], "no footage"))
                continue
            rk = gate_info["key"] + "|" + GATE_PART[d["drill"]]
            rv = review.get(rk, {})
        src = find_source(cfg, w, tm["stem"], d["drill"], d["day"])
        if not src:
            skipped.append((b["team"], d["drill"], "no raw take"))
            continue
        prev = prev_by_key.get((b["team"], d["drill"]))
        name_tpl = w.get("clip_name") or ("%s-%s-{drill}-{stem}-{day}.mp4" % (week, w["topic"]))
        out_name = name_tpl.format(topic=w["topic"], drill=d["drill"],
                                   stem=tm["stem"], day=w.get("day_tag") or d["day"] or "MON")
        # A reshoot must overwrite the published file, not create a second one
        # with a new day in its name.
        if prev and prev.get("file"):
            out_name = Path(prev["file"]).name
        out = out_dir / out_name
        real_day = (d["day"] or w.get("day_tag") or "MON").upper()
        real_time = d["time"] or ""
        src_st = src.stat()
        fp = {"ino": getattr(src_st, "st_ino", 0), "size": src_st.st_size,
              "mtime_ns": getattr(src_st, "st_mtime_ns", 0)}
        src_dur = probe_duration(ff, src)
        out_st = out.stat() if out.exists() else None
        out_dur = probe_duration(ff, out) if out_st else None
        entry = manifest.get(out_name)
        # Re-recorded take? Catch it even when the duration happens to match
        # the old take (U9W-D1: MON and TUE are both 172.27 s).
        stale = (out_st is None
                 or src_st.st_mtime > out_st.st_mtime + 1
                 or (entry is not None and entry.get("fp") != fp)
                 or out_dur is None or abs(out_dur - src_dur) > 0.05)
        if stale:
            if args.dry_run:
                encoded.append(out_name)
            else:
                print("  encoding %s -> %s (%s take)" %
                      (src.name, out_name, real_day), flush=True)
                encode(ff, src, out, cfg["video_height"], cfg["video_crf"])
                encoded.append(out_name)
                out_dur = probe_duration(ff, out)
        dur = out_dur or src_dur
        durations[src.name] = round(src_dur, 3)
        durations["%s/%s" % (real_day, src.name)] = round(src_dur, 3)
        manifest[out_name] = {"fp": fp, "duration": round(dur, 3),
                              "day": real_day, "time": real_time}
        cid = resolve_clip_id(prev, w, b, d, tm)
        rating = b["ratings"].get(d["drill"], "").replace("—", "").strip()
        remark = b["remarks"].get(d["drill"], "").replace("—", "").strip()
        day = w.get("day_tag") or d["day"] or "MON"
        # The day inside the ID is a PINNED slug (legacy filename), not the
        # shoot day. Keep it as idDay so display/analytics never parse the ID.
        m_day = re.search(r"-(MON|TUE|WED|THU|FRI|SAT|SUN)-01$", cid)
        id_day = m_day.group(1) if m_day else day
        grp = (b["group"] or tm["group"] or "").strip().upper()
        age = int(tm["age"][1:])
        focus_age = (b["objective"] if re.fullmatch(r"U\d+", b["objective"] or "")
                     else tm["age"])
        is_new = prev is None
        if is_new:
            c = {"id": cid, "drill": d["drill"], "team": b["team"],
                 "group": grp,
                 "squad": {"label": "%s / %s" % (b["team"], grp),
                           "teams": [b["team"]]},
                 "session": "%s %s · %s take" % (week, w["topic"], day),
                 "window": "", "file": "media/%s/%s" % (w["media_dir"], out_name),
                 "topic": "%s — %s" % (w["topic"], week),
                 "prefix": "%sU%02d%s%s%s" % (w["topic_code"], age,
                                              tm["variant"], d["drill"], day),
                 "basis": "Clip position", "combined": False, "hash": "",
                 "file_id": "", "file_remote": "",
                 "segments": [{"index": 1, "file_start": 0, "file_end": dur,
                               "source_start": None, "clock": "",
                               "note": "Full recording; camera-clock mapping not verified"}],
                 "rosterIds": list(group_roster.get(grp, []))}
        else:
            c = json.loads(json.dumps(templates[cid]))   # deep copy
        # GROUP is leading: rebuild on EVERY refresh, also for existing clips
        # (templates would otherwise carry the old team-filtered list forward).
        if not group_roster.get(grp):
            raise RuntimeError("No players for group %s (%s/%s) - check the "
                               "Video board group against pilot-data.js" %
                               (grp, b["team"], d["drill"]))
        c["group"] = grp
        sq = c.get("squad") or {}
        sq["label"] = "%s / %s" % (b["team"], grp)
        # The player picker shows the team instead of the long ID when a
        # group spans two teams - that is what tells two "Leo" kids apart.
        sq["teams"] = sorted(group_teams.get(grp) or {b["team"]})
        c["squad"] = sq
        c["rosterIds"] = list(group_roster[grp])
        # Guests from another group (List tab attendance) are appended.
        for pid in additions.get(grp, []):
            if pid not in c["rosterIds"]:
                c["rosterIds"].append(pid)
        # Standard rule: every clip of a team shows the SAME four weekly
        # focus points, taken from the FP tab for the board objective age.
        fl = ["%s%s%s" % (w["topic"], focus_age, s) for _, s, _ in FOCUS]
        missing = [x for x in fl if x not in codes]
        if missing:
            raise RuntimeError("Focus library is missing %s" % ", ".join(missing))
        c.update({
            "title": "%s / %s · %s · PASS · %s" % (b["team"], c["group"],
                                                   d["drill"], rating or "—"),
            "status": "Pass 通过",
            "rating": rating,
            "remark": remark,
            "file": c.get("file") or "media/%s/%s" % (w["media_dir"], out_name),
            "source_name": src.name,
            "duration": dur,
            "size": out.stat().st_size if out.exists() else c.get("size", 0),
            "origin": "%s %s · %s %s take · Pass · %s" % (
                week, w["topic"], real_day, real_time, rating or "—"),
            "focus": fl,
            # Objective age of this team on the Video board (U11-W -> U10).
            # The tagging app uses it to pick the per-age/per-drill FP options
            # from drill-text.js instead of one fixed teamlist cell.
            "focusAge": focus_age,
            # id / prefix / file stay on the pinned day so existing tags and
            # links survive. shotDay/shotTime are the real shoot moment; never
            # parse the ID to learn the day.
            "shotDay": real_day,
            "shotTime": real_time,
            "idDay": id_day,
            "window": ("%s %s" % (real_day, real_time)).strip(),
            # Keep the richer scheduled-session string for clips still on their
            # pinned ID day; a re-recorded clip gets an honest plain label.
            "session": (c.get("session") if real_day == id_day
                        else "%s %s · %s take" % (week, w["topic"], real_day)),
            "phaseLabel": "%s · PASS · %s" % (d["drill"], real_day),
        })
        if gate_mode:
            avg = rv.get("a")
            is_open = avg is not None and float(avg) >= GATE_THRESHOLD
            # The live WATCH & RATE remark wins. Board feedback is only shown
            # for a rated, passed take - a retake's old remark belongs to the
            # erased take and must never be presented as current feedback.
            live_remark = str(rv.get("r") or "").strip()
            board_remark = (b["remarks"].get(d["drill"], "") if
                            (d["status"] == PASS and is_open) else "")
            remark = live_remark or board_remark.replace("—", "").strip()
            label = ("AVG %.2f" % float(avg)) if avg is not None else "TO RATE"
            status = {"Pass": "Pass 通过", "Shot": "Shot 待评分"}.get(
                d["status"], "Footage 有片段")
            c.update({
                "boardStatus": d["status"] or "—",
                "reviewKey": rk,
                "reviewAvg": avg,
                "reviewScores": rv.get("s") or [0, 0, 0, 0],
                "reviewRemark": remark,
                "reviewTake": gate_info.get("take") or "",
                "gate": "open" if is_open else "locked",
                "rating": str(round(float(avg), 2)) if avg is not None else "",
                "remark": remark,
                "status": status,
                "title": "%s / %s · %s · %s" % (b["team"], c["group"], d["drill"], label),
                "phaseLabel": "%s · %s" % (d["drill"], label),
                "origin": "%s %s · %s %s take · %s · %s" % (
                    week, w["topic"], real_day, real_time, status, label),
            })
        if c.get("segments"):
            c["segments"][0]["file_end"] = dur
        clips.append(c)

    print("PASS rows: %d | clips: %d | encoded: %d | skipped: %s" %
          (sum(1 for _, d in iter_board(rows) if d["status"] == PASS),
           len(clips), len(encoded), skipped))
    if gate_mode:
        print("GATE: %d open / %d locked (avg >= %.1f) | review %s" %
              (sum(1 for c in clips if c["gate"] == "open"),
               sum(1 for c in clips if c["gate"] == "locked"),
               GATE_THRESHOLD, review_updated or "unknown"))
        for c in clips:
            if c["gate"] == "locked":
                print("  locked %-6s %-3s %s | %s" %
                      (c["team"], c["drill"], c["reviewKey"],
                       c["reviewRemark"] or "TO RATE"))
    if args.dry_run:
        for n in encoded:
            print("  re-encode", n)
        return

    payload = {
        "week": week,
        "topic": w["topic"],
        "weekLabel": "%s - %s" % (week, w["topic"]),
        "clips": clips,
        "roster": "@@ROSTER@@",
        "focusLibrary": lib,
        "coachCode": "%s%s" % (week, w["topic"]),
        "source": "%s %s takes - 540p H.264/AAC tagging copies" % (week, w["topic"]),
        "defaultClip": (old or {}).get("defaultClip") or (clips[0]["id"] if clips else ""),
    }
    if gate_mode:
        payload.update({
            "gateThreshold": GATE_THRESHOLD,
            "ratingsUrl": GATE_RATINGS_URL,
            "reviewUpdatedAt": review_updated,
            "footageEpoch": footage_epoch,
        })
        # Do not strand a coach on a locked default clip after a refresh.
        if any(c["gate"] == "open" for c in clips):
            cur = payload["defaultClip"]
            hit = [c for c in clips if c["id"] == cur]
            if not hit or hit[0]["gate"] == "locked":
                payload["defaultClip"] = [c for c in clips if c["gate"] == "open"][0]["id"]
    body = json.dumps(payload, ensure_ascii=False, indent=2)
    body = body.replace('"@@ROSTER@@"', "window.PILOT.roster")
    loader = ("(function () {\n"
              "  var week = \"\";\n"
              "  try { week = new URLSearchParams(location.search).get(\"week\") || \"\"; } catch (err) {}\n"
              "  week = (week || (window.FCG_WEEKS && window.FCG_WEEKS.defaultWeek) || \"W11\").toUpperCase();\n"
              "  if (week === \"%s\" && window.FCG_%s) window.PILOT = window.FCG_%s;\n"
              "})();\n" % (week, week, week))
    out = TAG_DATA / ("%s-data.js" % week.lower())
    if out.exists():
        shutil.copy2(out, TAG_DATA / ("%s-data.js.bak" % week.lower()))
    out.write_text("window.FCG_%s = " % week + body + ";\n" + loader,
                   encoding="utf-8")
    dur_path.write_text(json.dumps(durations, ensure_ascii=False, indent=2), encoding="utf-8")
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    # weeks.js: add the week once, keep the current default unless asked
    wp = TAG_DATA / "weeks.js"
    wt = wp.read_text(encoding="utf-8")
    weeks_obj = json.loads(wt[wt.find("=") + 1:].strip().rstrip(";"))
    if not any(x["id"] == week for x in weeks_obj["weeks"]):
        weeks_obj["weeks"].insert(0, {
            "id": week, "short": "%s - %s" % (week, w["topic"]),
            "label": "%s - %s (current)" % (week, w["topic"]),
            "topic": w["topic"], "file": "%s-data.js" % week.lower()})
    if args.set_default:
        weeks_obj["defaultWeek"] = week
    wp.write_text("window.FCG_WEEKS = " + json.dumps(weeks_obj, ensure_ascii=False, indent=2) + ";\n",
                  encoding="utf-8")

    # index.html: load the week data file once
    ip = REPO / "tagging" / "index.html"
    it = ip.read_text(encoding="utf-8")
    tag = "data/%s-data.js" % week.lower()
    if tag not in it:
        m = re.search(r'(<script src="data/[^"]+")', it)
        ver = re.search(r"\?v=([^\"]+)", m.group(1)) if m else None
        q = "?v=" + (ver.group(1) if ver else "20261126-flow")
        # The core.js tag carries a ?v= cache buster, so match the whole src
        # attribute instead of a literal that ends right after "core.js".
        anchor = re.search(r'<script src="assets/core\.js[^"]*"', it)
        if not anchor:
            raise RuntimeError("assets/core.js script tag not found in tagging/index.html")
        it = (it[:anchor.start()] + '<script src="%s%s"></script>\n' % (tag, q)
              + it[anchor.start():])
        ip.write_text(it, encoding="utf-8")
    print("wrote tagging/data/%s-data.js (%d clips)" % (week.lower(), len(clips)))


# --------------------------------------------------------------------------
# clean / restore: rejected takes out of CURRENT (reversible)
# --------------------------------------------------------------------------
def cmd_clean(cfg, week, args, restore=False):
    w = resolve_week(cfg, week)
    rows = read_board(cfg, w)
    root = Path(cfg["source_root"])
    qdir = root / "_rejected" / week
    cur = root / "CURRENT"
    teams = cfg["teams"]
    todo = []
    for b, d in rejected(rows):
        tm = teams.get(b["team"])
        if not tm:
            continue
        name = "%s-%s.mp4" % (tm["stem"], d["drill"])
        todo.append((name, b["team"], d["drill"], cur / name, qdir / name))
    if not todo:
        print("no Redo takes - nothing to do")
        return
    qdir.mkdir(parents=True, exist_ok=True)
    log = qdir / "restore-log.txt"
    print("QUARANTINE %s -> %s" % (cur, qdir))
    for name, team, drill, src, dst in todo:
        if restore:
            if not dst.exists():
                print("  SKIP (quarantine missing) %s" % name); continue
            if src.exists():
                print("  SKIP (already in CURRENT) %s" % name); continue
            os.link(str(dst), str(src))
            print("  RESTORED %s" % name)
            continue
        if not src.exists():
            print("  SKIP (not in CURRENT) %s" % name); continue
        # Back up first: an extra hardlink keeps the bytes safe at zero copy cost.
        if not dst.exists():
            os.link(str(src), str(dst))
        if dst.stat().st_ino != src.stat().st_ino or dst.stat().st_size != src.stat().st_size:
            raise RuntimeError("backup verification failed for %s" % name)
        os.remove(str(src))          # removes only the CURRENT directory entry
        print("  MOVED %-16s %s / %s (backup verified, inode preserved)" %
              (name, team, drill))
    with log.open("a", encoding="utf-8") as f:
        for name, team, drill, src, dst in todo:
            f.write("%s\t%s\t%s\t%s\t%s\n" % (name, team, drill, src, dst))
    print("restore log: %s" % log)
    print("CURRENT now: %d files" % len(list(cur.glob("*.mp4"))))


# --------------------------------------------------------------------------
# queue: TAG Wnn snapshot
# --------------------------------------------------------------------------
def cmd_queue(cfg, week, args):
    w = resolve_week(cfg, week)
    fid = w["file_id"]
    sid = ensure_sheet(fid, w["queue"])
    rows = read_board(cfg, w)
    tagcells = grid(fid, w["tags"], 1, 185, 1, 1, raw=True) if w.get("tags") else {}
    tag_counts = Counter(v.strip() for r in tagcells.values()
                         for v in r.values() if v.strip())
    _, templates = load_existing_data(week)
    id_by_key = {(c.get("team"), c.get("drill")): c["id"] for c in templates.values()}
    teams = cfg["teams"]

    call("clear_range_all", {"file_id": fid, "sheet_id": sid,
                             "start_row": 0, "end_row": 85, "start_col": 0, "end_col": 9})
    call("remove_conditional_format", {"file_id": fid, "sheet_id": sid,
                                       "is_remove_all": True})
    vals = []
    def put(r, c, v, kind="STRING"):
        item = {"row": r, "col": c, "value_type": kind}
        if kind == "NUMBER":
            item["number_value"] = v
        else:
            item["value_base64"] = b64(v)
        vals.append(item)

    statuses, table = [], []
    pass_count = 0
    for i, b in enumerate(rows):
        for k, d in enumerate(b["drills"]):
            r = 2 + i * 4 + k
            stem = teams.get(b["team"], {}).get("stem", b["team"])
            tid = id_by_key.get((b["team"], d["drill"]), "-")
            n = tag_counts.get(tid, 0) if tid != "-" else 0
            if d["status"] == PASS:
                pass_count += 1
            if d["status"] != PASS:
                st = "NVT" if d["status"] == "--" else "WACHT"
            elif tid == "-":
                st = "GEEN CLIP"
            elif n > 0:
                st = "GETAGD"
            else:
                st = "TE TAGGEN"
            statuses.append(st)
            table.append((r, "%s-%s.mp4" % (stem, d["drill"]), b["team"], d["drill"],
                          d["day"], d["time"], d["status"], tid, n, st))

    for c, txt in enumerate(["FCG", "%s - TAG WACHTRIJ" % week, "BRON: VIDEO + TAGS",
                             "PASS", "", "/ 36", "TAGS", "", "regels"]):
        put(0, c, txt)
    put(0, 4, pass_count, "NUMBER")
    put(0, 7, sum(tag_counts.values()), "NUMBER")
    for c, txt in enumerate(["Clip", "Team", "Onderdeel", "Dag", "Tijd",
                             "Bord", "Tag-ID", "Tag-regels", "Status"]):
        put(1, c, txt)
    for r, clip, team, drill, day, tim, bord, tid, n, st in table:
        put(r, 0, clip); put(r, 1, team); put(r, 2, drill)
        put(r, 3, day); put(r, 4, tim); put(r, 5, bord)
        put(r, 6, tid); put(r, 7, n, "NUMBER"); put(r, 8, st)
    cnt = Counter(statuses)
    for c, txt in enumerate(["TE TAGGEN", "", "GETAGD", "", "WACHT", "", "NVT", "", ""]):
        put(50, c, txt)
    for c, v in [(1, cnt["TE TAGGEN"]), (3, cnt["GETAGD"]),
                 (5, cnt["WACHT"]), (7, cnt["NVT"])]:
        put(50, c, v, "NUMBER")
    put(50, 8, "GEEN CLIP %d" % cnt["GEEN CLIP"])
    for c, txt in enumerate(["BRON", "Video (momentopname)", "Tags (geteld)",
                             "%s-data.js" % week.lower(), "vandaag",
                             "NOG TE FILMEN", "zie Video", "Redo = geen tag",
                             "D3 = -- (nvt)"]):
        put(51, c, txt)
    for i in range(0, len(vals), 80):
        call("set_range_value", {"file_id": fid, "sheet_id": sid,
                                 "values": vals[i:i + 80]})

    def sty(r0, r1, c0, c1, **kw):
        a = {"file_id": fid, "sheet_id": sid, "start_row": r0, "end_row": r1,
             "start_col": c0, "end_col": c1}
        a.update(kw)
        return call("set_cell_style", a)
    sty(0, 0, 0, 8, bg_color="FF1B3556", font_color="FFFFFFFF", bold=True,
        font_size=12, vertical_align="center")
    sty(1, 1, 0, 8, bg_color="FF2C4C76", font_color="FFFFFFFF", bold=True,
        font_size=10, vertical_align="center", wrap_text=True, horizontal_align="center")
    for r in range(2, 50):
        sty(r, r, 0, 8, bg_color="FFFFFFFF" if r % 2 == 0 else "FFF6F9FC",
            font_color="FF22354A", font_size=10, vertical_align="center")
        sty(r, r, 2, 5, horizontal_align="center")
        sty(r, r, 7, 8, horizontal_align="center", bold=True)
    sty(2, 49, 3, 4, number_format_pattern="@")
    sty(50, 51, 0, 8, bg_color="FFE7EDF3", font_color="FF5B6B7F",
        font_size=9, vertical_align="center")
    sty(50, 50, 0, 8, bold=True)
    call("set_border", {"file_id": fid, "sheet_id": sid, "start_row": 1,
                        "end_row": 50, "start_col": 0, "end_col": 8,
                        "border_positions": ["BORDER_POS_INNER_VERTICAL",
                                             "BORDER_POS_INNER_HORIZONTAL"],
                        "border_style": "BORDER_STYLE_THIN",
                        "border_color": "D8E0EA"})
    call("set_dimension_size", {"file_id": fid, "sheet_id": sid, "dimensions": [
        {"dimension_type": "col", "index": 0, "size": 145},
        {"dimension_type": "col", "index": 1, "size": 85},
        {"dimension_type": "col", "index": 2, "size": 85},
        {"dimension_type": "col", "index": 3, "size": 62},
        {"dimension_type": "col", "index": 4, "size": 72},
        {"dimension_type": "col", "index": 5, "size": 85},
        {"dimension_type": "col", "index": 6, "size": 250},
        {"dimension_type": "col", "index": 7, "size": 100},
        {"dimension_type": "col", "index": 8, "size": 130},
        {"dimension_type": "row", "index": 0, "size": 34},
        {"dimension_type": "row", "index": 1, "size": 30},
        {"dimension_type": "row", "start_index": 2, "end_index": 49, "size": 25},
        {"dimension_type": "row", "start_index": 50, "end_index": 51, "size": 27},
    ]})
    call("set_freeze", {"file_id": fid, "sheet_id": sid,
                        "row_count": 2, "col_count": 2})

    def cf(rng, pairs):
        for val, color in pairs:
            call("add_conditional_format", {
                "file_id": fid, "sheet_id": sid, "ranges": [rng],
                "rule": {"type": "CF_CELL_IS",
                         "cell_is": {"operator": "EQ", "formulas": ['"%s"' % val]},
                         "style": {"bg_color": color}}})
    cf("F3:F50", [("Pass", "#D8F0DC"), ("Redo", "#FBD9D5"),
                  ("Pending", "#FFF0C2"), ("--", "#F1F4F8")])
    cf("I3:I50", [("TE TAGGEN", "#FFF0C2"), ("GETAGD", "#D8F0DC"),
                  ("WACHT", "#FBD9D5"), ("NVT", "#F1F4F8"),
                  ("GEEN CLIP", "#FCE4D6")])
    print("QUEUE %s | %s | PASS %d/36 | %s" %
          (sid, w["queue"], pass_count, dict(cnt)))


# --------------------------------------------------------------------------
# report: compact week tab with live CHAR(10) formulas
# --------------------------------------------------------------------------
def cmd_report(cfg, week, args):
    w = resolve_week(cfg, week)
    rid = cfg["report_file_id"]
    detail = w.get("report_detail")
    if not detail:
        raise RuntimeError("No detail tab for %s in the report workbook" % week)
    name = args.compact_name or w.get("report_compact") or "%s-%s-NEW" % (w["topic"], week)
    sid = ensure_sheet(rid, name)
    detail_sid = sheet_by_name(rid, detail)
    if not detail_sid:
        raise RuntimeError("Detail tab %r not found in report workbook" % detail)
    src = grid(rid, detail_sid, 0, 90, 0, 9, raw=True)
    # first 4-row block per team: activation row (col C) is the anchor
    starts, seen = [], set()
    for r in sorted(src):
        val = src[r].get(2, "").strip().lower()
        team = src[r].get(0, "").strip()
        if val.startswith("activation") and team and team not in seen:
            seen.add(team)
            starts.append((team, r + 1))     # UI row number of ACT row
    if not starts:
        raise RuntimeError("No 4-row blocks found in %s" % detail)
    ref = "'%s'" % detail
    def crit(letter, s):
        return "=" + "&CHAR(10)&".join(
            '"%s: "&%s!$%s$%d' % (lab, ref, letter, s + k)
            for k, lab in enumerate(DRILLS))
    def avg(s):
        parts = []
        for k, lab in enumerate(DRILLS):
            a = "AVERAGE(%s!$D$%d:$G$%d)" % (ref, s + k, s + k)
            parts.append('"%s: "&IF(%s=0,"-",TEXT(%s,"0.0"))' % (lab, a, a))
        return "=" + "&CHAR(10)&".join(parts)
    def remark(s):
        parts = []
        for k, lab in enumerate(DRILLS):
            c = "%s!$H$%d" % (ref, s + k)
            parts.append('"%s: "&IF(%s="","-",%s)' % (lab, c, c))
        return "=" + "&CHAR(10)&".join(parts)

    vals = []
    def put(r, c, v, formula=False, number=False):
        it = {"row": r, "col": c}
        if number:
            it.update(value_type="NUMBER", number_value=v)
        elif formula:
            it.update(value_type="FORMULA", value_base64=b64(v))
        else:
            it.update(value_type="STRING", value_base64=b64(v))
        vals.append(it)
    put(0, 0, "FCG"); put(0, 1, "%s %s - WEEK REPORT" % (week, w["topic"]))
    for c, h in enumerate(["Team", "Coach", "Objective", "Group", "Organization",
                           "Active Learning Time", "Weekly Focus Points",
                           "Inspiration", "Remark", "Rating (avg)"]):
        put(1, c, h)
    board_rows = read_board(cfg, w)
    for i, (team, s) in enumerate(starts):
        r = 2 + i
        b = board_rows[i] if i < len(board_rows) else {"team": team,
                                                       "objective": "", "group": ""}
        put(r, 0, b["team"])
        put(r, 1, src.get(s - 1, {}).get(1, ""))   # coach from detail tab
        put(r, 2, b["objective"])
        put(r, 3, b["group"])
        for j, letter in enumerate("DEFG"):
            put(r, 4 + j, crit(letter, s), formula=True)
        put(r, 8, remark(s), formula=True)
        put(r, 9, avg(s), formula=True)
    put(len(starts) + 2, 8, "I = berekend: CHAR(10) + Remarks (H)")
    put(len(starts) + 2, 9, "J = berekend: CHAR(10) + AVERAGE")
    for i in range(0, len(vals), 60):
        call("set_range_value", {"file_id": rid, "sheet_id": sid,
                                 "values": vals[i:i + 60]})
    print("REPORT %s | %s | %d teams | live formulas from %s" %
          (sid, name, len(starts), detail))


# --------------------------------------------------------------------------
# tags: refresh the local copy of the week workbook Tags tab
# --------------------------------------------------------------------------
def cmd_tags(cfg, week, args, team="", out_path=None):
    """The tagging app's 18-column A-R paste -> tools/data/wNN-tags-tab.csv.

    build_drillbox.py reads this file and cuts only the #drillbox rows. Nothing
    is written back to Tencent Docs here; the sheet stays the source of truth.
    With `team` the CSV is scoped to one team's tags for a partial Track 3 run.
    """
    w = resolve_week(cfg, week)
    rows = grid(w["file_id"], w["tags"], 0, 200, 0, 18)
    rows = [r[:18] for r in rows if any(str(v).strip() for v in r)]
    if not rows:
        raise RuntimeError("Tags tab is empty for %s" % week)
    if team:
        rows = [rows[0]] + [r for r in rows[1:]
                            if canon_team(team_of(r[1])) == team]
        if len(rows) == 1:
            raise RuntimeError("No tags for team %s in %s" % (team, week))
    out = Path(out_path) if out_path else TOOLS_DATA / ("%s-tags-tab.csv" % week.lower())
    with out.open("w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows(rows)
    opted = sum(1 for r in rows[1:] if len(r) > 13
                and re.search(r"(^|\s)#drillbox\b", r[13] or "", re.I))
    print("TAGS %s -> %s | %d tag rows | %d #drillbox opt-ins"
          % (week, out, len(rows) - 1, opted))
    return out


def canon_team(team):
    """U9-G and U09-G are the same team: datasets use the padded form."""
    m = re.fullmatch(r"\s*U0?(\d+)-([A-Z])\s*", team or "", re.I)
    return "U%02d-%s" % (int(m.group(1)), m.group(2).upper()) if m else (team or "").strip()


def team_of(video_id):
    m = re.search(r"-U(\d+)([A-Z])-", video_id or "")
    return "U%02d-%s" % (int(m.group(1)), m.group(2)) if m else ""


def resolve_team(cfg, text):
    """Accept a team code (U11-G) OR a squad code (JUV -> U11-G)."""
    t = canon_team(text)
    teams = cfg.get("teams") or {}
    if t in teams:
        return t
    for code, meta in teams.items():
        if str((meta or {}).get("group", "")).upper() == str(text or "").strip().upper():
            return canon_team(code)
    return t


def team_slug(team):
    return re.sub(r"[^A-Za-z0-9]+", "-", team).strip("-").lower() or "team"


def compilation_team(filename):
    """W14-U09G-WEEK-COMPILATION.mp4 -> U09-G (seeds the legacy overview map)."""
    m = re.search(r"-U(\d+)([A-Z])-WEEK-COMPILATION", filename or "", re.I)
    return "U%02d-%s" % (int(m.group(1)), m.group(2).upper()) if m else ""


def cmd_moments(cfg, week, args):
    """Track 3 -> WEIYUN. Player-tagged moments are NEVER published on Pages.

    Chain: refresh Tags tab -> render every moment + team overview outside the
    repo -> stage readable filenames -> upload non-#drillbox clips to Weiyun ->
    write Weiyun share links into Tags S/T (and the folder link in U).
    #drillbox rows keep their website Drillbox link; they are not Track 3.
    The builder gates team compilations to one build per week/team once the
    team has more than 12 Track 3 player tags; new tags only add single clips.
    """
    w = resolve_week(cfg, week)
    # --team scopes the whole chain to one squad's tags (e.g. JUV/U11-G), so a
    # freshly tagged team can be rendered without re-rendering or unlinking
    # the teams that were already delivered earlier in the week.
    team = resolve_team(cfg, getattr(args, "team", "") or "")
    overview = canon_team(args.overview or team or "U11-G")
    slug = team_slug(team)
    main_links_path = TOOLS_DATA / ("%s-weiyun-links.json" % week.lower())
    links_path = (TOOLS_DATA / ("%s-%s-weiyun-links.json" % (week.lower(), slug))
                  if team else main_links_path)
    stage_json = TOOLS_DATA / ("%s-%s-weiyun-staging.json" % (week.lower(), slug)) \
        if team else TOOLS_DATA / ("%s-weiyun-staging.json" % week.lower())
    tags_csv = cmd_tags(
        cfg, week, args, team=team,
        out_path=(TOOLS_DATA / ("%s-%s-tags-tab.csv" % (week.lower(), slug))
                  if team else None))
    if team:
        print("SCOPE --team %s | overview %s | tags %s | links %s"
              % (team, overview, tags_csv.name, links_path.name))

    # Remember already-delivered compilation links before the uploader rewrites
    # this file. A gate-skipped run stages NO new compilation, so without this
    # merge column T would be cleared on the next link pass.
    prev_links = {}
    if links_path.exists():
        try:
            prev_links = json.loads(links_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            prev_links = {}

    if not getattr(args, "links_only", False):
        track3_root = Path(cfg.get("track3_root") or (REPO.parent / "track3-staging"))
        build = [sys.executable, str(REPO / "tools" / "build_tag_moments.py"),
                 "--week", week, "--tags", str(tags_csv),
                 "--data", str(TAG_DATA / ("%s-data.js" % week.lower())),
                 "--source", str(Path(cfg["source_root"]) / "CURRENT"),
                 "--overview", overview, "--out", str(track3_root / "rendered"),
                 "--stage-json", str(stage_json),
                 "--transition", str(args.transition),
                 "--intro", str(args.intro)]
        if getattr(args, "keep_duplicates", False):
            build.append("--keep-duplicates")
        if getattr(args, "force_compilation", False):
            build.append("--force-compilation")
        build += ["--min-compilation-tags",
                  str(getattr(args, "min_compilation_tags", 13))]
        if args.dry_run:
            build.append("--dry-run")
        elif getattr(args, "stage_only", False):
            build.append("--stage-only")
        elif getattr(args, "compilation_only", False):
            build.append("--compilation-only")
        print("MOMENTS %s -> %s" % (week, " ".join(build[1:])))
        # Keep rendered/ and weiyun/ staging under the SAME root when the
        # registry overrides the default (otherwise the uploader looks in a
        # different folder than the builder wrote to).
        env = dict(os.environ, FCG_TRACK3_ROOT=str(track3_root))
        subprocess.run(build, check=True, env=env)
        if args.dry_run:
            return
        up = [sys.executable, str(REPO / "tools" / "upload_moments_weiyun.py"),
              "--week", week, "--replace",
              "--staging", str(stage_json), "--out", str(links_path)]
        if w.get("weiyun_dir_key"):
            up += ["--dir-key", w["weiyun_dir_key"]]
        parent = (w.get("weiyun_parent_dir_key") or
                  cfg.get("weiyun_root_by_topic", {}).get(w.get("topic") or "", ""))
        if parent:
            up += ["--parent-dir-key", parent]
        print("UPLOAD %s -> Weiyun" % week)
        subprocess.run(up, check=True)
        if prev_links:
            fresh = json.loads(links_path.read_text(encoding="utf-8"))
            merged_ov = dict(prev_links.get("overviews") or {})
            merged_ov.update(fresh.get("overviews") or {})
            if merged_ov:
                fresh["overviews"] = merged_ov
            if not fresh.get("overview") and prev_links.get("overview"):
                fresh["overview"] = prev_links["overview"]
            for k in ("dir_key", "parent_dir_key", "folder_share_url"):
                if not fresh.get(k) and prev_links.get(k):
                    fresh[k] = prev_links[k]
            links_path.write_text(
                json.dumps(fresh, indent=2, ensure_ascii=False) + "\n",
                encoding="utf-8")

    links = json.loads(links_path.read_text(encoding="utf-8"))
    if team:
        # Merge this team's records into the week-wide link store. `overviews`
        # is keyed by team so two squads can each keep their own compilation
        # (W14: U09-G and U11-G). Older single-overview files are seeded from
        # their compilation filename, never discarded.
        main = (json.loads(main_links_path.read_text(encoding="utf-8"))
                if main_links_path.exists() else {})
        main.setdefault("files", {}).update(links.get("files") or {})
        ov_map = dict(main.get("overviews") or {})
        if not ov_map and main.get("overview"):
            prev = compilation_team((main["overview"] or {}).get("filename", ""))
            if prev:
                ov_map[prev] = main["overview"]
        if links.get("overview"):
            ov_map[team] = links["overview"]
        main["overviews"] = ov_map
        for k in ("dir_key", "parent_dir_key", "folder_share_url"):
            if links.get(k):
                main[k] = links[k]
        main["week"] = week
        main_links_path.write_text(json.dumps(main, indent=2, ensure_ascii=False) + "\n",
                                   encoding="utf-8")
        links = main
    base = "https://" + (REPO / "CNAME").read_text(encoding="utf-8").strip()
    db_by_tag = {}
    db_path = REPO / "drillbox-videos" / "manifest.json"
    if db_path.exists():
        for e in json.loads(db_path.read_text(encoding="utf-8")).get("entries", {}).values():
            if e.get("tag") and e.get("url"):
                db_by_tag[e["tag"]] = e["url"]
    # Tag metadata is read PER ROW from the sheet, not keyed by event_id:
    # a bare Drillbox row and a re-tagged player clip can legally share an
    # event_id (W13 U12 does). A dict would silently give the Drillbox row
    # the player's Weiyun link and strip its website Drillbox link.
    cells = grid(w["file_id"], w["tags"], 0, 200, 0, 20, raw=True)
    rows = [(r, c.get(0, "").strip(), c) for r, c in sorted(cells.items())
            if r > 0 and c.get(0, "").strip()]

    def put(row, col, text, url=""):
        p = {"file_id": w["file_id"], "sheet_id": w["tags"],
             "row": row, "col": col}
        try:
            call("clear_link", dict(p))
        except RuntimeError as e:
            # clear_link fails harmlessly when the cell has no link yet.
            if "not link type" not in str(e) and "cell is empty" not in str(e):
                raise
        call("set_cell_value", dict(p, value_type="STRING", string_value=text))
        if url:
            call("set_link", dict(p, url=url))

    folder = links.get("folder_share_url", "")
    # Per-team compilation links: a week can deliver several squads one at a
    # time. A legacy single `overview` record belongs to --overview's team.
    ov_map = dict(links.get("overviews") or {})
    if not ov_map and links.get("overview"):
        ov_map[overview] = links["overview"]
    put(0, 18, "clip (Weiyun / Drillbox)")
    put(0, 19, "week compilation (Weiyun)")
    put(0, 20, "all %s clips (Weiyun)" % week, folder)
    weiyun_links = db_links = ov_links = 0
    for row, event_id, c in rows:
        video_id = c.get(1) or ""
        row_team = canon_team(team_of(video_id))
        if team and row_team != team:
            # Partial run: leave already-delivered teams' S/T cells alone.
            continue
        bare = (c.get(2) or "").strip().upper() == "DRILLBOX"
        drillbox = bool(re.search(r"(^|\s)#drillbox\b", c.get(13) or "", re.I))
        rec = (links.get("files") or {}).get(event_id) or {}
        # A bare Drillbox row is Track 2 ONLY: keep its website link even when
        # a re-tagged player clip happens to reuse the same event_id.
        if bare and db_by_tag.get(event_id):
            put(row, 18, "▶ Drillbox", base + db_by_tag[event_id])
            db_links += 1
        elif rec.get("share_url"):
            put(row, 18, "☁ Weiyun", rec["share_url"])
            weiyun_links += 1
        elif drillbox and db_by_tag.get(event_id):
            put(row, 18, "▶ Drillbox", base + db_by_tag[event_id])
            db_links += 1
        else:
            put(row, 18, "", "")
        # A bare Drillbox row is not part of the week compilation. Each team
        # gets its OWN compilation link, never another squad's.
        ov = ov_map.get(row_team) or {}
        if ov.get("share_url") and not bare:
            put(row, 19, "%s compilation ☁" % row_team, ov["share_url"])
            ov_links += 1
        else:
            put(row, 19, "", "")
    print("MOMENTS %s | %d Weiyun clips + %d Drillbox links + %d overview links"
          " | folder %s" % (week, weiyun_links, db_links, ov_links, folder or "-"))


# --------------------------------------------------------------------------
def cmd_status(cfg, week, args):
    w = resolve_week(cfg, week)
    rows = read_board(cfg, w)
    cnt = Counter(d["status"] for _, d in iter_board(rows))
    print("WEEK %s | workbook %s (%s)" % (week, w["title"], w["file_id"]))
    print("  Board %s | Tags %s | queue %s" % (w["board"], w["tags"], w["queue"]))
    print("  Status:", dict(cnt))
    print("  Redo:", ["%s %s" % (b["team"], d["drill"]) for b, d in rejected(rows)])
    print("  Pending:", ["%s %s" % (b["team"], d["drill"])
                         for b, d in iter_board(rows) if d["status"] == "Pending"])
    cur = Path(cfg["source_root"]) / "CURRENT"
    print("  CURRENT mp4:", len(list(cur.glob("*.mp4"))))
    _, templates = load_existing_data(week)
    print("  tagging/data/%s-data.js clips: %d" % (week.lower(), len(templates)))
    print("  report detail: %s | compact: %s" %
          (w.get("report_detail"), w.get("report_compact")))


def main():
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["weeks", "status", "tags", "moments", "focus",
                                        "data", "clean", "restore", "queue", "report", "all"])
    ap.add_argument("--overview", default="",
                    help="moments: team to build the week compilation for "
                         "(defaults to --team, else U11-G)")
    ap.add_argument("--team", default="",
                    help="moments: render ONLY this team's tags (team code U11-G "
                         "or squad code JUV); keeps other teams' links untouched")
    ap.add_argument("--links-only", action="store_true",
                    help="moments: only rewrite the Tags tab links (no render/upload)")
    ap.add_argument("--stage-only", action="store_true",
                    help="moments: stage already-rendered clips for Weiyun")
    ap.add_argument("--compilation-only", action="store_true",
                    help="moments: rebuild the week compilation from rendered clips")
    ap.add_argument("--force-compilation", action="store_true",
                    help="moments: build/rebuild the week compilation even below "
                         "the >12-tag gate or when one was already delivered")
    ap.add_argument("--min-compilation-tags", type=int, default=13,
                    help="moments: Track 3 player tags needed before a team "
                         "compilation (default 13 = more than 12)")
    ap.add_argument("--keep-duplicates", action="store_true",
                    help="moments: keep one clip per tag even when windows are identical")
    ap.add_argument("--transition", type=float, default=0.70,
                    help="moments: cut cue between clips (0 disables)")
    ap.add_argument("--intro", type=float, default=1.3,
                    help="moments: intro slate seconds (spec: exactly 1.3)")
    ap.add_argument("--week", default="W13")
    ap.add_argument("--topic", help="override topic, e.g. D2 (for a new week)")
    ap.add_argument("--topic-file", help="tools/data/<topic>-data.json")
    ap.add_argument("--compact-name", help="report: override the compact tab name")
    ap.add_argument("--set-default", action="store_true",
                    help="make this week the tagging app default")
    ap.add_argument("--gate", action="store_true",
                    help="data: footage-gated W15 mode - every take in the "
                         "footage grid enters tagging; the live review average "
                         "locks/unlocks it (avg >= 3.0)")
    ap.add_argument("--review", default="",
                    help="data --gate: path to the live ratings snapshot JSON")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.week not in cfg["weeks"]:
        raise SystemExit("Unknown week %s (config has %s)" %
                         (args.week, ", ".join(cfg["weeks"])))
    if args.topic:
        cfg["weeks"][args.week]["topic"] = args.topic
        cfg["weeks"][args.week]["topic_code"] = args.topic + "F"
    def dispatch():
        if args.command == "weeks":
            print("%-5s %-9s %-16s %-7s %s" % ("WEEK", "STATE", "WORKBOOK", "TOPIC", "READY"))
            for k, v in cfg["weeks"].items():
                print("%-5s %-9s %-16s %-7s %s" %
                      (k, v["state"], v["title"], v.get("topic") or "-",
                       "yes" if v.get("file_id") else "needs workbook + --topic"))
            return
        if args.command == "status":
            cmd_status(cfg, args.week, args)
        elif args.command == "tags":
            cmd_tags(cfg, args.week, args)
        elif args.command == "moments":
            cmd_moments(cfg, args.week, args)
        elif args.command == "focus":
            cmd_focus(cfg, args.week, args)
        elif args.command == "data":
            cmd_data(cfg, args.week, args)
        elif args.command in ("clean", "restore"):
            cmd_clean(cfg, args.week, args, restore=(args.command == "restore"))
        elif args.command == "queue":
            cmd_queue(cfg, args.week, args)
        elif args.command == "report":
            cmd_report(cfg, args.week, args)
        elif args.command == "all":
            cmd_focus(cfg, args.week, args)
            cmd_data(cfg, args.week, args)
            if not args.dry_run:
                cmd_clean(cfg, args.week, args)
                cmd_queue(cfg, args.week, args)

    try:
        dispatch()
    except RuntimeError as exc:
        print("ERROR: %s" % exc)
        if "not found yet" in str(exc):
            print("SETUP: duplicate the previous week workbook in Tencent Docs, name it exactly")
            print("       %s, then run with --topic <A/D code> --topic-file <file>.json" %
                  cfg["weeks"][args.week]["title"])
        sys.exit(1)


if __name__ == "__main__":
    main()
