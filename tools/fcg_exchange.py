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

# §9.4: scope comes from the config release, never from code literals.
with io.open(os.path.join(HERE, "data", "exchange-scope.json"), encoding="utf-8") as _f:
    SCOPE = json.load(_f)

CODEX_ROOT = SCOPE["codex_root"]
LEGACY_SRC = os.path.join(CODEX_ROOT, "2026-12-11", "can", "outputs", "WorkBuddy-W15-times")
CONTRACT_ID = SCOPE["contract_id"]
# Legacy D1 operations keep their original contract version; the active
# v1.1 scope lives in SCOPE["contract_version"] for the config-driven path.
CONTRACT_VERSION = SCOPE["legacy_contract_version"]
OWNER = SCOPE["owner"]
WEEK, TOPIC, DRILL = SCOPE["week"], SCOPE["topic"], SCOPE["drill"]
# W3: criteria_version comes from the approved config release, not from a
# literal in the daemon (v1.1 §1.6.11 / §2.4).
CRITERIA_VERSION = SCOPE["criteria_version"]
POLL_S = SCOPE["polling_interval_s"]
MIGRATION_BATCH = SCOPE["migration_batch"]
VIDEO_FORMATS = SCOPE["legacy_video_formats"]
TRAINING_GROUPS = SCOPE["legacy_training_groups"]
CLOUD = SCOPE["cloud"]
POSITIONS = dict((k, tuple(v)) for k, v in SCOPE["positions"].items())
POS_BY_ROLE = {v[0]: k for k, v in POSITIONS.items()}
ROLE_LABEL = {k: v[1] for k, v in POSITIONS.items()}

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
              "rep_color", "review_status", "confirmed_by", "confirmed_at", "approval_owner",
              # v1.2 §4.2/§10.1: additive only. `key` stays the full start_key;
              # the two canonical columns are appended, never inserted.
              "rep_key", "start_key"]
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
    """WorkBuddy-owned registries. Animation geometry is NOT invented: the legacy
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
                          "note": SCOPE["animation_note"]},
            "position_count": len(POSITIONS),
            "positions": [{"position_id": pid, "animation_symbol": v[2],
                           "role_label": v[1], "nominal_start_animation": None,
                           "anchor": "shirt_center"}
                          for pid, v in POSITIONS.items()],
            "tolerance_norm": None,
        })
    drill = {"contract": CONTRACT_ID, "generated_at": utc(), "producer": "WorkBuddy",
             "channel": "drill_formats", "approval_owner": OWNER, "format_count": SCOPE["format_count"],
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
                "format_count": SCOPE["format_count"], "color_scope": "rep_only"}
    jwrite(p["contract"], contract)
    if not os.path.isfile(p["state"]):
        jwrite(p["state"], {"last_imported_batch": None, "last_publish_id": None,
                            "last_cloud_cursor": None, "cycles": 0})
    with io.open(p["active"], "w", encoding="utf-8") as f:
        f.write(SCOPE["active_text"] % utc())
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
    # v1.2 step (b): a batch is validated against the registry copies PINNED IN
    # THAT BATCH, not against WB_ROOT/exchange/formats/*.json. The local
    # registries are a later, superset config release (cfg-20261213T013823Z-2:
    # 4 formats/mappings) while the D1 pilot batch pins the original 2. Those
    # hashes legitimately differ; comparing them here quarantined valid batches.
    # files[] below still checks every batch file byte-for-byte.
    batch_drill = sha256_file(os.path.join(folder, "drill_formats.json"))
    batch_camera = sha256_file(os.path.join(folder, "camera_mappings.json"))
    check(manifest.get("format_sha256") == batch_drill, "format_sha256 mismatch")
    check(manifest.get("camera_sha256") == batch_camera, "camera_sha256 mismatch")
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
              "position set mismatch (%d expected): %s" % (pc, k))
    check(set(by_rep) == set(idx), "reps without starts")
    # Pilot acceptance criteria, NOT a general validator invariant (§12/§14).
    pilot = {"rep_windows": len(times), "starting_positions": len(starts),
             "expected": {"rep_windows": SCOPE["pilot_reps"], "starting_positions": SCOPE["pilot_starts"]},
             "criteria_met": len(times) == SCOPE["pilot_reps"] and len(starts) == SCOPE["pilot_starts"]}
    # Informational only: shows which config release the local registries are
    # on when they differ from the pinned pilot batch (see config-changelog).
    local_config_drift = {
        "pinned_format_sha256": batch_drill, "pinned_camera_sha256": batch_camera,
        "local_format_sha256": sha256_file(p["drill"]),
        "local_camera_sha256": sha256_file(p["camera"]),
        "local_config_version": jread(os.path.join(p["ex"], "contract.json"), {}).get(
            "config_version", ""),
    } if os.path.isfile(p["drill"]) and os.path.isfile(p["camera"]) else None
    return e, {"times": times, "starts": starts, "predictions": preds,
               "pilot": pilot, "manifest": manifest,
               "config_drift": local_config_drift}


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
                  "updated_at": r.get("updated_at"), "payload": payload,
                  # v1.2 §3.2/§4.2: approval chain is explicit in the append-only
                  # log, not reconstructed from a lone tag_status value.
                  "link_revision": payload.get("link_revision"),
                  "link_approved_by": payload.get("link_approved_by", ""),
                  "link_approved_at": payload.get("link_approved_at", ""),
                  "link_action": payload.get("action", ""),
                  "link_target": payload.get("target", "")}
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


def payload_of(d):
    """Cloud jsonb rows and append-only events both carry a dict payload."""
    x = d.get("payload") or {}
    if isinstance(x, str):
        try:
            x = json.loads(x)
        except Exception:
            x = {}
    return x


def link_approval_index(decisions):
    """v1.2 §3.2: the ONLY source of tag_status=confirmed is a separate
    approval event (target=player_tag, approved_by=Easy). One row per
    start_key survives current_decisions(), so reopen/reject replaces it."""
    idx = {}
    for d in decisions:
        if d.get("channel") != "link_approval":
            continue
        x = payload_of(d)
        if x.get("target") != "player_tag":
            continue
        sk = d.get("start_key")
        if not sk:
            continue
        idx[sk] = {"action": x.get("action") or "approve",
                   "link_revision": x.get("link_revision"),
                   "approved_by": x.get("approved_by") or "",
                   "approved_at": x.get("approved_at") or d.get("updated_at") or ""}
    return idx


def link_status_for(d, approvals):
    """Fail-closed. A tag row alone never confirms a link; revision must match
    the approval event exactly (§7.4 revision pinning)."""
    x = payload_of(d)
    a = approvals.get(d.get("start_key"))
    rev = str(x.get("link_revision"))
    confirmed = bool(a and a["action"] == "approve" and a["approved_by"] == OWNER
                     and str(a["link_revision"]) == rev and a["approved_at"])
    if confirmed:
        return "confirmed", a
    if a and a["action"] == "reject" and str(a["link_revision"]) == rev:
        return "rejected", None
    return "proposed", None


def duplicate_player_keys(tags):
    """§3.3: a player_key occurs at most once per rep_key."""
    seen, dups = set(), []
    for t in tags:
        pk = t.get("player_key")
        if not pk:
            continue
        k = (t.get("rep_key"), pk)
        if k in seen:
            dups.append(k)
        seen.add(k)
    return sorted(set(dups))


def link_preflight(decisions, props, mapping):
    """v1.2 §3.2/§3.4: hard invariants, checked BEFORE any inbox file exists.
    A player_id must resolve in the private mapping and belong to the allowed
    training group (the generated roster already includes FE+PAR), and a
    confirmed link must have a separate Easy approval event."""
    allowed = {}
    for v in props.get("videos", []):
        allowed[v.get("video_id")] = {q.get("id") for q in v.get("roster", [])}
    approvals = link_approval_index(decisions)
    errors = []
    for d in decisions:
        if d.get("channel") != "player_tag":
            continue
        x = payload_of(d)
        pid = x.get("player_id")
        sk = d.get("start_key") or ""
        if not pid:
            continue
        if pid not in mapping:
            errors.append("unresolved_player_key:" + sk)
            continue
        vid = x.get("video_id")
        if vid in allowed and pid not in allowed[vid]:
            errors.append("player_not_in_allowed_group:" + sk)
        status, ap = link_status_for(d, approvals)
        if status == "confirmed" and not (ap and ap["approved_by"] == OWNER):
            errors.append("confirmed_without_Easy_approval:" + sk)
    return errors


def publication_gate_violations(tags):
    """§7.2: tag_status=confirmed is only legal with an explicit Easy approval.
    Called on the resolved player_tags set before anything is published."""
    return [t["start_key"] for t in tags
            if t.get("tag_status") == "confirmed" and
            (t.get("link_approved_by") != OWNER or not t.get("link_approved_at"))]


def tracking_player_key_gate(rows, tags):
    """§7.2/§7.3: tracking rows may only carry a player_key backed by a
    confirmed, Easy-approved link. Rows with an empty player_key are the 57
    structural geometry inputs (besluit 11.3) and are always allowed."""
    confirmed = {t["start_key"]: t.get("player_key") for t in tags
                 if t.get("tag_status") == "confirmed" and
                 t.get("link_approved_by") == OWNER and t.get("link_approved_at")}
    return [r.get("start_key") for r in rows if r.get("player_key") and
            confirmed.get(r.get("start_key")) != r["player_key"]]


def legacy_confirmation_input(p, decisions):
    rows = []
    for d in decisions:
        if d["channel"] != "rep_window":
            continue
        x = d["payload"]
        if x.get("review_status") != "confirmed":
            continue
        rows.append({"key": d["rep_key"], "rep_key": d["rep_key"],
                     "start_key": "", "start_keys": [],
                     "video_id": x.get("video_id"),
                     "cycle_id": x.get("cycle_id"), "revision": x.get("revision"),
                     "rep_id": x.get("rep_id"), "confirmed_by": OWNER,
                     "confirmed_at": x.get("confirmed_at") or d["updated_at"],
                     "review_status": "confirmed", "outcome": x.get("outcome", "")})
    return {"source": "hosted W15 app private cloud store · fcg_rep_decisions",
            "channel": "automatic exchange (§13.1)", "approval_owner": OWNER,
            "key_semantics": "rep_key (key is the deprecated read-alias)",
            "exported_at": utc(), "confirmations": rows}


def materialize_confirmations(conf, props):
    """v1.2 §4.2 / W4: rep-level confirmations carry their own window times,
    rep_key and the start_keys they cover. Additive: `key` stays the alias and
    no decision, outcome or approval is rewritten."""
    by_rep = {r.get("key") or r.get("rep_key"): r for r in props["reps"]}
    starts = {}
    for s in props["starts"]:
        rk = s.get("rep_key") or str(s.get("key", "")).rsplit("|", 1)[0]
        sk = s.get("start_key") or (rk + "|" + str(s.get("position_id", "")))
        starts.setdefault(rk, []).append(sk)
    out = {"source": conf["source"], "channel": conf["channel"],
           "approval_owner": conf["approval_owner"],
           "key_semantics": "rep_key (key is the deprecated read-alias)",
           "exported_at": conf["exported_at"], "confirmations": []}
    for r in conf["confirmations"]:
        rk = r["key"]
        p = by_rep.get(rk, {})
        row = dict(r)
        row["rep_key"] = rk
        row["start_key"] = ""   # rep-level row: one rep has position_count starts
        row["start_keys"] = sorted(starts.get(rk, []))
        for f in ("window_start_s", "window_end_s", "verified_release_s",
                  "truncated", "time_base", "fcg_video_id", "clip_file"):
            row.setdefault(f, p.get(f, "" if f != "verified_release_s" else None))
        out["confirmations"].append(row)
    return out


def correction_window_values(x):
    """W1: append-only training data must record BOTH window bounds in
    old_value/new_value. The 20 -> 21 s correction of U8 rep 1 was previously
    lost because only window_start_s was emitted."""
    old = {"window_start_s": x.get("original_start_s", x.get("window_start_s")),
           "window_end_s": x.get("original_end_s", x.get("window_end_s"))}
    new = {"window_start_s": x.get("window_start_s"),
           "window_end_s": x.get("window_end_s")}
    return old, new


def camera_mapping_index(p):
    """W2: camera_mapping_id comes from the config release, never a literal."""
    idx = {}
    for m in jread(p["camera"], {}).get("mappings", []):
        idx.setdefault(m.get("video_id"), m.get("camera_mapping_id", ""))
    return idx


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
            tags.append({"key": d["start_key"], "start_key": d["start_key"],
                         "rep_key": k, "player_id": x["player_id"],
                         "tagged_by": d["actor"], "tagged_at": d["updated_at"],
                         "role_hint": x.get("role_hint", ""),
                         "tag_status": x.get("tag_status") or "proposed",
                         "link_revision": x.get("link_revision"),
                         "link_approved_by": x.get("link_approved_by", ""),
                         "link_approved_at": x.get("link_approved_at", "")})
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
    # v1.2 §3.4 / §7.2: link preflight BEFORE any inbox file is created.
    props_pre = proposals_importer.read_js_object(os.path.join(
        p["root"], "tagging", "data", "w15-proposals.js"), "window.FCG_W15_PROPOSALS")
    pre = link_preflight(decisions, props_pre,
                         jread(p["roster"], {"players": {}})["players"])
    if pre:
        st["quarantined"] = {"reason": "v12_link_preflight", "errors": pre}
        jwrite(p["state"], st)
        print("  QUARANTINED: v1.2 link preflight:", pre[:5])
        return None
    st.pop("quarantined", None)
    # §3.3/§3.4.5 fail-closed pre-check, BEFORE any inbox file is created.
    # A duplicate player within one rep quarantines the whole publish: the
    # append-only log keeps the decisions, last-good state stays live.
    cand = [{"rep_key": d.get("rep_key"),
             "player_key": (payload_of(d).get("player_id") or "")}
            for d in decisions if d.get("channel") == "player_tag"
            and payload_of(d).get("player_id")]
    dups = duplicate_player_keys(cand)
    if dups:
        st["quarantined"] = {"reason": "duplicate_player_key_per_rep", "keys": dups}
        jwrite(p["state"], st)
        print("  QUARANTINED: duplicate player within one rep:", dups)
        return None
    st.pop("quarantined", None)
    conf = legacy_confirmation_input(p, decisions)
    corr = legacy_corrections_input(p, decisions)
    jwrite(os.path.join(p["root"], "tools", "data", "w15-rep-confirmations.json"), conf)
    jwrite(os.path.join(p["root"], "tools", "data", "w15-rep-time-corrections.json"), corr)
    imported = st.get("last_imported_batch")
    batch_dir = os.path.join(p["inbox"], imported) if imported else os.path.join(
        p["outbox"], MIGRATION_BATCH)
    regenerate_payloads(p, batch_dir)
    props = proposals_importer.read_js_object(os.path.join(
        p["root"], "tagging", "data", "w15-proposals.js"), "window.FCG_W15_PROPOSALS")
    # v1.2 §4.2 / W4: the Codex-facing confirmations carry rep_key, the
    # start_keys they cover and their own window times (no reconstruction from
    # tracking-inputs.csv needed any more).
    conf_out = materialize_confirmations(conf, props)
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
                key_semantics="rep_key (key is the deprecated read-alias)",
                confirmations=conf_out["confirmations"],
                keys=[r["key"] for r in conf_out["confirmations"]],
                counts={"confirmed": len(conf_out["confirmations"]),
                        "proposed_hidden": SCOPE["pilot_reps"] - len(conf_out["confirmations"])}))
    outcomes = []
    for d in decisions:
        x = d["payload"]
        if d["channel"] == "rep_window" and x.get("outcome"):
            outcomes.append({"key": d["rep_key"], "rep_key": d["rep_key"],
                             "start_key": "", "start_keys": sorted(
                                 s["start_key"] for s in props["starts"]
                                 if s.get("rep_key") == d["rep_key"]),
                             "outcome": x["outcome"],
                             "assessed_by": d["actor"], "assessed_at": d["updated_at"],
                             "criteria_version": CRITERIA_VERSION, "approved_by": OWNER,
                             "approved_at": d["updated_at"], "assessment_status": "approved"})
    jwrite(os.path.join(out, "outcomes.json"),
           dict(envelope("outcomes", pid), criteria_version=CRITERIA_VERSION,
                key_semantics="rep_key (key is the deprecated read-alias)",
                outcomes=outcomes))
    mapping = jread(p["roster"], {"players": {}})["players"]
    approvals = link_approval_index(decisions)
    tags = []
    for d in decisions:
        x = payload_of(d)
        if d["channel"] == "player_tag" and x.get("player_id"):
            pk = mapping.get(x["player_id"])
            if not pk:
                print("  WARNING: no player_key for", d["start_key"])
                continue
            status, approval = link_status_for(d, approvals)
            if status == "rejected":
                # Rejected links stay in the append-only audit log, never in
                # the published tag set (§3.2 / §7.4).
                continue
            tags.append({"key": d["start_key"], "start_key": d["start_key"],
                         "rep_key": d["rep_key"],
                         "position_id": x.get("position_id"),
                         "drill_format_id": VIDEO_FORMATS.get(x.get("video_id", ""), ""),
                         "player_key": pk, "tagged_by": d["actor"],
                         "tagged_at": d["updated_at"],
                         "link_revision": x.get("link_revision"),
                         "tag_status": status,
                         "link_approved_by": approval["approved_by"] if approval else "",
                         "link_approved_at": approval["approved_at"] if approval else "",
                         "approved_by": approval["approved_by"] if approval else "",
                         "approved_at": approval["approved_at"] if approval else ""})
    # Defence in depth after private-id -> player_key resolution (§3.3).
    dups = duplicate_player_keys(tags)
    if dups:
        st["quarantined"] = {"reason": "duplicate_player_key_per_rep", "keys": dups}
        jwrite(p["state"], st)
        print("  QUARANTINED: duplicate player_key within one rep:", dups)
        return None
    # §7.2: a confirmed link without an explicit Easy approval is a structure
    # error. Quarantine and delete the not-yet-ready publish folder entirely.
    gate_bad = publication_gate_violations(tags)
    if gate_bad:
        shutil.rmtree(out, ignore_errors=True)
        st["quarantined"] = {"reason": "v12_publication_gate", "keys": gate_bad}
        jwrite(p["state"], st)
        print("  QUARANTINED: confirmed link without Easy approval:", gate_bad[:5])
        return None
    jwrite(os.path.join(out, "player_tags.json"),
           dict(envelope("player_tags", pid), player_tags=tags))
    events = []
    for d in decisions:
        x = payload_of(d)
        # Approval events stay in the private decision log + player_tags.json,
        # never in corrections.jsonl (Codex consumes that as correction data).
        fld = {"rep_window": "window", "player_tag": "player_key",
               "start_position": "x_norm,y_norm", "assessment": "outcome"}.get(d["channel"])
        if not fld:
            continue
        # Exchange files are PII-free: never emit the name-bearing player_id
        # that the private cloud store uses (§11.7).
        new_value = x.get("new", x)
        old_value = x.get("original")
        if d["channel"] == "player_tag":
            new_value = {"player_key": mapping.get((x.get("new") or x).get("player_id", ""), ""),
                         "tag_status": x.get("tag_status") or "proposed",
                         "link_revision": x.get("link_revision")}
        elif d["channel"] == "start_position":
            new_value = {k: x.get(k) for k in ("x_norm", "y_norm", "position_source")}
        elif d["channel"] == "rep_window":
            # W1: both bounds in old_value AND new_value, so the U8 rep 1
            # 20 -> 21 s correction survives in the append-only training data.
            old_value, new_value = correction_window_values(x)
        ev = {"correction_id": d["decision_key"], "target": d["channel"],
              "key": d["start_key"] or d["rep_key"], "field": fld,
              "rep_key": d.get("rep_key"), "start_key": d.get("start_key"),
              "old_value": old_value, "new_value": new_value,
              "link_revision": x.get("link_revision"),
              "link_approved_by": x.get("link_approved_by", ""),
              "link_approved_at": x.get("link_approved_at", ""),
              "actor": d["actor"], "actor_role": "Easy" if d["actor"] == OWNER else "coach",
              "at": d["updated_at"], "source_batch_id": imported,
              "reason": "human decision in the hosted W15 app"}
        if d["channel"] == "rep_window":
            ev["window_start_s"] = x.get("window_start_s")
            ev["window_end_s"] = x.get("window_end_s")
            ev["original_start_s"] = x.get("original_start_s")
            ev["original_end_s"] = x.get("original_end_s")
        events.append(ev)
    with io.open(os.path.join(out, "corrections.jsonl"), "w", encoding="utf-8", newline="\n") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False, default=str) + "\n")
    # tracking-inputs.csv: CONFIRMED ONLY (§4.8)
    confirmed = {r["key"] for r in conf["confirmations"]}
    starts = (props_importer_start_index(props))
    rows = []
    ident_by_video = {v["video_id"]: v for v in video_identity()}
    cam_idx = camera_mapping_index(p)  # W2, config-derived
    # §7.2/§7.3: only a confirmed, separately approved link may put a
    # player_key on an individual tracking row. Proposed links leave all 57
    # geometry rows anonymous, exactly as the current live exchange.
    pos_by_key = {t["key"]: t for t in tags if t.get("tag_status") == "confirmed"}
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
                         "camera_mapping_id": cam_idx.get(v["video_id"], ""),
                         "position_id": s.get("position_id", s["track_id"]),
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
                         "approval_owner": OWNER,
                         # §4.2 dual-write: key remains the full start_key,
                         # the canonical columns are explicit and additive.
                         "rep_key": rep["key"], "start_key": sk})
    # §7.2 revalidation at export: no player_key on a tracking row unless a
    # confirmed, Easy-approved link backs it. Empty player_key rows are the 57
    # structural geometry inputs (besluit 11.3).
    gate_rows = tracking_player_key_gate(rows, tags)
    if gate_rows:
        shutil.rmtree(out, ignore_errors=True)
        st["quarantined"] = {"reason": "v12_tracking_publication_gate", "keys": gate_rows}
        jwrite(p["state"], st)
        print("  QUARANTINED: unapproved player_key on tracking rows:", gate_rows[:5])
        return None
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
        # §4.2: tracking-inputs.csv.key is the FULL start_key. Never append P1
        # a second time (Codex LEESMIJ §15-16).
        "key_semantics": "start_key",
        "config_version": SCOPE.get("config_version", ""),
        "criteria_version": CRITERIA_VERSION,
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
    # W6: a config-derivation change must not leave a clean clone without the
    # generated scope config (FE+PAR roster + active Assess matrix).
    targets = ["tagging/data/w15-confirmed.js", "tagging/data/w15-proposals.js",
               "tagging/data/scope-config.js"]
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
        if push.returncode:
            # The 502 CONNECT proxy failure seen on 2026-12-13 is a transport
            # problem, not a publish failure. Retry with an explicit empty
            # proxy before giving up; REST remains the manual last resort.
            push = subprocess.run(["git", "-c", "http.proxy=", "-c", "https.proxy=",
                                   "push", "origin", "main"], cwd=repo,
                                  capture_output=True, text=True)
            if push.returncode:
                print("  /tagging commit is LOCAL ONLY (both pushes failed):",
                      (push.stderr or push.stdout or "").strip().splitlines()[-1:])
        print("  /tagging auto-published (cache bust exchange-%02d, push rc %d): %s" %
              (n, push.returncode,
               (push.stderr or push.stdout or "").strip().splitlines()[-1:]))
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


def check_legacy_mode(p):
    """§10.2/§4.4: --legacy proves A-R is byte-identical and aliases survive."""
    js = r"""
const C = require('./tagging/assets/core.js');
const assert = require('assert');
assert.strictEqual(C.LEGACY_EVENT_HEADERS.length, 18, 'A-R must stay 18 columns');
assert.strictEqual(C.EVENT_HEADERS.length, 24, 'S-X must be additive only');
const ev = {event_id:'E1',video_id:'v',player_id:'p',player_display:'n',player_known:true,
  t_start:1,t_end:2,source_start:'',source_end:'',source_segment:'',observations:{},
  comment:'',reviewer:'',confirmation:'',created_at:'',updated_at:'',
  rep_key:'rk',start_key:'sk',player_key:'pk',focus_id:'f',link_revision:1,
  assessment_status:'approved'};
const legacy = C.toCsv([ev]);
const v12 = C.toCsvV12([ev]);
assert.strictEqual(legacy.split('\r\n')[0].split(',').length, 18);
assert.strictEqual(v12.split('\r\n')[0].split(',').length, 24);
assert.ok(v12.startsWith(legacy.split('\r\n')[0]), 'S-X must append, never reorder');
assert.strictEqual(C.ratingId({start_key:'sk',focus_id:'f',link_revision:1}), 'sk||f||1');
const up = C.upsertRatings([], ev);
assert.strictEqual(up.rows.length, 1);
assert.strictEqual(C.upsertRatings(up.rows, ev).rows.length, 1, 'idempotent save');
console.log('legacy 18 cols / v12 24 cols / aliases / ratingId OK');
"""
    r = subprocess.run(["node", "-e", js], cwd=p["root"], capture_output=True, text=True)
    assert r.returncode == 0, "--legacy JS check failed: " + (r.stdout + r.stderr)[-800:]
    for f in ("import_w15_proposals.py", "import_w15_confirmations.py"):
        s = io.open(os.path.join(HERE, f), encoding="utf-8").read()
        assert '"key"' in s and '"rep_key"' in s, f + " lost a dual-read alias"
    assert "key" in TRACK_COLS and "rep_key" in TRACK_COLS and "start_key" in TRACK_COLS
    print("  --legacy: A-R byte-identical, key/rep_key/start_key dual-read OK")


def check_no_hardcoded_scope(p):
    """§1.6 / W3 / §10.7: --no-hardcoded-scope proves scope comes from config."""
    scope = jread(os.path.join(HERE, "data", "exchange-scope.json"))
    assert len(scope["position_ids"]) == scope["position_count"], "positionCount drift"
    assert scope["roster_group_additions"] == {"FE": ["PAR"]}, "FE+PAR lost"
    assert scope["criteria_version"] and scope["assess_config_version"]
    assert scope["assess_by_age_phase"]["U8"]["D1"], "active Assess matrix missing"
    assert len(scope["assess_by_age_phase"]["U8"]["D1"]) == 3
    assert len(scope["assess_by_age_phase"]["U8"]["ACT"]) == 2
    assert len(scope["week_focus_ids"]) == 8, "weekFocusIds must cover all 8 ages"
    assert all(len(v) == 4 for v in scope["week_focus_ids"].values()), \
        "each age must have the four week focus ids from config"
    banned = ["positionCount: 3", "position_count = 3", '["P1","P2","P3"]',
              "assessByAgePhase = {", "rosterGroupAdditions = {"]
    consumers = [
        os.path.join(HERE, "build_scope_config.py"),
        os.path.join(HERE, "build_assess_focus_config.py"),
        os.path.join(HERE, "import_w15_proposals.py"),
        os.path.join(p["root"], "tagging", "assets", "v12-workspace.js"),
    ]
    for f in consumers:
        s = io.open(f, encoding="utf-8").read()
        for b in banned:
            assert b not in s, "hardcoded scope literal %r in %s" % (b, os.path.basename(f))
    gen = io.open(os.path.join(HERE, "build_scope_config.py"), encoding="utf-8").read()
    assert "assess_focus_config" in gen, "config release pointer lost"
    cells = io.open(os.path.join(HERE, "build_cell_rosters.py"), encoding="utf-8").read()
    assert "roster_group_additions" in cells, "FE+PAR not config-driven"
    print("  --no-hardcoded-scope: 8 ages / 4 phases / U8 D1=3 ACT=2, "
          "positionIds, FE+PAR, criteriaVersion all from config")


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
    fx = SCOPE["selftest_fixture"]
    fixture = [
        {"decision_key": fx["decision_key"],
         "rep_key": fx["rep_key"], "start_key": None,
         "channel": "rep_window", "actor": OWNER, "updated_at": utc(),
         "payload": {"video_id": fx["video_id"], "cycle_id": fx["cycle_id"],
                     "revision": fx["revision"], "rep_id": fx["rep_id"], "review_status": "confirmed",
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
    # v1.2 §3.1/§3.2/§3.3 (step a): separated approval + dedupe, fail-closed.
    tag_rows = [e for e in fixture if e["channel"] == "player_tag"]
    for e in tag_rows:
        e["payload"]["tag_status"] = "proposed"
        e["payload"]["link_revision"] = 1
    none_idx = link_approval_index(fixture)
    assert not none_idx and all(link_status_for(e, none_idx)[0] == "proposed"
                                for e in tag_rows), "tag row alone must never confirm"
    sk0 = tag_rows[0]["start_key"]
    def approval(by, rev):
        return [{"decision_key": "link_approval|" + sk0, "rep_key": tag_rows[0]["rep_key"],
                 "start_key": sk0, "channel": "link_approval", "actor": by,
                 "updated_at": utc(),
                 "payload": {"target": "player_tag", "action": "approve",
                             "link_revision": rev, "approved_by": by, "approved_at": utc()}}]
    assert link_status_for(tag_rows[0], link_approval_index(fixture + approval("Rash", 1)))[0] \
        == "proposed", "only Easy may approve"
    st1, ap1 = link_status_for(tag_rows[0], link_approval_index(fixture + approval(OWNER, 1)))
    assert st1 == "confirmed" and ap1["approved_by"] == OWNER
    assert link_status_for(tag_rows[1], link_approval_index(fixture + approval(OWNER, 1)))[0] \
        == "proposed", "approval is per explicitly selected link"
    assert link_status_for(tag_rows[0], link_approval_index(fixture + approval(OWNER, 2)))[0] \
        == "proposed", "revision mismatch must fail closed"
    assert not duplicate_player_keys([{"rep_key": "r1", "player_key": "pk1"},
                                      {"rep_key": "r1", "player_key": "pk2"}])
    assert duplicate_player_keys([{"rep_key": "r1", "player_key": "pk1"},
                                  {"rep_key": "r1", "player_key": "pk1"}]) == [("r1", "pk1")]
    assert not duplicate_player_keys([{"rep_key": "r1", "player_key": "pk1"},
                                      {"rep_key": "r2", "player_key": "pk1"}])
    # v1.2 step (b): W1 full window bounds in append-only corrections, W4
    # rep-level materialization, W2 config-derived camera id, §4.2 dual-write.
    w_old, w_new = correction_window_values({
        "window_start_s": 13, "window_end_s": 21,
        "original_start_s": 13, "original_end_s": 20})
    assert w_old == {"window_start_s": 13, "window_end_s": 20}, "W1: old end lost"
    assert w_new == {"window_start_s": 13, "window_end_s": 21}, "W1: new end lost"
    fx_rk = fx["rep_key"]
    props_fx = {"reps": [{"key": fx_rk, "window_start_s": 13, "window_end_s": 21,
                          "verified_release_s": "", "truncated": False,
                          "time_base": "source_start_seconds"}],
                "starts": [{"rep_key": fx_rk, "start_key": fx_rk + "|P1", "position_id": "P1"},
                           {"rep_key": fx_rk, "start_key": fx_rk + "|P2", "position_id": "P2"},
                           {"rep_key": fx_rk, "start_key": fx_rk + "|P3", "position_id": "P3"}]}
    mc = materialize_confirmations(conf, props_fx)
    row = mc["confirmations"][0]
    assert row["rep_key"] == fx_rk and row["key"] == fx_rk, "§4.2 rep_key missing"
    assert row["window_start_s"] == 13 and row["window_end_s"] == 21, "W4: window times missing"
    assert len(row["start_keys"]) == 3, "W4: start_keys not materialized"
    assert "rep_key" in TRACK_COLS and "start_key" in TRACK_COLS, "§4.2 dual-write missing"
    assert camera_mapping_index(tp), "W2: camera mapping index must come from config"
    # v1.2 step (d): the daemon-side §7.2 publication gate is fail-closed.
    fixture_tags = [
        {"start_key": "rk|P1", "player_key": "pk1", "tag_status": "confirmed",
         "link_approved_by": OWNER, "link_approved_at": "2026-12-13T00:00:00Z"},
        {"start_key": "rk|P2", "player_key": "pk2", "tag_status": "proposed",
         "link_approved_by": "", "link_approved_at": ""},
    ]
    assert publication_gate_violations(fixture_tags) == []
    assert publication_gate_violations([dict(fixture_tags[0], link_approved_by="coach")]) == ["rk|P1"]
    assert tracking_player_key_gate([{"start_key": "rk|P1", "player_key": "pk1"},
                                     {"start_key": "rk|P2", "player_key": ""}], fixture_tags) == []
    assert tracking_player_key_gate([{"start_key": "rk|P2", "player_key": "pk2"}],
                                    fixture_tags) == ["rk|P2"]
    assert not link_preflight([], {"videos": []}, {}), "empty decisions must pass preflight"
    print("selftest OK: v1.2 step (d) — publication gate / tracking player_key gate")
    # Step (e) selftest modes. Also run both when neither flag is given so a
    # plain `selftest` can never silently skip them.
    check_legacy_mode(p)
    check_no_hardcoded_scope(p)
    print("selftest OK: contract batch validated (19/57 pilot), fixture decisions ->",
          len(conf["confirmations"]), "confirmation,", len(corr["corrections"]),
          "correction,", len(corr["player_tags"]), "tags, coordinate re-validation flagged")
    print("selftest OK: v1.2 step (a) — no auto-confirm, Easy-only per-link approval, "
          "revision pinning, dedupe per rep")
    print("selftest OK: v1.2 step (b) — W1 window bounds, W2 camera mapping id, "
          "W4 confirmations materialized, §4.2 rep_key/start_key dual-write")
    print("temp root:", tmp)
    shutil.rmtree(tmp, ignore_errors=True)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["init", "migrate", "once", "watch", "status",
                                         "selftest"])
    ap.add_argument("--force", action="store_true", help="publish an inbox batch even if the "
                    "decision signature did not change")
    ap.add_argument("--legacy", action="store_true",
                    help="selftest: A-R byte-identical, key/rep_key/start_key dual-read")
    ap.add_argument("--no-hardcoded-scope", dest="no_hardcoded_scope", action="store_true",
                    help="selftest: active Assess matrix, positionIds, FE+PAR and "
                         "criteriaVersion come from config, never literals")
    args = ap.parse_args()
    p = paths()
    return {"init": cmd_init, "migrate": cmd_migrate, "once": cmd_once, "watch": cmd_watch,
            "status": cmd_status, "selftest": cmd_selftest}[args.command](p, args)


if __name__ == "__main__":
    raise SystemExit(main())
