#!/usr/bin/env python3
"""Import Codex's W15 U8 / U9-W tagging proposals into /tagging.

Reads times.csv + starts.csv from the Codex output folder, joins them on the
composite key (video_id, cycle_id, revision, rep_id), attaches the EXISTING FCG
clip ID / raw video file / roster (no new uploads or rendering), and writes
tagging/data/w15-proposals.js + track1/w15-proposed-data.js.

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
# §9.4: scope/identity/positions come from the config release.
with io.open(os.path.join(ROOT, "tools", "data", "exchange-scope.json"), encoding="utf-8") as _f:
    SCOPE = json.load(_f)
# Phase 1: tools/fcg_exchange.py points this at the validated exchange batch.
# The legacy folder stays as the fallback / provenance source (contract §2).
SRC = os.environ.get("FCG_W15_SRC") or \
    r"C:/Users/munni/Documents/Codex/2026-12-11/can/outputs/WorkBuddy-W15-times"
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
VIDEOS = SCOPE["legacy_videos"]
ROLES = SCOPE["legacy_roles"]
MATCH_KEY = ("video_id", "cycle_id", "revision", "rep_id")


def key_of(row):
    return "|".join(str(row[k]) for k in MATCH_KEY)


def num(v):
    if v is None or str(v).strip() == "":
        return None
    f = float(v)
    return int(f) if f.is_integer() else f


def legacy_start_key(k):
    """Accept both the legacy `...|role_hint` key and the contract
    `start_key = <rep_key>|<position_id>` (§4.3, §5)."""
    ids, by_pos = SCOPE["position_ids"], SCOPE["role_by_position"]
    if k and k.rsplit("|", 1)[-1] in ids:
        return k.rsplit("|", 1)[0] + "|" + by_pos[k.rsplit("|", 1)[-1]]
    return k


def load_edits():
    """Corrections + player tags + position corrections.

    Inputs come either from "Copy times"/"Copy tags" (legacy) or from the
    automatic exchange bridge (tools/fcg_exchange.py, §13.1)."""
    if not os.path.isfile(CORR):
        return {}, {}, {}, []
    raw = json.load(io.open(CORR, encoding="utf-8"))
    corr, tags, pos = {}, {}, {}
    for c in raw.get("corrections", []):
        k = c["key"]
        assert k not in corr, "duplicate correction key: " + k
        a, b = num(c["window_start_s"]), num(c["window_end_s"])
        assert a is not None and b is not None and a >= 0 and a < b, "bad window: " + k
        corr[k] = {"start": a, "end": b, "edited_by": c.get("edited_by", "Easy"),
                   "edited_at": c.get("edited_at", "")}
    for t in raw.get("player_tags", []):
        k = legacy_start_key(t.get("key") or t.get("start_key"))
        assert k not in tags, "duplicate player tag: " + str(k)
        role = k.rsplit("|", 1)[-1]
        assert role in ("passer", "midfielder", "defender"), "bad role for player tag: " + str(k)
        tags[k] = {"player_id": t.get("player_id", ""),
                   "tagged_by": t.get("tagged_by", "Easy"), "tagged_at": t.get("tagged_at", "")}
    for c in raw.get("position_corrections", []):
        k = legacy_start_key(c.get("key") or c.get("start_key"))
        x, y = num(c.get("x_norm")), num(c.get("y_norm"))
        assert x is not None and y is not None and 0 <= x <= 1 and 0 <= y <= 1, \
            "bad position correction: " + str(k)
        pos[k] = {"x_norm": x, "y_norm": y, "edited_by": c.get("edited_by", "Easy"),
                  "edited_at": c.get("edited_at", "")}
    return corr, tags, pos, raw.get("coordinate_revalidation_reps", [])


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
    # Easy, 2026-12-13: on a shared timeslot an FE clip uses the PAR standard
    # (FE + PAR players). Extra groups come from the generated scope config;
    # sessions without them are unchanged. Mirrors app.js currentTeamlist().
    extras = SCOPE.get("roster_group_additions", {}).get(group, [])
    allowed = {group}
    allowed.update(extras)
    players = session["players"] if session.get("keepsGuests") else [
        p for p in session["players"] if p["group"] in allowed]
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
    return roster, code, group, extras


def normalize_starts(starts):
    """Contract v1.0 exchange columns -> the generator's legacy internals.
    The published payloads carry BOTH the legacy `key` (for the existing UI)
    and the canonical `start_key`/`position_id`/`player_key` (§5.1)."""
    out = []
    for s in starts:
        r = dict(s)
        if "position_id" in r:
            pid = r["position_id"]
            role = next(x for x in ROLES if x["track_id"] == pid)
            r["role_hint"], r["track_id"] = role["role"], pid
            r["role_label"] = role["label"]
        assert r.get("role_hint") in ("passer", "midfielder", "defender"), \
            "unknown role/position: " + str(r.get("role_hint"))
        out.append(r)
    return out


def main():
    times = list(csv.DictReader(io.open(os.path.join(SRC, "times.csv"), encoding="utf-8-sig", newline="")))
    starts = normalize_starts(list(csv.DictReader(
        io.open(os.path.join(SRC, "starts.csv"), encoding="utf-8-sig", newline=""))))
    assert len(times) == SCOPE["pilot_reps"], "unexpected rep window count: %d" % len(times)
    assert len(starts) == SCOPE["pilot_starts"], "unexpected start count: %d" % len(starts)

    corr, tags, pos_corr, revalidate = load_edits()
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
    assert len(by_rep) == SCOPE["pilot_reps"] and all(
        len(v) == SCOPE["position_count"] for v in by_rep.values())
    assert all({x["role_hint"] for x in v} == set(SCOPE["role_hints"])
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
        roster, code, group, extras = group_roster(c, teamlist, pidx)
        videos.append(dict(
            video_id=vid, cycle_id=cycle["cycle_id"], revision=num(cycle["revision"]),
            team=cycle["team"], fcg_video_id=meta["fcg_video_id"], fcg_team=meta["fcg_team"],
            drill=SCOPE["drill"], clip_file=meta["clip_file"], source_path=meta["source_path"],
            duration_s=meta["duration_s"], cut_s=meta["cut_s"], sha1=meta["sha1"],
            roster=roster, roster_group=group, roster_session=code,
            roster_source="W15-2026Fall List tab session " + code + " / group " + group +
                          (" + " + "+".join(extras) if extras else ""),
            club_roster_ids=c["rosterIds"],
        ))

    vmap = {v["video_id"]: v for v in videos}
    reps, positions = [], []
    for t in times:
        v = vmap[t["video_id"]]
        k = key_of(t)
        rep = dict(
            video_id=t["video_id"], cycle_id=t["cycle_id"], revision=num(t["revision"]),
            rep_id=str(t["rep_id"]), key=k, rep_key=k,
            fcg_video_id=v["fcg_video_id"],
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
                position_id=role["track_id"],
                start_key=k + "|" + role["track_id"],
                drill_format_id=s.get("drill_format_id", ""),
                camera_mapping_id=s.get("camera_mapping_id", ""),
                position_source=s.get("position_source", "video_measured") or "video_measured",
                confidence=num(s.get("confidence")),
                player_key=s.get("player_key", ""),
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

    # Draggable P1..P3 marker corrections from the online W15 app (§4.3).
    applied_pos = 0
    for k, c in pos_corr.items():
        assert k in pkeys, "position correction has no matching start: " + str(k)
        p = pkeys[k]
        p["x_norm"], p["y_norm"] = c["x_norm"], c["y_norm"]
        p["position_source"] = "human_correction"
        p["position_edited_by"], p["position_edited_at"] = c["edited_by"], c["edited_at"]
        applied_pos += 1
    # A corrected IN invalidates the coordinates of ALL position_count starts of
    # that rep: they need an explicit re-validation/correction event (§6.2).
    revalidated = {}
    for rk in revalidate:
        keys = [p["key"] for p in positions if p["rep_key"] == rk]
        changed = [k for k in keys if k in pos_corr]
        revalidated[rk] = {"start_keys": keys, "corrected": changed,
                           "status": "complete" if len(changed) == len(keys) else "pending"}

    payload = {
        "source": SRC,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "week": SCOPE["week"], "topic": SCOPE["topic"], "drill": SCOPE["drill"],
        "import_status": "proposed", "review_status": "proposed",
        "approval_owner": "Easy", "approval_required": True,
        "match_key": list(MATCH_KEY),
        "match_key_format": "video_id|cycle_id|revision|rep_id",
        # v1.2 §4.2/§4.5: `key` stays a deprecated read-alias during the
        # dual-read transition; the canonical columns are explicit.
        "key_semantics": {"reps.key": "rep_key", "starts.start_key": "start_key",
                          "starts.key": "legacy role alias (deprecated read-only)",
                          "tracking_inputs.key": "start_key"},
        "criteria_version": SCOPE["criteria_version"],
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
            "join_keys": ["rep_key", "start_key", "position_id"],
            "legacy_read_aliases": ["key", "track_id", "role_hint"],
            "no_join_on": ["time", "color", "rep_number_only"],
            "key_semantics": "start_key",
            "preserve_string_ids": True,
            "review_status": "confirmed only; proposed records are never exported",
            "approval_write": "approved_by=Easy + approved_at + review_status=confirmed, only after explicit approval",
            "fields": ["video_id", "fcg_video_id", "clip_file", "cycle_id", "revision", "rep_id",
                       "key", "window_start_s", "window_end_s", "verified_release_s", "truncated",
                       "time_base", "source_time_s", "role_hint", "track_id", "player_id",
                       "x_norm", "y_norm", "anchor", "coordinates", "review_status",
                       "approved_by", "approved_at", "approval_owner", "position_id",
                       "start_key", "player_key", "drill_format_id",
                       "rep_key", "camera_mapping_id", "link_revision", "assessment_status"],
        },
        "counts": {"videos": len(videos), "rep_windows": len(reps), "starting_positions": len(positions),
                   "proposed": len(reps) + len(positions), "confirmed": 0,
                   "time_corrections": applied, "player_tags": applied_tags,
                   "position_corrections": applied_pos},
        "coordinate_revalidation": revalidated,
    }
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("/* Generated by tools/import_w15_proposals.py - do not hand-edit. */\n")
        f.write("window.FCG_W15_PROPOSALS = ")
        f.write(json.dumps(payload, ensure_ascii=False, indent=2))
        f.write(";\n")
    site = {
        "source": SRC,
        "generated_at": payload["generated_at"],
        "week": SCOPE["week"], "topic": SCOPE["topic"], "drill": SCOPE["drill"],
        "review_status": "proposed", "approval_owner": "Easy", "approval_required": True,
        "match_key": list(MATCH_KEY), "match_key_format": "video_id|cycle_id|revision|rep_id",
        "key_semantics": "reps.key = rep_key; starts.start_key = start_key",
        "criteria_version": SCOPE["criteria_version"],
        "tagging_url": "/tagging/", "clip_base_url": "https://www.fcgfootball.com/tagging/",
        "videos": [dict({k: v[k] for k in ("video_id", "cycle_id", "revision", "team", "drill",
                                           "fcg_video_id", "clip_file", "duration_s",
                                           "roster_group", "roster_session", "roster_source")},
                        roster=v["roster"]) for v in videos],
        "reps": [{k: r[k] for k in ("key", "rep_key", "video_id", "fcg_video_id", "clip_file",
                                    "cycle_id", "revision", "rep_id", "window_start_s",
                                    "window_end_s", "verified_release_s", "truncated",
                                    "time_base", "review_status")}
                 for r in reps],
        "starts": [{k: p[k] for k in ("key", "start_key", "rep_key", "video_id", "rep_id",
                                     "role_hint", "role_label", "track_id", "position_id",
                                     "player_id", "player_key", "x_norm", "y_norm", "anchor",
                                     "position_source", "drill_format_id")} for p in positions],
        "counts": {"videos": len(videos), "rep_windows": len(reps),
                   "starting_positions": len(positions), "time_corrections": applied,
                   "player_tags": applied_tags, "position_corrections": applied_pos},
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
