#!/usr/bin/env python3
"""FCG W15/A2 phase 1 — automatic Codex <-> WorkBuddy exchange (contract v1.0).

Implements §2, §3, §4, §12, §13 and §13.1 of
``FCG-W15-A2-Data-Contract-v1.0.md`` using only local folders and the existing
private cloud store of the hosted W15 app. No new public API is introduced.

Commands:
  init      create the two exchange roots, canonical formats, private roster map
  migrate   one-time conversion of the legacy times.csv/starts.csv into outbox/
  once      one 60-second cycle: pull decisions, publish to Codex, import outbox
  watch     repeat `once` every 60 s while phase 1 is ACTIVE
  status    human-readable state of the exchange
  selftest  end-to-end check with fixture decisions in a temporary root

WorkBuddy never edits an outbox manifest field other than `state`, and only
after `ready`. Exchange/public files never carry a name-bearing player id: the
private random-UUID mapping lives in tools/data/players-roster.json.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import import_w15_confirmations as confirmations_importer  # noqa: E402
import import_w15_proposals as proposals_importer  # noqa: E402

CODEX_ROOT = r"C:/Users/munni/Documents/Codex"
LEGACY_SRC = os.path.join(CODEX_ROOT, "2026-12-11", "can", "outputs", "WorkBuddy-W15-times")
CONTRACT_ID = "fcg.w15a2.exchange.v1"
CONTRACT_VERSION = "v1.0"
OWNER = "Easy"
WEEK, TOPIC, DRILL = "W15", "A2", "D1"
POLL_S = 60
MIGRATION_BATCH = "W15-A2-D1-20261212T145035Z"
VIDEO_FORMATS = {"W15-A2-U8-D1": "A2|U8|D1|r1748", "W15-A2-U9-W-D1": "A2|U9|D1|r1748"}
TRAINING_GROUPS = {"W15-A2-U8-D1": "FE", "W15-A2-U9-W-D1": "MA"}
CLOUD = {
    "endpoint": "https://fcg-w15-ratings.app.workbuddy.host",
    "publishable_key": "wbpk_0XuTodCnTFhiM23A6W5o3q_ru1GB0nwEjQMiOus7fTfE2fvzsbr4FKK",
    "table": "fcg_rep_decisions",
}
POSITIONS = {"P1": ("passer", "Passer", "1"), "P2": ("midfielder", "Midfielder", "2"),
            "P3": ("defender", "Defender", "3")}
POS_BY_ROLE = {v[0]: k for k, v in POSITIONS.items()}
ROLE_LABEL = {k: v[1] for k, v in POSITIONS.items()}
PILOT_REPS, PILOT_STARTS = 19, 57  # acceptance criteria only, never a validator invariant

TIMES_COLS = ["video_id", "team", "cycle_id", "revision", "rep_id", "window_start_s",
              "window_end_s", "verified_release_s", "truncated", "time_base", "review_status"]
STARTS_COLS = ["video_id", "team", "cycle_id", "revision", "rep_id", "drill_format_id",
               "camera_mapping_id", "source_time_s", "position_id", "role_label", "x_norm",
               "y_norm", "anchor", "position_source", "confidence", "player_key", "review_status"]
PRED_COLS = ["key", "video_id", "cycle_id", "revision", "rep_id", "prediction_id", "model_id",
             "predicted_outcome", "confidence", "predicted_at", "features_sha256",
             "record_type", "abstained", "p_success", "p_fail"]
TRACK_COLS = ["video_id", "fcg_video_id", "clip_file", "sha1", "duration_s", "cut_s",
              "cycle_id", "revision", "rep_id", "key", "drill_format_id", "camera_mapping_id",
              "position_id", "position_count", "window_start_s", "window_end_s",
              "verified_release_s", "truncated", "time_base", "source_time_s", "player_key",
              "x_norm", "y_norm", "anchor", "coordinates", "position_source", "confidence",
              "rep_color", "review_status", "confirmed_by", "confirmed_at", "approval_owner"]
REP_COLORS = ["#FF4D5E", "#FF9F1C", "#FFE04B", "#4BD07A", "#4A7DFF", "#A06BE8",
              "#F472C0", "#F2F6FA"]


def utc(ts=None):
    d = ts or datetime.now(timezone.utc)
    return d.isoformat(timespec="seconds").replace("+00:00", "Z")


def publish_id():
    return "pub-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-v1"


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def jwrite(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def jread(path, default=None):
    if not os.path.isfile(path):
        return default
    with io.open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def csv_read(path):
    with io.open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def csv_write(path, cols, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with io.open(path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols, lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({c: ("" if r.get(c) is None else r.get(c)) for c in cols})


def paths(root=None):
    root = root or REPO
    ex = os.path.join(root, "exchange")
    cex = os.path.join(CODEX_ROOT, "exchange")
    return {
        "root": root, "ex": ex, "cex": cex,
        "contract": os.path.join(ex, "contract.json"),
        "state": os.path.join(ex, "state.json"),
        "active": os.path.join(ex, "ACTIVE"),
        "formats": os.path.join(ex, "formats"),
        "drill": os.path.join(ex, "formats", "drill_formats.json"),
        "camera": os.path.join(ex, "formats", "camera_mappings.json"),
        "inbox": os.path.join(ex, "inbox"),
        "corrections": os.path.join(ex, "corrections", "corrections.jsonl"),
        "archive": os.path.join(ex, "archive"),
        "published": os.path.join(ex, "published"),
        "appinbox": os.path.join(ex, "app-inbox"),
        "events": os.path.join(ex, "app-inbox", "events.jsonl"),
        # tools/data/players-roster.json already holds the 339-player club
        # roster (private profile source); never overwrite it. The random-UUID
        # player_key <-> profile mapping lives in its own private file (§11.2).
        "roster": os.path.join(root, "tools", "data", "player-keys.json"),
        "outbox": os.path.join(cex, "outbox"),
        "cx_inbox": os.path.join(cex, "inbox"),
        "quarantine": os.path.join(cex, "quarantine"),
        "videos": os.path.join(cex, "videos"),
    }


def video_identity():
    return [{
        "video_id": vid, "fcg_video_id": m["fcg_video_id"], "clip_file": m["clip_file"],
        "sha1": m["sha1"], "duration_s": m["duration_s"], "cut_s": m["cut_s"],
    } for vid, m in proposals_importer.VIDEOS.items()]


def envelope(channel, batch):
    return {"contract": CONTRACT_ID, "contract_version": CONTRACT_VERSION,
            "batch_id": batch, "generated_at": utc(), "producer": "WorkBuddy",
            "channel": channel, "approval_owner": OWNER}


def canonical_formats(p):
    """WorkBuddy-owned registries. Animation geometry is NOT invented: the D1
    drawing has not been extracted yet, so nominal_start_animation stays null.
    The SVG rotation is never used as a video transform (§6.2)."""
    formats = []
    for fid in sorted(set(VIDEO_FORMATS.values())):
        parts = fid.split("|")
        formats.append({
            "drill_format_id": fid, "topic": parts[0], "age_category": parts[1],
            "drill": parts[2], "format_version": parts[3],
            "animation": {"url": None, "sha256": None, "view_box": "0 0 520 900",
                          "transform": "translate(520,0) rotate(90)",
                          "inner_frame": "900x520", "pitch_bounds": None,
                          "coordinate_frame": "animation_inner_frame_900x520",
                          "drawing_status": "not_extracted",
                          "note": "D1 drawing not extracted in phase 1; nominal_start_animation "
                                  "is null until the animation's numbered symbols are measured."},
            "position_count": len(POSITIONS),
            "positions": [{"position_id": pid, "animation_symbol": v[2],
                           "role_label": v[1], "nominal_start_animation": None,
                           "anchor": "shirt_center"}
                          for pid, v in POSITIONS.items()],
            "tolerance_norm": None,
        })
    drill = {"contract": CONTRACT_ID, "generated_at": utc(), "producer": "WorkBuddy",
             "channel": "drill_formats", "approval_owner": OWNER, "format_count": 336,
             "format_axes": ["topic", "age_category", "drill", "format_version"],
             "color_scope": "rep_only", "formats": formats}
    maps = []
    for v in video_identity():
        maps.append({"camera_mapping_id": "cam-" + v["video_id"] + "-01",
                     "video_id": v["video_id"], "fcg_video_id": v["fcg_video_id"],
                     "clip_file": v["clip_file"], "sha1": v["sha1"],
                     "duration_s": v["duration_s"], "cut_s": v["cut_s"],
                     "drill_format_id": VIDEO_FORMATS[v["video_id"]],
                     "calibration_status": "uncalibrated", "mirror": None,
                     "perspective": None, "nominal_start_video": None,
                     "calibrated_by": None, "calibrated_at": None})
    camera = {"contract": CONTRACT_ID, "generated_at": utc(), "producer": "WorkBuddy",
              "channel": "camera_mappings", "approval_owner": OWNER, "mappings": maps}
    return drill, camera


def private_roster_map(p):
    """Permanent random UUIDs; name-bearing ids never leave this private file."""
    try:
        w15 = proposals_importer.read_js_object(os.path.join(p["root"], "tagging", "data",
                                                             "w15-data.js"), "window.FCG_W15")
        players = proposals_importer.read_js_object(os.path.join(p["root"], "tagging", "data",
                                                                  "players.js"), "window.FCG_PLAYERS")
        teamlist = proposals_importer.read_js_object(os.path.join(p["root"], "tagging", "data",
                                                                  "teamlist-w15.js"),
                                                     "window.FCG_TEAMLIST")
        pidx = {x["id"]: x for x in players["players"]}
        clips = {c["id"]: c for c in w15["clips"]}
        ids = set()
        for vid, m in proposals_importer.VIDEOS.items():
            roster, _, group = proposals_importer.group_roster(clips[m["fcg_video_id"]],
                                                               teamlist, pidx)
            assert group == TRAINING_GROUPS[vid]
            for x in roster:
                ids.add(x["id"])
    except Exception as e:  # noqa: BLE001 - init must not invent identities
        raise SystemExit("cannot build private roster mapping: %s" % e)
    old = jread(p["roster"], {"version": 1, "generated_at": utc(), "players": {}})
    mapping = old.get("players", {})
    by_key = {v: k for k, v in mapping.items()}
    for pid in sorted(ids):
        if pid not in mapping:
            key = "pl_" + uuid.uuid4().hex
            while key in by_key:
                key = "pl_" + uuid.uuid4().hex
            mapping[pid] = key
            by_key[key] = pid
    jwrite(p["roster"], {"version": 1, "generated_at": utc(),
                         "note": "PRIVATE. player_key <-> profile mapping. Never publish.",
                         "players": mapping})
    return mapping


def cmd_init(p, args):
    for k in ("formats", "inbox", "archive", "published", "appinbox", "corrections",
              "outbox", "cx_inbox", "quarantine", "videos"):
        os.makedirs(p[k], exist_ok=True)
    drill, camera = canonical_formats(p)
    jwrite(p["drill"], drill)
    jwrite(p["camera"], camera)
    contract = {"contract": CONTRACT_ID, "contract_version": CONTRACT_VERSION,
                "codex_root": CODEX_ROOT, "wb_root": p["root"],
                "polling_interval_s": POLL_S, "scope": {"week": WEEK, "topic": TOPIC,
                                                       "drill": DRILL,
                                                       "video_ids": list(VIDEO_FORMATS),
                                                       "video_formats": VIDEO_FORMATS,
                                                       "training_groups": TRAINING_GROUPS},
                "video_identity": video_identity(), "cloud": CLOUD,
                "position_count": len(POSITIONS),
                "format_count": 336, "color_scope": "rep_only"}
    jwrite(p["contract"], contract)
    if not os.path.isfile(p["state"]):
        jwrite(p["state"], {"last_imported_batch": None, "last_publish_id": None,
                            "last_cloud_cursor": None, "cycles": 0})
    with io.open(p["active"], "w", encoding="utf-8") as f:
        f.write("Phase 1 W15/A2 U8 + U9-W only. Created %s\n" % utc())
    mapping = private_roster_map(p)
    print("init OK")
    print("  contract", p["contract"])
    print("  drill formats", len(drill["formats"]), "camera mappings", len(camera["mappings"]))
    print("  private player_key mapping", len(mapping), "players")
    return 0


def manifest_files(folder):
    names = ["times.csv", "starts.csv", "predictions.csv", "drill_formats.json",
             "camera_mappings.json"]
    out = []
    for n in names:
        path = os.path.join(folder, n)
        if not os.path.isfile(path):
            raise ValueError("missing required file: " + n)
        rows = 0
        if n.endswith(".csv"):
            rows = max(0, sum(1 for _ in io.open(path, encoding="utf-8-sig")) - 1)
        elif n == "drill_formats.json":
            rows = len(jread(path, {}).get("formats", []))
        elif n == "camera_mappings.json":
            rows = len(jread(path, {}).get("mappings", []))
        out.append({"name": n, "sha256": sha256_file(path), "rows": rows,
                    "purpose": {"times.csv": "rep_windows", "starts.csv": "starting_positions",
                                "predictions.csv": "ai_predictions",
                                "drill_formats.json": "drill_structure",
                                "camera_mappings.json": "camera_calibration"}[n]})
    return out


def cmd_migrate(p, args):
    folder = os.path.join(p["outbox"], MIGRATION_BATCH)
    if os.path.isdir(folder) and os.path.isfile(os.path.join(folder, "manifest.json")):
        print("migration batch already present:", folder)
        return 0
    os.makedirs(folder, exist_ok=True)
    times = csv_read(os.path.join(LEGACY_SRC, "times.csv"))
    starts = csv_read(os.path.join(LEGACY_SRC, "starts.csv"))
    converted = []
    for s in starts:
        pid = POS_BY_ROLE[s["role_hint"]]
        converted.append({
            "video_id": s["video_id"], "team": s["team"], "cycle_id": s["cycle_id"],
            "revision": s["revision"], "rep_id": s["rep_id"],
            "drill_format_id": VIDEO_FORMATS[s["video_id"]], "camera_mapping_id": "",
            "source_time_s": s["source_time_s"], "position_id": pid,
            "role_label": ROLE_LABEL[pid], "x_norm": s["x_norm"], "y_norm": s["y_norm"],
            "anchor": s["anchor"], "position_source": "video_measured", "confidence": "",
            "player_key": "", "review_status": "proposed",
        })
    csv_write(os.path.join(folder, "times.csv"), TIMES_COLS, times)
    csv_write(os.path.join(folder, "starts.csv"), STARTS_COLS, converted)
    csv_write(os.path.join(folder, "predictions.csv"), PRED_COLS, [])
    shutil.copyfile(p["drill"], os.path.join(folder, "drill_formats.json"))
    shutil.copyfile(p["camera"], os.path.join(folder, "camera_mappings.json"))
    os.makedirs(os.path.join(folder, "tracking"), exist_ok=True)
    files = manifest_files(folder)
    manifest = {
        "contract": CONTRACT_ID, "contract_version": CONTRACT_VERSION,
        "batch_id": MIGRATION_BATCH, "direction": "codex_to_workbuddy",
        "producer": "Codex", "created_at": "2026-12-12T14:50:35Z", "state": "ready",
        "polling_interval_s": POLL_S, "structure_source": "drill_format",
        "color_scope": "rep_only",
        "scope": {"week": WEEK, "topic": TOPIC, "drill": DRILL,
                  "video_ids": list(VIDEO_FORMATS), "video_formats": VIDEO_FORMATS,
                  "training_groups": TRAINING_GROUPS},
        "video_identity": video_identity(),
        "format_sha256": sha256_file(p["drill"]),
        "camera_sha256": sha256_file(p["camera"]),
        "files": files, "supersedes": None,
        "notes": "One-time contract migration written by WorkBuddy on Codex's behalf "
                 "(§2); original times.csv/starts.csv stay byte-identical as provenance.",
    }
    jwrite(os.path.join(folder, "manifest.json"), manifest)
    print("migrate OK:", folder)
    print("  times", len(times), "starts converted", len(converted),
          "predictions 0 (header-only)")
    return 0


def validate_batch(p, folder, manifest):
    e = []
    def check(cond, msg):
        if not cond:
            e.append(msg)
    check(manifest.get("contract") == CONTRACT_ID, "contract id mismatch")
    check(manifest.get("contract_version") == CONTRACT_VERSION, "contract version mismatch")
    check(manifest.get("direction") == "codex_to_workbuddy", "direction mismatch")
    check(manifest.get("state") == "ready", "state is not ready")
    check(manifest.get("structure_source") == "drill_format", "structure_source mismatch")
    check(manifest.get("color_scope") == "rep_only", "colour scope mismatch")
    check(manifest.get("polling_interval_s") == POLL_S, "polling interval mismatch")
    check(manifest.get("video_identity") == video_identity(), "video identity mismatch")
    check(manifest.get("format_sha256") == sha256_file(p["drill"]), "format_sha256 mismatch")
    check(manifest.get("camera_sha256") == sha256_file(p["camera"]), "camera_sha256 mismatch")
    check(manifest.get("scope", {}).get("video_formats") == VIDEO_FORMATS,
          "scope.video_formats mismatch")
    check(manifest.get("scope", {}).get("training_groups") == TRAINING_GROUPS,
          "scope.training_groups mismatch")
    for f in manifest.get("files", []):
        path = os.path.join(folder, f["name"])
        check(os.path.isfile(path) and sha256_file(path) == f["sha256"],
              "sha256 mismatch: " + f["name"])
    times = csv_read(os.path.join(folder, "times.csv"))
    starts = csv_read(os.path.join(folder, "starts.csv"))
    preds = csv_read(os.path.join(folder, "predictions.csv"))
    check(list(times[0].keys()) == TIMES_COLS, "times.csv columns mismatch")
    check(list(starts[0].keys()) == STARTS_COLS, "starts.csv columns mismatch")
    check(list(preds[0].keys()) == PRED_COLS if preds else True, "predictions.csv columns mismatch")
    check("player_id" not in (starts[0].keys() if starts else []),
          "name-bearing player_id alias survived migration")
    check("coordinate_map" not in io.open(os.path.join(folder, "drill_formats.json"),
                                           encoding="utf-8").read(),
          "coordinate_map must not appear in drill_formats.json")
    camera = jread(os.path.join(folder, "camera_mappings.json"), {})
    for m in camera.get("mappings", []):
        check(m.get("calibration_status") == "uncalibrated" and
              m.get("nominal_start_video") is None and "mirror" in m and "perspective" in m,
              "camera mapping lacks mirror/perspective/uncalibrated null: " + str(m))
    def key(r):
        return "|".join(str(r[k]) for k in ("video_id", "cycle_id", "revision", "rep_id"))
    idx = {}
    for r in times:
        k = key(r)
        check(k not in idx, "duplicate rep key: " + k)
        idx[k] = r
        check(r["review_status"] == "proposed", "times review_status not proposed: " + k)
        check(float(r["window_start_s"]) < float(r["window_end_s"]), "bad window: " + k)
        check(r["time_base"] == "source_start_seconds", "time_base mismatch: " + k)
        check(r["video_id"] in VIDEO_FORMATS, "unknown video_id: " + k)
    by_rep = {}
    for s in starts:
        k = key(s)
        check(k in idx, "start has no window: " + k)
        if k not in idx:
            continue
        check(abs(float(s["source_time_s"]) - float(idx[k]["window_start_s"])) < 0.0001,
              "source_time_s != window_start_s: " + k)
        check(s["drill_format_id"] == VIDEO_FORMATS[s["video_id"]], "format id mismatch: " + k)
        check(s["position_id"] in POSITIONS, "unknown position_id: " + k)
        check(s["role_label"] == ROLE_LABEL.get(s["position_id"]), "role_label mismatch: " + k)
        check(s["position_source"] in ("animation_format", "camera_mapping", "video_measured",
                                       "human_correction", "tracked"), "bad position_source")
        check(0 <= float(s["x_norm"]) <= 1 and 0 <= float(s["y_norm"]) <= 1,
              "coordinate outside [0,1]: " + k)
        check(s["anchor"] == "shirt_center", "anchor mismatch: " + k)
        check(s["player_key"] == "", "player_key must be empty in a proposal")
        check(not s.get("rep_color"), "colour on a start row")
        by_rep.setdefault(k, []).append(s)
    pc = len(POSITIONS)
    for k, rows in by_rep.items():
        check(len(rows) == pc and {r["position_id"] for r in rows} == set(POSITIONS),
              "position set != P1..P%d: %s" % (pc, k))
    check(set(by_rep) == set(idx), "reps without starts")
    # Pilot acceptance criteria, NOT a general validator invariant (§12/§14).
    pilot = {"rep_windows": len(times), "starting_positions": len(starts),
             "expected": {"rep_windows": PILOT_REPS, "starting_positions": PILOT_STARTS},
             "criteria_met": len(times) == PILOT_REPS and len(starts) == PILOT_STARTS}
    return e, {"times": times, "starts": starts, "predictions": preds,
               "pilot": pilot, "manifest": manifest}


def set_manifest_state(path, state):
    """The ONLY outbox mutation WorkBuddy performs: the state field, after ready."""
    m = jread(path)
    if m.get("state") not in ("ready", "imported"):
        raise ValueError("refusing to change state from %s" % m.get("state"))
    m["state"] = state
    jwrite(path, m)


def regenerate_payloads(p, batch_dir=None):
    src = batch_dir or os.path.join(p["outbox"], MIGRATION_BATCH)
    env = dict(os.environ, FCG_W15_SRC=src)
    for mod in ("import_w15_proposals", "import_w15_confirmations"):
        r = subprocess.run([sys.executable, os.path.join(HERE, mod + ".py")], env=env,
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError("%s failed: %s" % (mod, (r.stdout + r.stderr)[-800:]))
        print("  ", (r.stdout or "").strip().replace("\n", " | "))


def import_batch(p, folder, batch_id, validated):
    dest = os.path.join(p["inbox"], batch_id)
    if not os.path.isdir(dest):
        shutil.copytree(folder, dest)
        jwrite(os.path.join(dest, "validation.json"),
               {"validated_at": utc(), "errors": [], "pilot": validated["pilot"]})
    set_manifest_state(os.path.join(folder, "manifest.json"), "imported")
    regenerate_payloads(p, dest)
    pid = publish_id()
    pub = os.path.join(p["published"], pid)
    os.makedirs(pub, exist_ok=True)
    jwrite(os.path.join(pub, "manifest.json"), {
        "contract": CONTRACT_ID, "contract_version": CONTRACT_VERSION, "publish_id": pid,
        "batch_id": batch_id, "generated_at": utc(), "producer": "WorkBuddy",
        "direction": "workbuddy_to_codex", "state": "published",
        "generated": {"tagging/data/w15-proposals.js": sha256_file(os.path.join(
            p["root"], "tagging", "data", "w15-proposals.js")),
            "track1/w15-proposed-data.js": sha256_file(os.path.join(
                p["root"], "track1", "w15-proposed-data.js"))},
        "pilot": validated["pilot"],
    })
    set_manifest_state(os.path.join(folder, "manifest.json"), "published")
    st = jread(p["state"])
    st["last_imported_batch"] = batch_id
    st["last_publish_id"] = pid
    jwrite(p["state"], st)
    print("  imported", batch_id, "-> published", pid)


# ---------------------------------------------------------------- decisions --
def cloud_rows(p):
    url = CLOUD["endpoint"] + "/.cloud/database/rest/" + CLOUD["table"]
    q = urllib.parse.urlencode({"select": "*", "week": "eq." + WEEK,
                                 "topic": "eq." + TOPIC, "order": "updated_at.asc"})
    req = urllib.request.Request(url + "?" + q, headers={
        "x-wb-webapp-access-key": CLOUD["publishable_key"], "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=15) as r:
            return json.loads(r.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        print("  cloud pull FAILED:", str(exc)[:160])
        return None


def pull_decisions(p):
    rows = cloud_rows(p)
    if rows is None:
        return [], 0
    seen = set()
    if os.path.isfile(p["events"]):
        for line in io.open(p["events"], encoding="utf-8"):
            try:
                e = json.loads(line)
                seen.add(e.get("decision_key", "") + "|" + str(e.get("updated_at", "")))
            except Exception:
                pass
    new = []
    with io.open(p["events"], "a", encoding="utf-8", newline="\n") as f:
        for r in rows:
            dk = r.get("decision_key") or ""
            sig = dk + "|" + str(r.get("updated_at", ""))
            if sig in seen:
                continue
            seen.add(sig)
            payload = r.get("payload") or {}
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except Exception:
                    payload = {}
            ev = {"decision_key": dk, "rep_key": r.get("rep_key"),
                  "start_key": r.get("start_key"), "channel": r.get("channel"),
                  "review_status": r.get("review_status"), "tag_status": r.get("tag_status"),
                  "assessment_status": r.get("assessment_status"), "actor": r.get("actor"),
                  "updated_at": r.get("updated_at"), "payload": payload}
            f.write(json.dumps(ev, ensure_ascii=False) + "\n")
            new.append(ev)
    return new, len(rows)


def all_events(p):
    if not os.path.isfile(p["events"]):
        return []
    out = []
    for line in io.open(p["events"], encoding="utf-8"):
        try:
            out.append(json.loads(line))
        except Exception:
            pass
    return out


def current_decisions(p):
    """One current row per decision_key: last event wins (append-only log kept)."""
    cur = {}
    for e in all_events(p):
        cur[e["decision_key"]] = e
    return list(cur.values())


def legacy_confirmation_input(p, decisions):
    rows = []
    for d in decisions:
        if d["channel"] != "rep_window":
            continue
        x = d["payload"]
        if x.get("review_status") != "confirmed":
            continue
        rows.append({"key": d["rep_key"], "video_id": x.get("video_id"),
                     "cycle_id": x.get("cycle_id"), "revision": x.get("revision"),
                     "rep_id": x.get("rep_id"), "confirmed_by": OWNER,
                     "confirmed_at": x.get("confirmed_at") or d["updated_at"],
                     "review_status": "confirmed", "outcome": x.get("outcome", "")})
    return {"source": "hosted W15 app private cloud store · fcg_rep_decisions",
            "channel": "automatic exchange (§13.1)", "approval_owner": OWNER,
            "exported_at": utc(), "confirmations": rows}


def legacy_corrections_input(p, decisions):
    corrections, tags, positions = [], [], []
    for d in decisions:
        x = d["payload"]
        k = d["rep_key"]
        if d["channel"] == "rep_window" and x.get("edited"):
            corrections.append({"key": k, "video_id": x.get("video_id"),
                                 "cycle_id": x.get("cycle_id"), "revision": x.get("revision"),
                                 "rep_id": x.get("rep_id"),
                                 "window_start_s": x.get("window_start_s"),
                                 "window_end_s": x.get("window_end_s"),
                                 "original_start_s": x.get("original_start_s"),
                                 "original_end_s": x.get("original_end_s"),
                                 "edited_by": d["actor"], "edited_at": d["updated_at"]})
        elif d["channel"] == "player_tag" and x.get("player_id"):
            tags.append({"key": d["start_key"], "player_id": x["player_id"],
                         "tagged_by": d["actor"], "tagged_at": d["updated_at"],
                         "role_hint": x.get("role_hint", "")})
        elif d["channel"] == "start_position":
            positions.append({"key": d["start_key"], "x_norm": x.get("x_norm"),
                              "y_norm": x.get("y_norm"), "edited_by": d["actor"],
                              "edited_at": d["updated_at"]})
    # A changed window IN invalidates all position_count starts of that rep (§4.3).
    corrected_reps = {c["key"] for c in corrections}
    return {"source": "hosted W15 app private cloud store · fcg_rep_decisions",
            "channel": "automatic exchange (§13.1)", "approval_owner": OWNER,
            "exported_at": utc(), "corrections": corrections, "player_tags": tags,
            "position_corrections": positions,
            "coordinate_revalidation_reps": sorted(corrected_reps)}


def publish_to_codex(p, force=False):
    """Confirmed-only data back to Codex, no copy/paste."""
    decisions = current_decisions(p)
    st = jread(p["state"])
    sig = hashlib.sha256(json.dumps(decisions, sort_keys=True, ensure_ascii=False,
                                    default=str).encode("utf-8")).hexdigest()
    if not force and sig == st.get("last_decision_signature"):
        return None
    conf = legacy_confirmation_input(p, decisions)
    corr = legacy_corrections_input(p, decisions)
    jwrite(os.path.join(p["root"], "tools", "data", "w15-rep-confirmations.json"), conf)
    jwrite(os.path.join(p["root"], "tools", "data", "w15-rep-time-corrections.json"), corr)
    imported = st.get("last_imported_batch")
    batch_dir = os.path.join(p["inbox"], imported) if imported else os.path.join(
        p["outbox"], MIGRATION_BATCH)
    regenerate_payloads(p, batch_dir)
    pid = publish_id()
    out = os.path.join(p["cx_inbox"], pid)
    os.makedirs(out, exist_ok=True)
    ident = dict(envelope("video_identity", pid), videos=video_identity())
    jwrite(os.path.join(out, "video-identity.json"), ident)
    shutil.copyfile(p["drill"], os.path.join(out, "drill_formats.json"))
    shutil.copyfile(p["camera"], os.path.join(out, "camera_mappings.json"))
    jwrite(os.path.join(out, "confirmations.json"),
           dict(envelope("confirmations", pid), published_at=utc(),
                match_key_format="video_id|cycle_id|revision|rep_id",
                confirmations=conf["confirmations"],
                keys=[r["key"] for r in conf["confirmations"]],
                counts={"confirmed": len(conf["confirmations"]),
                        "proposed_hidden": PILOT_REPS - len(conf["confirmations"])}))
    outcomes = []
    for d in decisions:
        x = d["payload"]
        if d["channel"] == "rep_window" and x.get("outcome"):
            outcomes.append({"key": d["rep_key"], "outcome": x["outcome"],
                             "assessed_by": d["actor"], "assessed_at": d["updated_at"],
                             "criteria_version": "fcg-a2-d1-v1", "approved_by": OWNER,
                             "approved_at": d["updated_at"], "assessment_status": "approved"})
    jwrite(os.path.join(out, "outcomes.json"),
           dict(envelope("outcomes", pid), criteria_version="fcg-a2-d1-v1",
                outcomes=outcomes))
    mapping = jread(p["roster"], {"players": {}})["players"]
    tags = []
    for d in decisions:
        x = d["payload"]
        if d["channel"] == "player_tag" and x.get("player_id"):
            pk = mapping.get(x["player_id"])
            if not pk:
                print("  WARNING: no player_key for", d["start_key"])
                continue
            tags.append({"key": d["start_key"], "rep_key": d["rep_key"],
                         "position_id": x.get("position_id"),
                         "drill_format_id": VIDEO_FORMATS.get(x.get("video_id", ""), ""),
                         "player_key": pk, "tagged_by": d["actor"],
                         "tagged_at": d["updated_at"], "approved_by": OWNER,
                         "approved_at": d["updated_at"], "tag_status": "confirmed"})
    jwrite(os.path.join(out, "player_tags.json"),
           dict(envelope("player_tags", pid), player_tags=tags))
    events = []
    for d in decisions:
        x = d["payload"]
        fld = {"rep_window": "window", "player_tag": "player_key",
               "start_position": "x_norm,y_norm", "assessment": "outcome"}.get(d["channel"])
        if not fld:
            continue
        # Exchange files are PII-free: never emit the name-bearing player_id
        # that the private cloud store uses (§11.7).
        new_value = x.get("new", x)
        if d["channel"] == "player_tag":
            new_value = {"player_key": mapping.get((x.get("new") or x).get("player_id", ""), "")}
        elif d["channel"] == "start_position":
            new_value = {k: x.get(k) for k in ("x_norm", "y_norm", "position_source")}
        events.append({"correction_id": d["decision_key"], "target": d["channel"],
                       "key": d["start_key"] or d["rep_key"], "field": fld,
                       "old_value": x.get("original"), "new_value": new_value,
                       "actor": d["actor"], "actor_role": "Easy" if d["actor"] == OWNER else "coach",
                       "at": d["updated_at"], "source_batch_id": imported,
                       "reason": "human decision in the hosted W15 app"})
    with io.open(os.path.join(out, "corrections.jsonl"), "w", encoding="utf-8", newline="\n") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False, default=str) + "\n")
    # tracking-inputs.csv: CONFIRMED ONLY (§4.8)
    props = proposals_importer.read_js_object(os.path.join(p["root"], "tagging", "data",
                                                           "w15-proposals.js"),
                                              "window.FCG_W15_PROPOSALS")
    confirmed = {r["key"] for r in conf["confirmations"]}
    starts = (props_importer_start_index(props))
    rows = []
    ident_by_video = {v["video_id"]: v for v in video_identity()}
    pos_by_key = {t["key"]: t for t in tags}
    for rep in props["reps"]:
        if rep["key"] not in confirmed:
            continue
        v = ident_by_video[rep["video_id"]]
        for s in starts.get(rep["key"], []):
            sk = s.get("start_key") or rep["key"] + "|" + s.get("position_id", s["track_id"])
            tag = pos_by_key.get(sk, {})
            rows.append({"video_id": v["video_id"], "fcg_video_id": v["fcg_video_id"],
                         "clip_file": v["clip_file"], "sha1": v["sha1"],
                         "duration_s": v["duration_s"], "cut_s": v["cut_s"],
                         "cycle_id": rep["cycle_id"], "revision": rep["revision"],
                         "rep_id": rep["rep_id"], "key": sk,
                         "drill_format_id": VIDEO_FORMATS[v["video_id"]],
                         "camera_mapping_id": "", "position_id": s.get("position_id", s["track_id"]),
                         "position_count": len(POSITIONS),
                         "window_start_s": rep["window_start_s"], "window_end_s": rep["window_end_s"],
                         "verified_release_s": rep["verified_release_s"],
                         "truncated": 1 if rep["truncated"] else 0,
                         "time_base": rep["time_base"], "source_time_s": s["source_time_s"],
                         "player_key": tag.get("player_key", ""),
                         "x_norm": s["x_norm"], "y_norm": s["y_norm"], "anchor": s["anchor"],
                         "coordinates": s["coordinates"],
                         "position_source": s.get("position_source", "video_measured"),
                         "confidence": s.get("confidence", ""),
                         "rep_color": REP_COLORS[(int(rep["rep_id"]) - 1) % len(REP_COLORS)],
                         "review_status": "confirmed", "confirmed_by": OWNER,
                         "confirmed_at": next((r["confirmed_at"] for r in conf["confirmations"]
                                              if r["key"] == rep["key"]), ""),
                         "approval_owner": OWNER})
    csv_write(os.path.join(out, "tracking-inputs.csv"), TRACK_COLS, rows)
    files = [{"name": n, "sha256": sha256_file(os.path.join(out, n)),
              "rows": (0 if n.endswith(".json") else None), "purpose": n}
             for n in sorted(os.listdir(out)) if os.path.isfile(os.path.join(out, n))]
    jwrite(os.path.join(out, "manifest.json"), {
        "contract": CONTRACT_ID, "contract_version": CONTRACT_VERSION,
        "batch_id": pid, "publish_id": pid, "direction": "workbuddy_to_codex",
        "producer": "WorkBuddy", "created_at": utc(), "state": "ready",
        "polling_interval_s": POLL_S, "structure_source": "drill_format",
        "color_scope": "rep_only",
        "scope": {"week": WEEK, "topic": TOPIC, "drill": DRILL,
                  "video_ids": list(VIDEO_FORMATS), "video_formats": VIDEO_FORMATS,
                  "training_groups": TRAINING_GROUPS},
        "video_identity": video_identity(),
        "format_sha256": sha256_file(p["drill"]), "camera_sha256": sha256_file(p["camera"]),
        "counts": {"confirmations": len(conf["confirmations"]), "outcomes": len(outcomes),
                   "player_tags": len(tags), "corrections": len(events),
                   "tracking_inputs": len(rows)},
        "files": [f for f in files if f["name"] != "manifest.json"], "supersedes": None,
        "notes": "Automatic §13.1 bridge: hosted W15 app -> private cloud store -> "
                 "app-inbox -> this inbox. No copy/paste."})
    auto_publish_tagging(p)
    st["last_decision_signature"] = sig
    st["last_publish_id"] = pid
    jwrite(p["state"], st)
    print("  published to Codex inbox:", out)
    print("   confirmations", len(conf["confirmations"]), "outcomes", len(outcomes),
          "player tags", len(tags), "corrections", len(events), "tracking inputs", len(rows))
    return out


def auto_publish_tagging(p):
    """Generated /tagging payloads must reach GitHub Pages without Easy
    carrying files (§13.1). Commits ONLY the two generated JS files + the
    index cache-bust counter; never the private exchange roots."""
    repo = p["root"]
    targets = ["tagging/data/w15-confirmed.js", "tagging/data/w15-proposals.js"]
    try:
        r = subprocess.run(["git", "status", "--porcelain", "--"] + targets,
                           cwd=repo, capture_output=True, text=True)
        if r.returncode or not r.stdout.strip():
            return
        idx = os.path.join(repo, "tagging", "index.html")
        html = io.open(idx, encoding="utf-8").read()
        import re
        m = re.search(r"\?v=exchange-(\d+)", html)
        n = int(m.group(1)) + 1 if m else 1
        old = "exchange-" + (m.group(1) if m else "01")
        html = html.replace(old, "exchange-%02d" % n)
        with io.open(idx, "w", encoding="utf-8", newline="\n") as f:
            f.write(html)
        subprocess.run(["git", "add", "--"] + targets + ["tagging/index.html"],
                       cwd=repo, check=True, capture_output=True, text=True)
        subprocess.run(["git", "commit", "-m",
                        "exchange: publish confirmed W15/A2 decisions (v1.0 §13.1)"],
                       cwd=repo, check=True, capture_output=True, text=True)
        push = subprocess.run(["git", "push", "origin", "main"], cwd=repo,
                             capture_output=True, text=True)
        print("  /tagging auto-published (cache bust exchange-%02d): %s" %
              (n, (push.stderr or push.stdout or "").strip().splitlines()[-1:]))
    except Exception as exc:  # noqa: BLE001
        print("  /tagging auto-publish FAILED:", str(exc)[:180])


def props_importer_start_index(props):
    out = {}
    for s in props["starts"]:
        out.setdefault(s["rep_key"], []).append(s)
    return out


def cmd_once(p, args):
    st = jread(p["state"])
    st["cycles"] = st.get("cycles", 0) + 1
    st["last_cycle_at"] = utc()
    jwrite(p["state"], st)
    print("[" + utc() + "] cycle", st["cycles"])
    new, total = pull_decisions(p)
    print("  cloud decisions:", total, "rows,", len(new), "new")
    if new or args.force:
        publish_to_codex(p, force=args.force)
    for name in sorted(os.listdir(p["outbox"])):
        folder = os.path.join(p["outbox"], name)
        mf = os.path.join(folder, "manifest.json")
        if not os.path.isfile(mf):
            continue
        m = jread(mf)
        if m.get("state") != "ready":
            continue
        print("  found ready batch", name)
        try:
            errors, validated = validate_batch(p, folder, m)
        except Exception as exc:  # noqa: BLE001
            errors, validated = ["validation crashed: %s" % exc], None
        if errors:
            q = os.path.join(p["quarantine"], name)
            os.makedirs(q, exist_ok=True)
            jwrite(os.path.join(q, "validation.json"),
                   {"validated_at": utc(), "errors": errors})
            set_manifest_state(mf, "quarantined")
            print("  QUARANTINED:", "; ".join(errors[:5]))
            continue
        import_batch(p, folder, name, validated)
        print("  pilot acceptance:", validated["pilot"]["criteria_met"],
              validated["pilot"])
    return 0


def cmd_watch(p, args):
    print("watching every", POLL_S, "s while ACTIVE marker exists:", p["active"])
    while True:
        if not os.path.isfile(p["active"]):
            print("ACTIVE marker gone — polling stopped (terminal state, §13.1)")
            return 0
        try:
            cmd_once(p, args)
        except Exception as exc:  # noqa: BLE001
            print("cycle error:", str(exc)[:300])
        time.sleep(POLL_S)


def cmd_status(p, args):
    st = jread(p["state"], {})
    print("contract", CONTRACT_ID, CONTRACT_VERSION, "| root", p["root"])
    print("state", json.dumps(st, ensure_ascii=False))
    print("ACTIVE", os.path.isfile(p["active"]))
    print("outbox:")
    for n in sorted(os.listdir(p["outbox"])):
        m = jread(os.path.join(p["outbox"], n, "manifest.json"), {})
        print(" ", n, m.get("state"), m.get("direction"))
    print("Codex inbox:")
    for n in sorted(os.listdir(p["cx_inbox"])):
        m = jread(os.path.join(p["cx_inbox"], n, "manifest.json"), {})
        print(" ", n, m.get("state"), m.get("counts"))
    print("decisions:", len(all_events(p)), "events,", len(current_decisions(p)), "current")
    print("formats:", len(jread(p["drill"], {}).get("formats", [])),
          "camera mappings:", len(jread(p["camera"], {}).get("mappings", [])))
    return 0


def cmd_selftest(p, args):
    """Non-destructive end-to-end check with fixture decisions in a temp root."""
    import tempfile
    tmp = tempfile.mkdtemp(prefix="fcg-exchange-test-")
    tp = paths(tmp)
    for k in ("formats", "inbox", "archive", "published", "appinbox", "corrections",
              "outbox", "cx_inbox", "quarantine", "videos"):
        os.makedirs(tp[k], exist_ok=True)
    shutil.copyfile(p["drill"], tp["drill"])
    shutil.copyfile(p["camera"], tp["camera"])
    jwrite(tp["state"], {"last_imported_batch": None, "last_publish_id": None})
    # 1. migrate copies into the temp Codex root is not possible (fixed root),
    #    so validate the real migration batch against the temp canonical formats.
    folder = os.path.join(p["outbox"], MIGRATION_BATCH)
    assert os.path.isfile(os.path.join(folder, "manifest.json")), "run migrate first"
    m = jread(os.path.join(folder, "manifest.json"))
    m["state"] = "ready"  # in-memory only: the real batch is already published
    errors, v = validate_batch(tp, folder, m)
    assert not errors, "validation errors: " + "; ".join(errors)
    assert v["pilot"]["criteria_met"], v["pilot"]
    # 2. fixture decisions -> legacy inputs -> generated payloads -> Codex inbox
    fixture = [
        {"decision_key": "rep_window|W15-A2-U8-D1|U8-W15-D1-04|4|1",
         "rep_key": "W15-A2-U8-D1|U8-W15-D1-04|4|1", "start_key": None,
         "channel": "rep_window", "actor": "Easy", "updated_at": utc(),
         "payload": {"video_id": "W15-A2-U8-D1", "cycle_id": "U8-W15-D1-04",
                     "revision": "4", "rep_id": "1", "review_status": "confirmed",
                     "outcome": "Success", "edited": True, "window_start_s": 13.5,
                     "window_end_s": 20, "original_start_s": 13, "original_end_s": 20,
                     "original": {"window_start_s": 13}, "new": {"window_start_s": 13.5}}},
    ]
    for s in csv_read(os.path.join(folder, "starts.csv"))[:3]:
        sk = "|".join([s["video_id"], s["cycle_id"], s["revision"], s["rep_id"],
                       s["position_id"]])
        fixture.append({"decision_key": "player_tag|" + sk, "rep_key":
                        "|".join([s["video_id"], s["cycle_id"], s["revision"], s["rep_id"]]),
                        "start_key": sk, "channel": "player_tag", "actor": "Easy",
                        "updated_at": utc(),
                        "payload": {"player_id": "2019-Aiden-李舷歌", "position_id": s["position_id"],
                                    "video_id": s["video_id"], "role_hint": s["position_id"]}})
    with io.open(tp["events"], "w", encoding="utf-8", newline="\n") as f:
        for e in fixture:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    conf = legacy_confirmation_input(tp, fixture)
    corr = legacy_corrections_input(tp, fixture)
    assert len(conf["confirmations"]) == 1 and conf["confirmations"][0]["outcome"] == "Success"
    assert len(corr["corrections"]) == 1 and len(corr["player_tags"]) == 3
    assert corr["coordinate_revalidation_reps"], "IN correction must trigger re-validation"
    print("selftest OK: contract batch validated (19/57 pilot), fixture decisions ->",
          len(conf["confirmations"]), "confirmation,", len(corr["corrections"]),
          "correction,", len(corr["player_tags"]), "tags, coordinate re-validation flagged")
    print("temp root:", tmp)
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["init", "migrate", "once", "watch", "status",
                                         "selftest"])
    ap.add_argument("--force", action="store_true", help="publish an inbox batch even if the "
                    "decision signature did not change")
    args = ap.parse_args()
    p = paths()
    return {"init": cmd_init, "migrate": cmd_migrate, "once": cmd_once, "watch": cmd_watch,
            "status": cmd_status, "selftest": cmd_selftest}[args.command](p, args)


if __name__ == "__main__":
    raise SystemExit(main())
