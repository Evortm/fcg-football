#!/usr/bin/env python3
"""Import Codex's W15 U8 / U9-W tagging proposals into /tagging.

Reads times.csv + starts.csv from the Codex output folder, joins them on the
composite key (video_id, cycle_id, revision, rep_id), attaches the EXISTING FCG
clip ID / raw video file / roster (no new uploads or rendering), and writes
tagging/data/w15-proposals.js.

The selectable player list is the TRAINING GROUP, not the game team: it mirrors
tagging/assets/app.js currentTeamlist() - the clip's own List session, filtered
by the clip's group. Kids from one groupchat train together but can play matches
in different teams, so w15-data.js clip.rosterIds (team-based club roster) is
kept only as an audit field (club_roster_ids), not as the dropdown source.

Every imported record stays review_status="proposed". Approvals are an explicit
Easy action in the browser and live in a separate localStorage map; this script
never writes confirmed data and never rewrites the tagging store.
"""
import csv
import io
import json
import os
import re
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = r"C:/Users/munni/Documents/Codex/2026-12-11/can/outputs/WorkBuddy-W15-times"
OUT = os.path.join(ROOT, "tagging", "data", "w15-proposals.js")
# The hosted W15 review app shows the SAME proposed windows on its confirmation
# page. It is a separate deployment (track1/), so it needs its own data file.
SITE_OUT = os.path.join(ROOT, "track1", "w15-proposed-data.js")
# Optional window corrections from "Copy times" in the W15 rate modal. They are
# published only when WorkBuddy writes this file and reruns this generator.
CORR = os.path.join(ROOT, "tools", "data", "w15-rep-time-corrections.json")

# Codex video_id -> existing FCG clip (verified against tagging/data/w15-data.js
# and the raw files in tagging/media/w15/). Durations come from the Codex
# A2-D1-videobronnen.csv / source.json files and match the FCG clip metadata.
VIDEOS = {
    "W15-A2-U8-D1": {
        "fcg_video_id": "VID-FCG-A2F-D1-U08G-TUE-01",
        "fcg_team": "U08-G",
        "clip_file": "media/w15/W15-A2-D1-U8-TUE.mp4",
        "source_path": "C:/Users/munni/Documents/Dashboard/SesVid/A2-W15/TUE/U8-D1.mp4",
        "duration_s": 180.2667,
        "cut_s": 170,
        "sha1": "3e115e63d36cf56d45fbfa0417ba258a244de2c2",
    },
    "W15-A2-U9-W-D1": {
        "fcg_video_id": "VID-FCG-A2F-D1-U08W-TUE-01",
        "fcg_team": "U09-W",
        "clip_file": "media/w15/W15-A2-D1-U9W-TUE.mp4",
        "source_path": "C:/Users/munni/Documents/Dashboard/SesVid/A2-W15/TUE/U9W-D1.mp4",
        "duration_s": 170.966666,
        "cut_s": 170,
        "sha1": "f431e58db532e2fef7017355b9dea4130837c58d",
    },
}
ROLES = [
    {"role": "passer", "label": "Passer", "track_id": "P1", "rgb": "#C1F532"},
    {"role": "midfielder", "label": "Midfielder", "track_id": "P2", "rgb": "#54E6FF"},
    {"role": "defender", "label": "Defender", "track_id": "P3", "rgb": "#FF94CE"},
]
MATCH_KEY = ("video_id", "cycle_id", "revision", "rep_id")


def key_of(row):
    return "|".join(str(row[k]) for k in MATCH_KEY)


def num(v):
    if v is None or str(v).strip() == "":
        return None
    f = float(v)
    return int(f) if f.is_integer() else f


def load_edits():
    """Corrections + player tags from the review site's 'Copy times'/'Copy tags'."""
    if not os.path.isfile(CORR):
        return {}, {}
    raw = json.load(io.open(CORR, encoding="utf-8"))
    corr, tags = {}, {}
    for c in raw.get("corrections", []):
        k = c["key"]
        assert k not in corr, "duplicate correction key: " + k
        a, b = num(c["window_start_s"]), num(c["window_end_s"])
        assert a is not None and b is not None and a >= 0 and a < b, "bad window: " + k
        corr[k] = {"start": a, "end": b, "edited_by": c.get("edited_by", "Easy"),
                   "edited_at": c.get("edited_at", "")}
    for t in raw.get("player_tags", []):
        k = t["key"]
        assert k not in tags, "duplicate player tag: " + k
        assert str(t.get("role_hint", "")) in ("passer", "midfielder", "defender"), \
            "bad role for player tag: " + k
        tags[k] = {"player_id": t.get("player_id", ""),
                   "tagged_by": t.get("tagged_by", "Easy"), "tagged_at": t.get("tagged_at", "")}
    return corr, tags


def read_js_object(path, varname):
    """Read a `window.X = {...};` data file as JSON (one JS-only value stubbed)."""
    s = io.open(path, encoding="utf-8").read()
    s = s[s.index("=", s.index(varname)) + 1:].strip().rstrip(";").strip()
    s = s.replace("window.PILOT.roster", "null")
    # w15-data.js carries a small trailing IIFE after the object literal.
    obj, _ = json.JSONDecoder().raw_decode(s)
    return obj


def group_roster(clip, teamlist, pidx):
    """Same List-session + group filter as /tagging's TEAMLIST.

    Returns (roster, session_code, group). A shared HB session is filtered to
    the clip's training group; a single-group JX session keeps its guests.
    """
    code = teamlist["clipSessions"].get(clip["id"])
    assert code, "no List session mapped for " + clip["id"]
    session = teamlist["sessions"][code]
    group = clip.get("group") or teamlist.get("group")
    players = session["players"] if session.get("keepsGuests") else [
        p for p in session["players"] if p["group"] == group]
    assert players, "empty training-group roster for " + clip["id"]
    roster = []
    seen = set()
    for p in players:
        pid = p["id"]
        assert pid not in seen, "duplicate player in group roster: " + pid
        seen.add(pid)
        rp = pidx.get(pid, {})
        roster.append({"id": pid, "name": p.get("nickname") or rp.get("nickname", pid),
                       "cn": p.get("cn") or rp.get("cn", ""),
                       "team": p.get("team") or rp.get("team", ""),
                       "group": p.get("group") or rp.get("group", "")})
    return roster, code, group


def main():
    times = list(csv.DictReader(io.open(os.path.join(SRC, "times.csv"), encoding="utf-8-sig", newline="")))
    starts = list(csv.DictReader(io.open(os.path.join(SRC, "starts.csv"), encoding="utf-8-sig", newline="")))
    assert len(times) == 19, "expected 19 rep windows, got %d" % len(times)
    assert len(starts) == 57, "expected 57 starting positions, got %d" % len(starts)

    corr, tags = load_edits()
    assert all(k in {key_of(r) for r in times} for k in corr), "correction has no matching window"
    applied = 0
    for t in times:
        c = corr.get(key_of(t))
        if not c:
            continue
        # Starts share the window IN as source_time_s; keep the join invariant.
        for s in starts:
            if key_of(s) == key_of(t):
                s["source_time_s"] = str(c["start"])
        t["window_start_s"], t["window_end_s"] = str(c["start"]), str(c["end"])
        t["window_edited_by"], t["window_edited_at"] = c["edited_by"], c["edited_at"]
        applied += 1

    index = {key_of(r): r for r in times}
    assert len(index) == len(times), "duplicate composite key in times.csv"
    by_rep = {}
    for s in starts:
        k = key_of(s)
        assert k in index, "start has no matching window: %s" % k
        assert num(s["source_time_s"]) == num(index[k]["window_start_s"]), \
            "start time does not match its window: %s" % k
        by_rep.setdefault(k, []).append(s)
    assert len(by_rep) == 19 and all(len(v) == 3 for v in by_rep.values())
    assert all({x["role_hint"] for x in v} == {"passer", "midfielder", "defender"}
               for v in by_rep.values())
    assert all(r["review_status"] == "proposed" for r in times + starts)

    w15 = read_js_object(os.path.join(ROOT, "tagging", "data", "w15-data.js"), "window.FCG_W15")
    players = read_js_object(os.path.join(ROOT, "tagging", "data", "players.js"), "window.FCG_PLAYERS")
    teamlist = read_js_object(os.path.join(ROOT, "tagging", "data", "teamlist-w15.js"),
                              "window.FCG_TEAMLIST")
    pidx = {p["id"]: p for p in players["players"]}
    clips = {c["id"]: c for c in w15["clips"]}

    videos = []
    for vid, meta in VIDEOS.items():
        c = clips[meta["fcg_video_id"]]
        assert c["file"] == meta["clip_file"], "clip file mismatch for " + vid
        assert abs(float(c["duration"]) - meta["duration_s"]) < 0.01, "duration mismatch for " + vid
        assert os.path.isfile(os.path.join(ROOT, "tagging", meta["clip_file"])), \
            "raw video missing for " + vid
        cycle = next((r for r in times if r["video_id"] == vid), None)
        assert cycle is not None
        roster, code, group = group_roster(c, teamlist, pidx)
        videos.append(dict(
            video_id=vid, cycle_id=cycle["cycle_id"], revision=num(cycle["revision"]),
            team=cycle["team"], fcg_video_id=meta["fcg_video_id"], fcg_team=meta["fcg_team"],
            drill="D1", clip_file=meta["clip_file"], source_path=meta["source_path"],
            duration_s=meta["duration_s"], cut_s=meta["cut_s"], sha1=meta["sha1"],
            roster=roster, roster_group=group, roster_session=code,
            roster_source="W15-2026Fall List tab session " + code + " / group " + group,
            club_roster_ids=c["rosterIds"],
        ))

    vmap = {v["video_id"]: v for v in videos}
    reps, positions = [], []
    for t in times:
        v = vmap[t["video_id"]]
        k = key_of(t)
        rep = dict(
            video_id=t["video_id"], cycle_id=t["cycle_id"], revision=num(t["revision"]),
            rep_id=str(t["rep_id"]), key=k, fcg_video_id=v["fcg_video_id"],
            clip_file=v["clip_file"],
            window_start_s=num(t["window_start_s"]), window_end_s=num(t["window_end_s"]),
            verified_release_s=num(t["verified_release_s"]), truncated=t["truncated"] == "1",
            time_base=t["time_base"], review_status="proposed",
            approval_owner="Easy", approval_required=True,
        )
        if t.get("window_edited_at") or t.get("window_edited_by"):
            rep["window_edited_by"] = t["window_edited_by"]
            rep["window_edited_at"] = t["window_edited_at"]
        reps.append(rep)
        for s in sorted(by_rep[k], key=lambda x: [r["role"] for r in ROLES].index(x["role_hint"])):
            role = next(r for r in ROLES if r["role"] == s["role_hint"])
            positions.append(dict(
                video_id=s["video_id"], cycle_id=s["cycle_id"], revision=num(s["revision"]),
                rep_id=str(s["rep_id"]), key=k + "|" + role["role"], rep_key=k,
                source_time_s=num(s["source_time_s"]),
                role_hint=role["role"], role_label=role["label"], track_id=role["track_id"],
                x_norm=num(s["x_norm"]), y_norm=num(s["y_norm"]),
                anchor=s["anchor"], coordinates="normalized 0-1 from top-left of video",
                player_id="", review_status="proposed", approval_owner="Easy",
                approval_required=True,
            ))

    # Published player tags land in the SAME starts[].player_id field that the
    # /tagging assignment panel reads; no separate published file is needed.
    pkeys = {p["key"]: p for p in positions}
    assert all(k in pkeys for k in tags), "player tag has no matching start"
    roster_ids = {v["video_id"]: {x["id"] for x in v["roster"]} for v in videos}
    applied_tags = 0
    for k, t in tags.items():
        p = pkeys[k]
        assert not t["player_id"] or t["player_id"] in roster_ids[p["video_id"]], \
            "player not in the clip's training-group roster: " + k
        p["player_id"] = t["player_id"]
        p["tagged_by"], p["tagged_at"] = t["tagged_by"], t["tagged_at"]
        applied_tags += 1

    payload = {
        "source": SRC,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "week": "W15", "topic": "A2", "drill": "D1",
        "import_status": "proposed", "review_status": "proposed",
        "approval_owner": "Easy", "approval_required": True,
        "match_key": list(MATCH_KEY),
        "match_key_format": "video_id|cycle_id|revision|rep_id",
        "unique_key": "video_id + cycle_id + revision + rep_id (starts add role_hint)",
        "mode": "upsert (no duplicate rows on reimport; confirmed data is never overwritten)",
        "time_base": "source_start_seconds",
        "coordinates": "normalized 0-1 from top-left of video",
        "anchor": "shirt_center",
        "color": "role marker color is a visual identifier only - never a join key",
        "roles": ROLES,
        "videos": videos,
        "reps": reps,
        "starts": positions,
        "export_contract": {
            "consumer": "Codex individual player tracking videos",
            "join_keys": list(MATCH_KEY) + ["track_id"],
            "preserve_string_ids": True,
            "review_status": "confirmed only; proposed records are never exported",
            "approval_write": "approved_by=Easy + approved_at + review_status=confirmed, only after explicit approval",
            "fields": ["video_id", "fcg_video_id", "clip_file", "cycle_id", "revision", "rep_id",
                       "key", "window_start_s", "window_end_s", "verified_release_s", "truncated",
                       "time_base", "source_time_s", "role_hint", "track_id", "player_id",
                       "x_norm", "y_norm", "anchor", "coordinates", "review_status",
                       "approved_by", "approved_at", "approval_owner"],
        },
        "counts": {"videos": len(videos), "rep_windows": len(reps), "starting_positions": len(positions),
                   "proposed": len(reps) + len(positions), "confirmed": 0,
                   "time_corrections": applied, "player_tags": applied_tags},
    }
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("/* Generated by tools/import_w15_proposals.py - do not hand-edit. */\n")
        f.write("window.FCG_W15_PROPOSALS = ")
        f.write(json.dumps(payload, ensure_ascii=False, indent=2))
        f.write(";\n")
    site = {
        "source": SRC,
        "generated_at": payload["generated_at"],
        "week": "W15", "topic": "A2", "drill": "D1",
        "review_status": "proposed", "approval_owner": "Easy", "approval_required": True,
        "match_key": list(MATCH_KEY), "match_key_format": "video_id|cycle_id|revision|rep_id",
        "tagging_url": "/tagging/", "clip_base_url": "https://www.fcgfootball.com/tagging/",
        "videos": [dict({k: v[k] for k in ("video_id", "cycle_id", "revision", "team", "drill",
                                           "fcg_video_id", "clip_file", "duration_s",
                                           "roster_group", "roster_session", "roster_source")},
                        roster=v["roster"]) for v in videos],
        "reps": [{k: r[k] for k in ("key", "video_id", "fcg_video_id", "clip_file", "cycle_id",
                                    "revision", "rep_id", "window_start_s", "window_end_s",
                                    "verified_release_s", "truncated", "time_base", "review_status")}
                 for r in reps],
        "starts": [{k: p[k] for k in ("key", "rep_key", "video_id", "rep_id", "role_hint",
                                     "role_label", "track_id", "player_id")} for p in positions],
        "counts": {"videos": len(videos), "rep_windows": len(reps),
                   "starting_positions": len(positions), "time_corrections": applied,
                   "player_tags": applied_tags},
    }
    with io.open(SITE_OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("/* Generated by tools/import_w15_proposals.py - do not hand-edit. */\n")
        f.write("window.FCG_W15_PROPOSED = ")
        f.write(json.dumps(site, ensure_ascii=False, indent=2))
        f.write(";\n")
    print("wrote", SITE_OUT)
    print("wrote", OUT)
    print("videos", len(videos), "reps", len(reps), "starts", len(positions),
          "time corrections", applied, "player tags", applied_tags)
    for v in videos:
        print(" ", v["video_id"], "->", v["fcg_video_id"], v["clip_file"], "roster", len(v["roster"]))


if __name__ == "__main__":
    main()
