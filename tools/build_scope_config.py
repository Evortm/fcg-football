#!/usr/bin/env python3
"""§9.4: generate the single config-derived scope for tools + browser UI.

Source of truth is the config release (contract.json, drill_formats.json,
camera_mappings.json, video-identity.json) plus tools/data/ui-labels.json.
Outputs are deterministic: no timestamp is embedded, so rerunning after a
config release is byte-identical unless the config actually changed.

Usage:
  python tools/build_scope_config.py
  python tools/build_scope_config.py --config <staged-config-dir>
"""
import argparse
import io
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def load(path):
    with io.open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def resolve(cfg, *names):
    """Accept a flat staged config dir and the live WB_ROOT/exchange layout."""
    for n in names:
        p = os.path.join(cfg, n)
        if os.path.isfile(p):
            return p
    raise SystemExit("missing config file, tried: " + ", ".join(names))


def js_object(path, varname):
    with io.open(path, encoding="utf-8") as f:
        s = f.read()
    i = s.index(varname) + len(varname)
    a, b = s.index("{", i), s.rindex("}")
    return json.loads(s[a:b + 1])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=os.path.join(ROOT, "exchange"))
    args = ap.parse_args()
    cfg = os.path.abspath(args.config)

    contract = load(resolve(cfg, "contract.json"))
    formats = load(resolve(cfg, "drill_formats.json", os.path.join("formats", "drill_formats.json")))
    identity = load(resolve(cfg, "video-identity.json", os.path.join("config", "video-identity.json")))
    ui = load(os.path.join(HERE, "data", "ui-labels.json"))
    # v1.2 W3: the active Assess matrix and criteria_version come from the
    # approved (staged) config release, never from literals in this module.
    assess_cfg_name = ui["assess_focus_config"]
    assess = load(resolve(cfg, assess_cfg_name,
                          os.path.join("config", assess_cfg_name)))
    rosters = js_object(os.path.join(ROOT, "track1", "cell-rosters.js"),
                        "window.FCG_W15_CELL_ROSTERS")

    # Config-driven, no scope literals in this module.
    all_formats = formats["formats"]
    legacy_formats = [f for f in all_formats if not f.get("rep_unit")]
    legacy_ids = set(f["drill_format_id"] for f in legacy_formats)
    vf = contract["video_formats"]
    tg = contract["training_groups"]
    legacy_vf = dict((k, v) for k, v in vf.items() if v in legacy_ids)
    legacy_tg = dict((k, v) for k, v in tg.items() if k in legacy_vf)

    pos = legacy_formats[0]["positions"]
    pids = [p["position_id"] for p in pos]
    role_by_pos = dict((p["position_id"], p["role_label"].lower()) for p in pos)
    pos_by_role = dict((v, k) for k, v in role_by_pos.items())
    acceptance = contract["legacy"]["acceptance"]

    scope = {
        "config_version": contract["config_version"],
        "contract_id": contract["contract"],
        "contract_version": contract["contract_version"],
        "legacy_contract_version": contract["legacy"]["contract_version"],
        "codex_root": contract["codex_root"],
        "wb_root": contract["wb_root"],
        "polling_interval_s": contract["polling_interval_s"],
        "week": ui["week"], "topic": ui["topic"], "drill": ui["drill"],
        "owner": ui["owner"],
        "format_count": ui["format_count_universe"],
        "color_scope": ui["color_scope"],
        "animation_note": ui["animation_note"],
        "active_text": ui["active_text"],
        "migration_batch": contract["legacy"]["batch_id"],
        "publish_id": contract["legacy"]["publish_id"],
        "legacy_video_formats": legacy_vf,
        "legacy_training_groups": legacy_tg,
        "video_formats": vf,
        "training_groups": tg,
        "batch_prefix": contract["batch_prefix"],
        "video_identity": identity,
        "positions": dict((p["position_id"],
                           [role_by_pos[p["position_id"]], p["role_label"], p["animation_symbol"]])
                          for p in pos),
        "position_ids": pids,
        "position_count": len(pids),
        "position_range": pids[0] + "\u2013" + pids[-1],
        "role_by_position": role_by_pos,
        "position_by_role": pos_by_role,
        "role_hints": list(role_by_pos.values()),
        "pilot_reps": acceptance["rep_windows"],
        "pilot_starts": acceptance["starting_positions"],
        "cloud": contract["cloud"],
        "cycle_defaults": contract["cycle_defaults"],
        "concept_exclusions": contract.get("concept_exclusions", []),
        "legacy_videos": ui["legacy_videos"],
        "legacy_roles": ui["legacy_roles"],
        "roster_group_additions": ui["roster_group_additions"],
        "criteria_version": assess["criteria_version"],
        "assess_config_version": assess["config_version"],
        "assess_config_state": assess["state"],
        "assess_by_age_phase": assess["assess_by_age_phase"],
        "week_focus_ids": assess["week_focus_ids"],
        "focus_names": assess["focus_names"],
        "selftest_fixture": ui["selftest_fixture"],
    }

    browser = {
        "configVersion": scope["config_version"],
        "contractVersion": scope["contract_version"],
        "week": scope["week"], "topic": scope["topic"], "drill": scope["drill"],
        "phases": rosters.get("phases", []),
        "teams": rosters.get("teams", []),
        "ages": rosters.get("teams", []),
        "groups": sorted(set(str(c.get("group")) for c in rosters.get("cells", {}).values()
                             if c.get("group"))),
        "rosterGroupAdditions": ui["roster_group_additions"],
        "criteriaVersion": assess["criteria_version"],
        "assessConfigVersion": assess["config_version"],
        "assessConfigState": assess["state"],
        "assessByAgePhase": assess["assess_by_age_phase"],
        "weekFocusIds": assess["week_focus_ids"],
        "focusNames": assess["focus_names"],
        "positionIds": pids,
        "positionCount": len(pids),
        "positionRange": scope["position_range"],
        "roleByPosition": role_by_pos,
        "positionByRole": pos_by_role,
        "phaseLabels": ui["phase_labels"],
        "clipIdPattern": ui["clip_id_pattern"],
        "drillLabels": ui["drill_labels"],
        "fallbackWeek": ui["fallback_week"],
        "cycleDefaults": scope["cycle_defaults"],
        "videoFormats": vf,
        "trainingGroups": tg,
        "batchPrefix": contract["batch_prefix"],
        "conceptExclusions": scope["concept_exclusions"],
    }

    py_out = os.path.join(HERE, "data", "exchange-scope.json")
    js_out = os.path.join(ROOT, "tagging", "data", "scope-config.js")
    t1_out = os.path.join(ROOT, "track1", "data", "scope-config.js")
    os.makedirs(os.path.dirname(t1_out), exist_ok=True)
    with io.open(py_out, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(scope, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    blob = ("/* Generated by tools/build_scope_config.py - do not hand-edit. */\n"
            "window.FCG_SCOPE = " +
            json.dumps(browser, ensure_ascii=False, indent=2, sort_keys=True) + ";\n")
    for p in (js_out, t1_out):
        with io.open(p, "w", encoding="utf-8", newline="\n") as f:
            f.write(blob)
    print("scope generated from", cfg)
    print("  formats:", len(all_formats), "| legacy:", len(legacy_formats),
          "| positions:", ",".join(pids), "| phases:", ",".join(browser["phases"]))
    for p in (py_out, js_out, t1_out):
        print(" ", os.path.relpath(p, ROOT).replace("\\", "/"))


if __name__ == "__main__":
    main()
