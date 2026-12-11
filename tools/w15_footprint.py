"""Stable identity of each W15 Track 1 take.

A rating belongs to one specific video. When a take is replaced, the rating for
that team+phase must be erased. The identity below is derived from the *source*
take in SesVid/CURRENT (falling back to the rendered cell clip), so re-rendering
the same footage never counts as a new video.

  take_id(path)        short content fingerprint (name + size + 5 samples)
  footage_map(G)       { "U7|ACT": "ab12...", ... } from the W15_GRID object
  footage_epoch(m)     one hash for the whole 12x4 footage set
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

ROOT = Path(r"C:\Users\munni\WorkBuddy\2026-11-15-18-51-29\fcg-football")
OUT = ROOT / "track1"
SESVID = Path(r"C:\Users\munni\Documents\Dashboard\SesVid")
CURRENT = SESVID / "CURRENT"
CELL_DIR = OUT / "cells"

SAMPLE = 262144


def load_grid():
    return json.loads((OUT / "w15-grid.json").read_text(encoding="utf-8"))


def take_id(path):
    if not path or not Path(path).exists():
        return None
    path = Path(path)
    size = path.stat().st_size
    h = hashlib.sha1()
    h.update(f"{path.name}|{size}|".encode("utf-8"))
    with path.open("rb") as f:
        for frac in (0, 0.25, 0.5, 0.75):
            f.seek(int(size * frac))
            h.update(f.read(SAMPLE))
        f.seek(max(0, size - SAMPLE))
        h.update(f.read())
    return h.hexdigest()[:16]


def footage_map(G=None):
    G = G or load_grid()
    out = {}
    for ph in G["phases"]:
        for t in G["parts"][ph]["teams"]:
            stem = t.get("stem") or t["key"]
            src = CURRENT / f"{stem}-{ph}.mp4"
            cell = CELL_DIR / f"{stem}-{ph}.mp4"
            p = src if src.exists() else (cell if cell.exists() else None)
            out[t["key"] + "|" + ph] = take_id(p)
    return out


def footage_epoch(m):
    h = hashlib.sha1()
    for k in sorted(m):
        h.update(f"{k}={m[k] or '-'}\n".encode("utf-8"))
    return h.hexdigest()[:16]
