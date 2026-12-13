#!/usr/bin/env python3
"""v1.2 W3 — stage the active Assess-focus matrix as a config release.

The matrix lives in the FCG methodology workbook (``tools/data/a2-drill-text.json``),
NOT in application code. This script derives it, pins the ``criteria_version``
that is already in force in the leading exchange publication, and writes a
staged config release to ``exchange/config/assess-focus.json``.

Staged != activated: nothing in the live apps reads this until the cutover
step (g). Easy's approval of livegang step (b) is the approval recorded below.

Usage:
  python tools/build_assess_focus_config.py \
      --approved-at 2026-12-13T03:37:10Z \
      --config-version assess-cfg-20261213T033710Z-1
"""
import argparse
import glob
import hashlib
import io
import json
import os
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SOURCE = os.path.join(ROOT, "tools", "data", "a2-drill-text.json")
OUT = os.path.join(ROOT, "exchange", "config", "assess-focus.json")
CONTRACT = os.path.join(ROOT, "exchange", "contract.json")


def load(path):
    with io.open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def leading_criteria_version(codex_root):
    """Take the criteria_version from the newest published outcomes.json in the
    exchange. Never invent one and never read it from a code literal."""
    candidates = sorted(glob.glob(os.path.join(codex_root, "exchange", "inbox",
                                              "*", "outcomes.json")))
    for path in reversed(candidates):
        value = load(path).get("criteria_version")
        if value:
            return value, os.path.basename(os.path.dirname(path))
    raise SystemExit("no published outcomes.json with criteria_version found")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--approved-at", default=datetime.now(timezone.utc)
                    .isoformat(timespec="seconds").replace("+00:00", "Z"))
    ap.add_argument("--config-version", default="assess-cfg-" +
                    datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-1")
    args = ap.parse_args()

    src = load(SOURCE)
    contract = load(CONTRACT)
    criteria, publish = leading_criteria_version(contract["codex_root"])

    assess, week_focus, focus_ids = {}, {}, {}
    for age, block in src["ages"].items():
        week_focus[age] = block.get("weekFocusIds", [])
        assess[age] = {}
        for phase, pb in block.get("phases", {}).items():
            ids = pb.get("assess", [])
            assert ids and set(ids) <= set(src["focusNames"]), \
                "invalid assess focus ids for %s/%s" % (age, phase)
            assess[age][phase] = ids
            focus_ids[age + "|" + phase] = ids

    release = {
        "contract": contract["contract"],
        "contract_version": "v1.2",
        "channel": "assess_focus_config",
        "config_version": args.config_version,
        "criteria_version": criteria,
        "criteria_version_source": publish,
        "producer": "WorkBuddy",
        "approved_by": "Easy",
        "approved_at": args.approved_at,
        "approval_basis": "Easy livegang step (b) approval, 2026-12-13 11:37 GMT+8",
        "state": "staged",
        "activation": "cutover step (g); capability != activation (v1.1 §1.2)",
        "week": load(os.path.join(HERE, "data", "ui-labels.json"))["week"],
        "topic": src["topic"],
        "source": {
            "file": "tools/data/a2-drill-text.json",
            "sha256": sha256(SOURCE),
            "revision": src["revision"],
            "date": src["date"],
            "url": src["source"],
        },
        "focus_names": src["focusNames"],
        "week_focus_ids": week_focus,
        "assess_by_age_phase": assess,
        "rules": {
            "rating_scope": "only focus ids active for this age+phase (§6.2)",
            "out_focus": "stored without a score, never dropped",
            "no_hardcoded_counts": True,
            "public_payload": "focus ids only, no names",
        },
        "note": "Config release for W3. No batch, manifest, decision, rating or "
                "live app state is changed by staging this file.",
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with io.open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(release, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    print("staged", OUT)
    print("  ages", len(assess), "| phases", sum(len(v) for v in assess.values()),
          "| criteria_version", criteria, "from", publish)
    print("  U8 D1:", ", ".join(assess["U8"]["D1"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
