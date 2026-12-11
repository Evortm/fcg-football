"""W15 / A2 Track 1 - the 12-team grid, for all four drill parts.

Easy, 2026-12-10: one 2:50 take per team in a 4x3 grid, black where no take
exists (or where the capture is shorter than 2:50). Objective / Success /
Focus points are drawn in the same three-line compact style as the W15 CapCut
screens, taken from the *matching* phase (ACT / D1 / D2 / D3). A top band
carries Topic + week number.

Outputs
-------
  track1/cells/<stem>-<PHASE>.mp4       normalized 640x360 / 170 s cell clips
  track1/w15-overlay[-<PHASE>].png      2560x1440 RGBA chrome + all cell text
  track1/w15-grid.js / .json            window.W15_GRID (parts + ACT teams)
  track1/poster.jpg                     still from the ACT master
  track1/media/W15-A2-TRACK1-12grid[-<PHASE>].mp4   downloadable masters
  SesVid/A2-W15/Track1/...              same masters, next to other W15 media

Usage
-----
  python tools/build_w15_track1.py cells            # ACT cells only
  python tools/build_w15_track1.py master           # ACT cells + overlay + MP4
  python tools/build_w15_track1.py parts            # all 4 phases: cells,
                                                   # overlays, masters, grid.js
  python tools/build_w15_track1.py gridjs           # rebuild grid.js from the
                                                   # cell clips already on disk
  python tools/build_w15_track1.py parts --force    # re-render everything
"""
import argparse
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import imageio_ffmpeg

from w15_footprint import footage_map, footage_epoch

FF = imageio_ffmpeg.get_ffmpeg_exe()
ROOT = Path(r"C:\Users\munni\WorkBuddy\2026-11-15-18-51-29\fcg-football")
SESVID = Path(r"C:\Users\munni\Documents\Dashboard\SesVid")
CURRENT = SESVID / "CURRENT"
OUT = ROOT / "track1"
CELL_DIR = OUT / "cells"
MEDIA_DIR = OUT / "media"
MASTER_DIR = SESVID / "A2-W15" / "Track1"
DRILL_TEXT = ROOT / "tools" / "data" / "a2-drill-text.json"

WEEK, TOPIC, TOPIC_NAME = "W15", "A2", "Inside turn"
SLOT = 170.0                        # 2:50
CW, CH, VID_H, HEADER = 640, 460, 360, 60
CANVAS_W, CANVAS_H = 4 * CW, HEADER + 3 * CH   # 2560 x 1440

PHASES = ["ACT", "D1", "D2", "D3"]
PHASE_LONG = {"ACT": "ACTIVATION", "D1": "DRILL 1", "D2": "DRILL 2", "D3": "DRILL 3"}

DARK = (12, 24, 22)
LIME = (144, 191, 29)
WHITE = (245, 248, 244)
SOFT = (176, 194, 184)
AMBER = (226, 168, 58)
FONT_BOLD = r"C:\Windows\Fonts\arialbd.ttf"
FONT_REG = r"C:\Windows\Fonts\arial.ttf"

# Grid order is Easy's verbatim 3x4 layout. `age` is the Video board's
# Objective column = the curriculum row whose A2 drill text goes in the cell.
# `stem` is the CURRENT filename stem (U10-W is filmed as U11W).
TEAMS = [
    {"key": "U5",   "sheet": "U5-G",   "group": "KS",  "age": "U5",  "stem": "U5",   "coach": "Mia"},
    {"key": "U6",   "sheet": "U6-G",   "group": "CEL", "age": "U6",  "stem": "U6",   "coach": "Mia"},
    {"key": "U7",   "sheet": "U7-G",   "group": "MC",  "age": "U7",  "stem": "U7",   "coach": "Mia"},
    {"key": "U8",   "sheet": "U8-G",   "group": "FE",  "age": "U8",  "stem": "U8",   "coach": "Rico"},
    {"key": "U9",   "sheet": "U9-G",   "group": "BEN", "age": "U9",  "stem": "U9",   "coach": "Roger"},
    {"key": "U10",  "sheet": "U10-G",  "group": "GAL", "age": "U10", "stem": "U10",  "coach": "Nikola"},
    {"key": "U11",  "sheet": "U11-G",  "group": "JUV", "age": "U11", "stem": "U11",  "coach": "Ti"},
    {"key": "U12",  "sheet": "U12-G",  "group": "RSB", "age": "U12", "stem": "U12",  "coach": "Johan"},
    {"key": "U9B",  "sheet": "U9-B",   "group": "PS",  "age": "U6",  "stem": "U9B",  "coach": "Relax"},
    {"key": "U9W",  "sheet": "U9-W",   "group": "MA",  "age": "U8",  "stem": "U9W",  "coach": "Lance"},
    {"key": "U10W", "sheet": "U10-W",  "group": "TWE", "age": "U10", "stem": "U11W", "coach": "Lance"},
    {"key": "U15",  "sheet": "U15-G",  "group": "MU",  "age": "U12", "stem": "U15",  "coach": "Relax Rico"},
]


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True,
                          errors="ignore", **kw)


def duration(path):
    r = run([FF, "-hide_banner", "-i", str(path)])
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", r.stderr)
    if not m:
        return -1.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def font(size, bold=False):
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REG, size)


def fit(draw, text, fnt, max_w):
    """One line, abbreviated with an ellipsis (same rule as the CapCut PNGs)."""
    text = str(text).strip()
    if draw.textlength(text, font=fnt) <= max_w:
        return text
    out = ""
    for word in text.split():
        trial = (out + " " + word).strip()
        if draw.textlength(trial + "...", font=fnt) <= max_w:
            out = trial
        else:
            break
    return (out + "...").strip() or "..."


def cell_text(team, data, phase):
    cell = data["ages"][team["age"]]["phases"][phase]
    return {
        "title": phase,
        "objective": cell.get("objective", ""),
        "success": cell.get("success", ""),
        "focus": [f["label"] for f in cell.get("focus", [])],
    }


def master_name(phase):
    base = f"{WEEK}-{TOPIC}-TRACK1-12grid"
    return base + ("" if phase == "ACT" else "-" + phase) + ".mp4"


def render_cells(phase, only=None, force=False):
    CELL_DIR.mkdir(parents=True, exist_ok=True)
    state = {}
    for t in TEAMS:
        src = CURRENT / f"{t['stem']}-{phase}.mp4"
        dst = CELL_DIR / f"{t['stem']}-{phase}.mp4"
        if only and t["key"] != only and t["stem"] != only:
            state[t["key"]] = bool(dst.exists()) and duration(dst) >= SLOT - 0.5
            continue
        if not force and dst.exists() and duration(dst) >= SLOT - 0.5:
            state[t["key"]] = True
            continue
        if not src.exists():
            print(f"{phase:3s} {t['key']:5s} NO TAKE -> black", flush=True)
            state[t["key"]] = False
            continue
        src_len = duration(src)
        if src_len < SLOT:
            print(f"{phase:3s} {t['key']:5s} SHORT {src_len:.1f}s -> black", flush=True)
            state[t["key"]] = False
            continue
        ok = False
        for hw in (True, False):
            cmd = [FF, "-y", "-hide_banner", "-loglevel", "error"]
            if hw:
                cmd += ["-hwaccel", "d3d11va"]
            cmd += ["-i", str(src), "-t", str(int(SLOT)),
                    "-vf", "scale=640:360:flags=bicubic,setsar=1,fps=30,format=yuv420p",
                    "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                    "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(dst)]
            print(f"{phase:3s} {t['key']:5s} render ({'d3d11va' if hw else 'software'}) ...", flush=True)
            r = run(cmd)
            if r.returncode == 0 and dst.exists() and duration(dst) >= SLOT - 0.5:
                print(f"{phase:3s} {t['key']:5s} OK  {duration(dst):.2f}s  {dst.stat().st_size/1e6:.1f} MB", flush=True)
                ok = True
                break
            print(f"{phase:3s} {t['key']:5s} attempt failed: {r.stderr[-240:].strip()}", flush=True)
        state[t["key"]] = ok
        if not ok:
            print(f"{phase:3s} {t['key']:5s} -> black", flush=True)
    return state


def build_overlay(state, data, phase):
    img = Image.new("RGBA", (CANVAS_W, CANVAS_H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    live = sum(1 for v in state.values() if v)

    # ---- top info row: topic + week number -------------------------------
    d.rectangle([0, 0, CANVAS_W, HEADER], fill=DARK + (255,))
    d.rectangle([0, HEADER - 3, CANVAS_W, HEADER], fill=LIME + (255,))
    d.text((26, 12), f"{TOPIC}  ·  {TOPIC_NAME.upper()}", font=font(28, True), fill=WHITE)
    d.text((26, 42), f"MOVE OF THE WEEK  ·  {PHASE_LONG[phase]}  ·  02:50",
           font=font(13, True), fill=LIME)
    centre = "FCG  ·  SHENZHEN GREENFIELD FOOTBALL CLUB"
    d.text(((CANVAS_W - d.textlength(centre, font=font(15))) / 2, 22),
           centre, font=font(15), fill=SOFT)
    right = f"{WEEK}  ·  FALL 2026"
    d.text((CANVAS_W - 26 - d.textlength(right, font=font(26, True)), 10),
           right, font=font(26, True), fill=LIME)
    sub = f"TRACK 1  ·  {phase}  ·  {live}/12 FILMED"
    d.text((CANVAS_W - 26 - d.textlength(sub, font=font(13)), 42),
           sub, font=font(13), fill=WHITE)

    f_head, f_body, f_team = font(13, True), font(13), font(22, True)
    f_meta, f_small = font(12, True), font(12)

    for i, t in enumerate(TEAMS):
        row, col = divmod(i, 4)
        x0, y0 = col * CW, HEADER + row * CH + VID_H
        strip_h = CH - VID_H
        d.rectangle([x0, y0, x0 + CW, y0 + strip_h], fill=(12, 24, 22, 236))
        d.rectangle([x0, y0, x0 + CW, y0 + 2], fill=LIME + (220,))
        if not state.get(t["key"]):
            vy0 = HEADER + row * CH
            msg, sub = "NO FOOTAGE", f"{phase}  ·  02:50"
            d.text((x0 + (CW - d.textlength(msg, font=font(30, True))) / 2,
                    vy0 + VID_H / 2 - 28), msg, font=font(30, True), fill=AMBER)
            d.text((x0 + (CW - d.textlength(sub, font=font(15))) / 2,
                    vy0 + VID_H / 2 + 14), sub, font=font(15), fill=SOFT)

        d.text((x0 + 16, y0 + 8), t["key"], font=f_team, fill=LIME)
        kw = d.textlength(t["key"], font=f_team)
        d.text((x0 + 20 + kw, y0 + 16), t["sheet"], font=f_meta, fill=WHITE)
        meta = f"GROUP {t['group']}  ·  {t['coach'].upper()}"
        d.text((x0 + CW - 16 - d.textlength(meta, font=f_small), y0 + 15),
               meta, font=f_small, fill=SOFT)

        txt = cell_text(t, data, phase)
        max_w = CW - 32
        lines = []
        for label, value in (("OBJECTIVE", txt["objective"]),
                             ("SUCCESS", txt["success"])):
            head = label + "  ·  "
            hw = d.textlength(head, font=f_head)
            lines.append([(head, f_head, LIME),
                          (fit(d, value, f_body, max_w - hw), f_body, WHITE)])
        head = "FOCUS POINTS  ·  ASSESS  ·  "
        hw = d.textlength(head, font=f_head)
        points = txt["focus"]
        sep, sep_w = "  |  ", d.textlength("  |  ", font=f_body)
        share = (max_w - hw - sep_w * max(0, len(points) - 1)) / max(1, len(points))
        row_parts = [(head, f_head, LIME)]
        for j, p in enumerate(points):
            if j:
                row_parts.append((sep, f_body, SOFT))
            row_parts.append((fit(d, p, f_body, share), f_body, WHITE))
        lines.append(row_parts)

        y = y0 + 34
        for parts in lines:
            total = sum(d.textlength(s, font=f) for s, f, _ in parts)
            x = x0 + (CW - total) / 2
            for s, f, colour in parts:
                d.text((x + 1, y + 1), s, font=f, fill=(0, 0, 0, 190))
                d.text((x, y), s, font=f, fill=colour,
                       stroke_width=1, stroke_fill=(0, 0, 0, 230))
                x += d.textlength(s, font=f)
            y += 21
        d.rectangle([x0, y0, x0 + 1, y0 + CH - VID_H], fill=(144, 191, 29, 90))
        if row < 2:
            d.rectangle([x0, y0 + CH - VID_H - 2, x0 + CW, y0 + CH - VID_H],
                        fill=(144, 191, 29, 90))

    OUT.mkdir(parents=True, exist_ok=True)
    path = OUT / ("w15-overlay.png" if phase == "ACT" else f"w15-overlay-{phase}.png")
    img.save(path)
    print("overlay:", path, img.size, flush=True)
    return path


def compose(state, overlay, phase):
    MASTER_DIR.mkdir(parents=True, exist_ok=True)
    MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    out = MASTER_DIR / master_name(phase)
    args = [FF, "-y", "-hide_banner", "-loglevel", "error"]
    for t in TEAMS:
        if state.get(t["key"]):
            args += ["-i", str(CELL_DIR / f"{t['stem']}-{phase}.mp4")]
        else:
            args += ["-f", "lavfi", "-i",
                     f"color=c=black:s=640x360:r=30:d={int(SLOT)}"]
    args += ["-loop", "1", "-framerate", "30", "-i", str(overlay)]

    chains = []
    for i in range(12):
        chains.append(f"[{i}:v]setpts=PTS-STARTPTS,scale=640:360:flags=fast_bilinear,"
                      f"pad=640:460:0:0:color=0x0C1816,setsar=1[c{i}];")
    layout = "|".join(f"{c*640}_{r*460}" for r in range(3) for c in range(4))
    chains.append("".join(f"[c{i}]" for i in range(12)) +
                  f"xstack=inputs=12:layout={layout}:fill=black[grid];")
    chains.append("[grid]pad=2560:1440:0:60:color=0x0C1816[base];")
    chains.append("[base][12:v]overlay=0:0:shortest=1,format=yuv420p[vout]")

    args += ["-filter_complex", "".join(chains), "-map", "[vout]", "-an",
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
             "-pix_fmt", "yuv420p", "-r", "30", "-t", str(int(SLOT)),
             "-movflags", "+faststart", str(out)]
    print(f"composing {phase} 12 cells ->", out, flush=True)
    r = run(args)
    if r.returncode != 0:
        raise SystemExit("compose failed:\n" + r.stderr[-2500:])
    print(f"{phase} master OK: {duration(out):.2f}s  {out.stat().st_size/1e6:.1f} MB", flush=True)

    shutil.copy2(out, MEDIA_DIR / master_name(phase))
    if phase == "ACT":
        poster = OUT / "poster.jpg"
        run([FF, "-y", "-hide_banner", "-loglevel", "error", "-ss", "8",
             "-i", str(out), "-frames:v", "1", "-q:v", "3", str(poster)])
        print("poster:", poster, flush=True)
    return out


def write_grid_js(states, data):
    parts = {}
    # Identity of the take actually shown in each cell. A changed fingerprint
    # means new footage -> that row's ratings must be erased.
    fp = footage_map({"phases": PHASES,
                      "parts": {ph: {"teams": TEAMS} for ph in PHASES}})
    for phase in PHASES:
        st = states[phase]
        teams = []
        for t in TEAMS:
            live = bool(st.get(t["key"]))
            teams.append({
                **t,
                "hasVideo": live,
                "src": f"cells/{t['stem']}-{phase}.mp4" if live else None,
                "take": fp.get(t["key"] + "|" + phase) if live else None,
                "text": cell_text(t, data, phase),
            })
        parts[phase] = {
            "phase": phase,
            "label": PHASE_LONG[phase],
            "slot": SLOT,
            "live": sum(1 for x in teams if x["hasVideo"]),
            "master": "media/" + master_name(phase),
            "teams": teams,
        }
    obj = {
        "week": WEEK, "topic": TOPIC, "topicName": TOPIC_NAME,
        "phase": "ACT", "phases": PHASES, "parts": parts,
        "slot": SLOT, "rows": 3, "cols": 4,
        "topicLine": f"{TOPIC} · {TOPIC_NAME}",
        "sheetUrl": "https://docs.qq.com/sheet/DSmRkY0dwanFqaGZH?tab=ech6kv",
        "sheetTab": "A1-W15",
        "builtAt": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "footageEpoch": footage_epoch(fp),
        "teams": parts["ACT"]["teams"],     # backwards compatible (QA script)
    }
    (OUT / "w15-grid.json").write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUT / "w15-grid.js").write_text("window.W15_GRID = " + json.dumps(obj, ensure_ascii=False) + ";\n", encoding="utf-8")
    for phase in PHASES:
        print(f"w15-grid.js {phase:3s}: {parts[phase]['live']:2d}/12 live", flush=True)
    return obj


def scan_states():
    """Derive per-phase availability from the normalized cell clips on disk."""
    states = {}
    for phase in PHASES:
        states[phase] = {
            t["key"]: bool((CELL_DIR / f"{t['stem']}-{phase}.mp4").exists()
                           and duration(CELL_DIR / f"{t['stem']}-{phase}.mp4") >= SLOT - 0.5)
            for t in TEAMS
        }
    return states


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["cells", "master", "parts", "gridjs"])
    ap.add_argument("--phase", choices=PHASES, default="ACT")
    ap.add_argument("--only", help="render just one cell (key or stem)")
    ap.add_argument("--force", action="store_true", help="re-render existing cells / masters")
    ap.add_argument("--reuse-masters", action="store_true",
                    help="keep existing masters instead of recomposing (only safe when footage is unchanged)")
    a = ap.parse_args()
    data = json.loads(DRILL_TEXT.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)

    if a.mode == "gridjs":
        write_grid_js(scan_states(), data)
        return

    if a.mode in ("cells", "master"):
        st = render_cells(a.phase, a.only, a.force)
        if a.only:
            return
        overlay = build_overlay(st, data, a.phase)
        if a.mode == "master":
            compose(st, overlay, a.phase)
        write_grid_js(scan_states(), data)
        return

    # parts: all four phases, cells -> overlay -> master, then one grid.js
    states = {}
    for phase in PHASES:
        states[phase] = render_cells(phase, force=a.force)
    for phase in PHASES:
        overlay = build_overlay(states[phase], data, phase)
        master = MASTER_DIR / master_name(phase)
        if a.reuse_masters and master.exists():
            shutil.copy2(master, MEDIA_DIR / master_name(phase))
            print(f"{phase} master already exists - reused", flush=True)
        else:
            compose(states[phase], overlay, phase)
    write_grid_js(states, data)


if __name__ == "__main__":
    main()
