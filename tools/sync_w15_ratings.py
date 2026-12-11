"""W15 ratings <-> Tencent Docs "FCG Fall 2026 - internal training report".

Source of truth is the A1-W15 tab (sheet_id ech6kv) of
https://docs.qq.com/sheet/DSmRkY0dwanFqaGZH?tab=ech6kv

  python tools/sync_w15_ratings.py pull
      read the tab -> track1/w15-ratings.json + w15-ratings.js (read-only)

  python tools/sync_w15_ratings.py push --file track1/w15-edits.json
      write the website's edits back into D3:H50 (numbers + remarks).
      Column I (Average) is a formula and is deliberately never touched.

  python tools/sync_w15_ratings.py summary
      print the compact rating summary (also shown on the website)

Rash keeps working in the Tencent sheet. Pull refreshes the website snapshot;
push brings website edits back into the sheet, so both views stay aligned.
"""
import argparse
import base64
import csv
import io
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(r"C:\Users\munni\WorkBuddy\2026-11-15-18-51-29\fcg-football")
OUT = ROOT / "track1"
FILE_ID = "DSmRkY0dwanFqaGZH"
SHEET_ID = "ech6kv"
SHEET_NAME = "A1-W15"
FIRST_ROW, LAST_ROW = 2, 49         # 0-based; 12 teams x 4 parts
SCORE_COLS = (3, 4, 5, 6)          # D..G
REMARK_COL = 7                     # H
PARTS = ["activation", "drill1", "drill2", "drill3"]
PART_TO_PHASE = {"activation": "ACT", "drill1": "D1",
                 "drill2": "D2", "drill3": "D3"}
CRITERIA = ["Organization", "Learning Time", "Weekly Focus Points", "Inspirare and Engage"]

# report-tab name -> the 12-cell grid key (Easy's W15 layout)
SHEET_TO_KEY = {
    "U15-G": "U15", "U12-G": "U12", "U11-G": "U11", "U10-G": "U10",
    "U9-G": "U9", "U10-W": "U10W", "U9-W": "U9W", "U8-G": "U8",
    "U7-G": "U7", "U9-B": "U9B", "U6-G": "U6", "U5-G": "U5",
}
GRID_ORDER = ["U5", "U6", "U7", "U8", "U9", "U10", "U11", "U12",
              "U9B", "U9W", "U10W", "U15"]


def td_cli():
    hits = sorted(Path(r"C:\Users\munni\.workbuddy\plugins\cache\workbuddy-builtin")
                  .glob("tencent-docs-plugin/*/skills/tencent-docs/tencentdocs.py"))
    if not hits:
        raise SystemExit("tencentdocs.py not found - authorise the Tencent Docs connector")
    return hits[-1]


def call(tool, args):
    cli = td_cli()
    r = subprocess.run([sys.executable, str(cli), "tdoc_call", "sheet-mcp", tool,
                        json.dumps(args, ensure_ascii=False)],
                       capture_output=True, text=True, errors="ignore",
                       cwd=str(cli.parent))
    if r.returncode != 0:
        raise SystemExit(f"{tool} CLI failed: {r.stderr[-800:]}")
    payload = json.loads(r.stdout)
    if "error" in payload:
        raise SystemExit(f"{tool} error: {payload['error']}")
    result = payload.get("result", {})
    sc = result.get("structuredContent")
    if sc is not None:
        return sc
    return json.loads(result["content"][0]["text"])


def num(v):
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        return 0.0


def pull():
    sc = call("get_cell_data", {
        "file_id": FILE_ID, "sheet_id": SHEET_ID,
        "start_row": 0, "end_row": LAST_ROW, "start_col": 0, "end_col": 8,
        "return_csv": True,
    })
    rows = list(csv.reader(io.StringIO(sc["csv_data"])))
    coaches, by_key, sheet_order = {}, {}, []
    for r in rows[FIRST_ROW:LAST_ROW + 1]:
        r = (r + [""] * 9)[:9]
        sheet_name = r[0].strip()
        if not sheet_name:
            continue
        key = SHEET_TO_KEY.get(sheet_name)
        if key is None:
            print("  ! unmapped team in sheet:", sheet_name, file=sys.stderr)
            continue
        if key not in sheet_order:
            sheet_order.append(key)
        if r[1].strip():
            coaches[key] = r[1].strip()
        by_key.setdefault(key, []).append({
            "part": r[2].strip() or PARTS[len(by_key.get(key, [])) % 4],
            "scores": [num(x) for x in r[3:7]],
            "remark": r[7].strip(),
            "sheetAverage": num(r[8]),
        })
    teams = []
    for key in GRID_ORDER:
        rows4 = by_key.get(key, [{"part": p, "scores": [0, 0, 0, 0], "remark": "", "sheetAverage": 0}
                                 for p in PARTS])
        teams.append({"key": key, "sheet": next(k for k, v in SHEET_TO_KEY.items() if v == key),
                      "coach": coaches.get(key, ""), "rows": rows4})
    # A rating belongs to one specific video. If a take was replaced, its
    # scores were erased in the live app; a sheet pull must not resurrect them.
    from w15_footprint import load_grid, footage_map, footage_epoch
    grid_path = OUT / "w15-grid.json"
    ledger_path = OUT / "w15-footage-resets.json"
    takes, epoch = {}, None
    if grid_path.exists():
        G = load_grid()
        takes = footage_map(G)
        epoch = G.get("footageEpoch") or footage_epoch(takes)
    ledger = (json.loads(ledger_path.read_text(encoding="utf-8"))
              if ledger_path.exists() else [])
    for t in teams:
        for row in t["rows"]:
            ph = PART_TO_PHASE.get(row["part"])
            tk = takes.get(t["key"] + "|" + ph) if ph else None
            row["take"] = tk
            if any(e.get("team") == t["key"] and e.get("part") == row["part"]
                   and e.get("take") == tk for e in ledger):
                row["scores"] = [0.0, 0.0, 0.0, 0.0]
                row["remark"] = ""
                row["sheetAverage"] = 0.0
    obj = {
        "week": "W15", "sheetTab": SHEET_NAME, "sheetId": SHEET_ID,
        "fileId": FILE_ID, "footageEpoch": epoch,
        "sheetUrl": f"https://docs.qq.com/sheet/{FILE_ID}?tab={SHEET_ID}",
        "criteria": CRITERIA, "parts": PARTS, "sheetOrder": sheet_order,
        "pulledAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "teams": teams,
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "w15-ratings.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "w15-ratings.js").write_text(
        "window.W15_RATINGS = " + json.dumps(obj, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"pulled {len(teams)} teams x {len(PARTS)} parts from {SHEET_NAME} at {obj['pulledAt']}")
    print_summary(obj)
    return obj


def push(path):
    obj = json.loads(Path(path).read_text(encoding="utf-8"))
    row_by_key = {t["key"]: t["rows"] for t in obj["teams"]}
    # sheet row order is fixed; derive it from the live tab so we never guess
    sc = call("get_cell_data", {"file_id": FILE_ID, "sheet_id": SHEET_ID,
                               "start_row": FIRST_ROW, "end_row": LAST_ROW,
                               "start_col": 0, "end_col": 2, "return_csv": True})
    live = list(csv.reader(io.StringIO(sc["csv_data"])))
    values = []
    for offset, r in enumerate(live):
        r = (r + [""] * 3)[:3]
        key = SHEET_TO_KEY.get(r[0].strip())
        if key is None or key not in row_by_key:
            continue
        part = r[2].strip()
        matches = [x for x in row_by_key[key] if x["part"] == part]
        if not matches:
            continue
        src = matches[0]
        row_idx = FIRST_ROW + offset
        for col, v in zip(SCORE_COLS, src["scores"]):
            values.append({"row": row_idx, "col": col, "value_type": "NUMBER",
                           "number_value": float(v)})
        values.append({"row": row_idx, "col": REMARK_COL, "value_type": "STRING",
                       "string_value": src.get("remark", "")})
    for i in range(0, len(values), 100):
        call("set_range_value", {"file_id": FILE_ID, "sheet_id": SHEET_ID,
                                 "values": values[i:i + 100]})
        print(f"  wrote cells {i + 1}-{min(i + 100, len(values))}/{len(values)}")
    print("push done - column I (Average) left intact. Re-run pull to refresh the website.")


def stats(teams):
    all_scores, per_team = [], []
    for t in teams:
        vals = [num(s) for r in t["rows"] for s in r["scores"]]
        rated = [v for v in vals if v > 0]
        all_scores += rated
        per_team.append((t["key"], round(sum(rated) / len(rated), 2) if rated else None,
                         len(rated)))
    overall = round(sum(all_scores) / len(all_scores), 2) if all_scores else 0.0
    ranked = sorted([p for p in per_team if p[1] is not None], key=lambda p: -p[1])
    return overall, len(all_scores), ranked, per_team


def print_summary(obj):
    overall, n, ranked, _ = stats(obj["teams"])
    print(f"  overall {overall:.2f}  |  {n}/192 rated cells"
          f"  |  top: {', '.join(f'{k} {v}' for k, v, _ in ranked[:3]) or 'n/a'}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["pull", "push", "summary"])
    ap.add_argument("--file", help="JSON edited on the website (for push)")
    a = ap.parse_args()
    if a.mode == "pull":
        pull()
    elif a.mode == "push":
        if not a.file:
            raise SystemExit("push needs --file <w15-edits.json>")
        push(a.file)
    else:
        p = OUT / "w15-ratings.json"
        if not p.exists():
            raise SystemExit("run pull first")
        print_summary(json.loads(p.read_text(encoding="utf-8")))


if __name__ == "__main__":
    main()
