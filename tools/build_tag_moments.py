#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Render Track 3 tagged moments + a per-team week overview FOR WEIYUN.

Track 3 player footage is deliberately NOT published on GitHub Pages. Only the
#drillbox opt-ins (build_drillbox.py) belong on the website. Every file this
script writes lives OUTSIDE the website repo and is staged for Weiyun upload.

Source : SesVid/CURRENT (the full-quality PASS takes referenced by wNN-data.js)
Input  : tools/data/wNN-tags-tab.csv (18-column A-R paste from the weekfile Tags tab)
Output : <FCG_TRACK3_ROOT>/rendered/<WEEK>/<event_id>.mp4   one clip per tag
         <FCG_TRACK3_ROOT>/rendered/<WEEK>/<TEAM>-week-overview.mp4
         <FCG_TRACK3_ROOT>/rendered/manifest.json            local audit only
         <FCG_TRACK3_ROOT>/weiyun/<WEEK>/<readable name>.mp4 Weiyun upload set
         tools/data/wNN-weiyun-staging.json                  uploader input

Unlike the Drillbox (one >= 20 s ideal example per cell), Track 3 keeps EVERY
PLAYER tag, however short, with the player name and the coach comment burned
in. Bare Drillbox rows (player_id == "DRILLBOX") are Track 2 only and are
skipped here.

WEEK COMPILATION (Easy, 2026-11-29, revised): a team's Track 3 player clips
are joined in session running order. Drillbox cuts are EXCLUDED (both bare
DRILLBOX rows and legacy #drillbox player opt-ins). Intro is EXACTLY 1.3 s
with week number + real shoot dates, topic code + name and the club name -
no clip-count / cut-cue sentence. Between consecutive clips there is a 0.70 s
lime-chevron cut cue; there is NO outro or end summary. No 2.5 s per-clip
title cards. Built from the already rendered <event_id>.mp4 files via a
stream-copy concat (no re-encode).

Examples:
  python tools/build_tag_moments.py --week W13 --dry-run
  python tools/build_tag_moments.py --week W13
  python tools/build_tag_moments.py --week W13 --stage-only
"""
import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from pathlib import Path

import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_drillbox import duration_of  # noqa: E402

REPO = Path(__file__).resolve().parents[1]
# Track 3 output MUST stay outside the website repo (never served by Pages).
TRACK3_ROOT = Path(os.environ.get("FCG_TRACK3_ROOT",
                                  str(REPO.parent / "track3-staging")))
OUT_ROOT = TRACK3_ROOT / "rendered"
WEIYUN_ROOT = TRACK3_ROOT / "weiyun"
DEFAULT_SOURCE = Path(r"C:\Users\munni\Documents\Dashboard\SesVid\CURRENT")
FFMPEG = imageio_ffmpeg.get_ffmpeg_exe()

W, H = 1920, 1080
FONT_CJK = Path(r"C:\Windows\Fonts\msyh.ttc")
FONT_LATIN = Path(r"C:\Windows\Fonts\arialbd.ttf")
# Easy's own 1920x1080 plate (FCG crest + top bar + bottom comment panel).
PLATE3 = REPO / "tools" / "overlays" / "Track3-BG.png"
USE_PLATE = True
DARK = (6, 40, 43, 255)
LIME = (144, 191, 29, 255)
WHITE = (255, 255, 255, 255)
MUTED = (185, 202, 204, 255)
YELLOW = (255, 237, 0, 255)

VIDEO_ID_RE = re.compile(
    r"^VID-FCG-([A-Z]\d+)[A-Z]?-(ACT|D1|D2|D3|TG)-U(\d+)([A-Z])-", re.IGNORECASE)
DRILLBOX_RE = re.compile(r"(^|\s)#drillbox\b", re.IGNORECASE)
DRILLBOX_PLAYER_ID = "DRILLBOX"
# Legacy only: a short-lived build wrote #pos=x,y. Keep stripping it from
# captions so those old rows still read cleanly; nothing writes it any more.
TAG_MARK_RE = re.compile(r"\s*#(?:drillbox|pos=[\d.]+,[\d.]+)\b", re.IGNORECASE)
PHASE_ORDER = {"ACT": 0, "D1": 1, "D2": 2, "D3": 3, "TG": 4}
PHASE_LABEL = {"ACT": "Activation", "D1": "Drill 1", "D2": "Drill 2",
               "D3": "Drill 3", "TG": "The Game"}
# Week compilation timing (Easy, 2026-11-29, revised same day):
#   intro EXACTLY 1.3 s, NO outro/summary, 0.70 s cut cue between clips.
TRANSITION_S, INTRO_S = 0.70, 1.3
CLUB_NAME = "FC Greenfield 深圳绿茵场足球俱乐部"


def _week_cfg():
    try:
        return json.loads((REPO / "tools" / "data" / "weeks.json").read_text(
            encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def squad_of(team):
    """U12-G -> RSB, from the week registry (display only, never a key)."""
    return _week_cfg().get("teams", {}).get(team, {}).get("group", "")


def week_dates_label(week):
    """W13 -> '23–24 November 2026' from weeks.json session_dates."""
    raw = (_week_cfg().get("weeks", {}).get(week, {})
           .get("session_dates") or {})
    ds = sorted({str(v) for v in raw.values() if v})
    try:
        dates = [dt.date.fromisoformat(x) for x in ds]
    except ValueError:
        return " / ".join(ds)
    if not dates:
        return ""
    # strftime's %-d is not portable to Windows; format day/month explicitly.
    months = ("January", "February", "March", "April", "May", "June",
              "July", "August", "September", "October", "November", "December")

    def pretty(x):
        return "%d %s %d" % (x.day, months[x.month - 1], x.year)

    a, b = dates[0], dates[-1]
    if len(dates) == 1:
        return pretty(a)
    if a.year == b.year and a.month == b.month:
        return "%d–%d %s %d" % (a.day, b.day, months[a.month - 1], a.year)
    return "%s – %s" % (pretty(a), pretty(b))


def topic_label(week, topic_code):
    """'D1' -> 'Pressing the goalkeeper'.

    A week can override the display name with weeks[Wnn].topic_name; otherwise
    fall back to the curriculum registry fcg-data.json -> cycleTopics[D1].name.
    """
    override = (_week_cfg().get("weeks", {}).get(week, {})
                .get("topic_name") or "").strip()
    if override:
        return override
    try:
        d = json.loads((REPO / "fcg-data.json").read_text(encoding="utf-8"))
        return (d.get("cycleTopics", {}).get(topic_code, {}).get("name")
                or topic_code)
    except (OSError, ValueError):
        return topic_code


# --------------------------------------------------------------------------
# data
# --------------------------------------------------------------------------
def parse_time(value):
    text = str(value or "").strip()
    if not text:
        return None
    try:
        if ":" in text:
            total = 0.0
            for power, part in enumerate(reversed(text.split(":"))):
                total += float(part) * (60 ** power)
            return round(total, 3)
        return round(float(text), 3)
    except ValueError:
        return None


def clean_text(text):
    text = str(text or "").strip().strip('"').strip()
    return re.sub(r"\s+", " ", text)


def display_comment(text):
    """Coach words only; inline marks are instructions, not captions."""
    return clean_text(TAG_MARK_RE.sub("", str(text or "")))


def load_tags(path):
    """Return every valid PLAYER tag. #drillbox is a flag, NOT a filter here;
    bare Drillbox rows (Track 2) are skipped and left to build_drillbox.py."""
    text = Path(path).read_text(encoding="utf-8-sig")
    rows = list(csv.reader(io.StringIO(text),
                           delimiter="\t" if "\t" in text.splitlines()[0] else ","))
    if not rows:
        raise RuntimeError("Tags CSV is empty: %s" % path)
    header = [h.strip().lower() for h in rows[0]]

    def col(name, default):
        return header.index(name) if name in header else default

    idx = {k: col(k, i) for i, k in enumerate(
        ["event_id", "video_id", "player_id", "player_display", "player_known",
         "t_start", "t_end", "t_start_sec", "t_end_sec", "source_start",
         "source_end", "source_segment", "observations", "comment",
         "reviewer", "confirmation", "created_at", "updated_at"])}

    def cell(row, name):
        i = idx[name]
        return row[i] if i < len(row) else ""

    out = []
    for row in rows[1:]:
        if not any(str(v).strip() for v in row):
            continue
        event_id = clean_text(cell(row, "event_id"))
        if clean_text(cell(row, "player_id")).upper() == DRILLBOX_PLAYER_ID:
            print("  NOTE: %s is a bare Drillbox row -> Track 2 only, skipped" % event_id)
            continue
        video_id = cell(row, "video_id").strip()
        m = VIDEO_ID_RE.match(video_id)
        if not m:
            print("  NOTE: %s has an unparseable video_id %s" % (event_id, video_id))
            continue
        start, end = parse_time(cell(row, "t_start")), parse_time(cell(row, "t_end"))
        if start is None or end is None or end <= start:
            print("  NOTE: %s has invalid markers" % event_id)
            continue
        raw_comment = cell(row, "comment")
        out.append({
            "event_id": event_id,
            "video_id": video_id,
            "topic": m.group(1).upper(),
            "phase": m.group(2).upper(),
            "age": "U%d" % int(m.group(3)),
            "variant": m.group(4).upper(),
            "player": clean_text(cell(row, "player_display")) or "Unknown player",
            "player_id": clean_text(cell(row, "player_id")),
            "reviewer": clean_text(cell(row, "reviewer")),
            "comment": clean_text(raw_comment),
            "words": display_comment(raw_comment),
            "observations": clean_text(cell(row, "observations")),
            "confirmation": clean_text(cell(row, "confirmation")),
            "t_start": cell(row, "t_start").strip(),
            "t_end": cell(row, "t_end").strip(),
            "start": start,
            "end": end,
            "seconds": round(end - start, 3),
            "drillbox": bool(DRILLBOX_RE.search(raw_comment or "")),
        })
    return out


def load_dataset(path):
    """wNN-data.js -> {video_id: clip}. Keeps source_name (CURRENT filename)."""
    text = Path(path).read_text(encoding="utf-8")
    m = re.match(r"window\.FCG_W\d+\s*=\s*", text)
    if not m:
        raise RuntimeError("Not a week dataset: %s" % path)
    body = text[text.find("{", m.end() - 1):]
    end = body.find('\n  "roster": window.PILOT.roster')
    obj = json.loads(body[:end].rstrip().rstrip(",") + "\n}")
    return {c["id"]: c for c in obj["clips"]}


# --------------------------------------------------------------------------
# caption artwork
# --------------------------------------------------------------------------
def cjk_font(size, bold=False):
    path = FONT_CJK if FONT_CJK.exists() else FONT_LATIN
    return ImageFont.truetype(str(path), size, index=0)


def wrap_chars(draw, text, fnt, max_w, max_lines):
    """Greedy character wrap: works for Chinese names and English sentences.

    Returns (lines, truncated). An ellipsis is added ONLY when characters were
    actually dropped - short titles must not be cut for no reason.
    """
    lines, cur = [], ""
    truncated = False
    for ch in text:
        trial = cur + ch
        if cur and draw.textbbox((0, 0), trial, font=fnt)[2] > max_w:
            if len(lines) >= max_lines - 1:
                truncated = True
                break
            lines.append(cur)
            cur = ch
        else:
            cur = trial
    else:
        if cur:
            lines.append(cur)
    if truncated:
        tail = cur
        while tail and draw.textbbox((0, 0), tail + "…", font=fnt)[2] > max_w:
            tail = tail[:-1]
        lines.append(tail + "…")
    return lines, truncated


def fit_text(draw, text, max_w, max_lines, base, min_size=20):
    for size in range(base, min_size - 1, -2):
        fnt = cjk_font(size)
        lines, truncated = wrap_chars(draw, text, fnt, max_w, max_lines)
        if not truncated and len(lines) <= max_lines:
            return lines, fnt, size + 8
    fnt = cjk_font(min_size)
    lines, _ = wrap_chars(draw, text, fnt, max_w, max_lines)
    return lines, fnt, min_size + 8


def _plate():
    if USE_PLATE and PLATE3.exists():
        im = Image.open(PLATE3).convert("RGBA")
        if im.size == (W, H):
            return im
        print("  NOTE: %s is %s, expected %sx%s" % (PLATE3.name, im.size, W, H))
    return None


def _crest():
    plate = _plate()
    if plate is None:
        return None
    return plate.crop((65, 10, 230, 220))   # FCG shield, transparent surround


# --------------------------------------------------------------------------
# Track 3 feedback caption (Easy, 2026-11-27)
#
# Top left    : standalone FCG crest + compact dark-forest panel, lime rule,
#               player name (bold) and topic / team / REAL SHOOT DATE.
#               No Wnn week code anywhere on the clip (Easy, 2026-12-10).
# Bottom left : coach comment only. Per-player star scores are Excel-only and
#               are never drawn on a clip. Legacy observations still render
#               their verbatim focus sentences with a check / exclamation mark.
# NO DRILL TEXT (Easy, 2026-12-10): a personal tag is a moment about that
#               player, not necessarily an example of the drill's Objective,
#               Success or Assess points. The 3-line drill cue belongs on the
#               CapCut grid screens and the tagging UI, never on these clips.
# --------------------------------------------------------------------------
PANEL_BG = (6, 40, 43, 214)
PANEL_RULE = (144, 191, 29, 255)
ORANGE = (255, 158, 43, 255)
SOFT_WHITE = (219, 231, 232, 238)
FOCUS_SECTION = {"PA": "passing", "OB": "without-ball-out",
                 "TW": "teamwork", "AE": "agility-endurance"}
OBS_RE = re.compile(r"U(\d+)(PA|OB|TW|AE)\s*=\s*([^;]+)", re.I)
# A2/W15 star scores are Excel-only (Easy, 2026-12-10). The tagging app still
# writes them into `observations`, but they are NEVER drawn on a tag clip.
DRILL_TEXT_PATH = REPO / "tools" / "data" / "a2-drill-text.json"
_DRILL_TEXT_CACHE = None
# Personal tag clips carry NO drill text. Kept as a switch so a future
# "coaching example" render can opt back in without rewriting the captions.
TAG_CLIP_DRILL_TEXT = False


def drill_text_data():
    global _DRILL_TEXT_CACHE
    if _DRILL_TEXT_CACHE is None:
        _DRILL_TEXT_CACHE = (json.loads(DRILL_TEXT_PATH.read_text(encoding="utf-8"))
                             if DRILL_TEXT_PATH.exists() else {})
    return _DRILL_TEXT_CACHE


def drill_cell(tag):
    """The published Drillbox cell for this tag (topic / age / phase)."""
    d = drill_text_data()
    if not d or (tag.get("topic") or "").upper() != d.get("topic"):
        return None
    return (d.get("ages", {}).get(tag.get("age"), {}).get("phases", {})
             .get(tag.get("phase")))
CREST_ASSET = REPO / "tools" / "overlays" / "FCG-crest.png"


def bold_cjk(size):
    p = Path(r"C:\Windows\Fonts\msyhbd.ttc")
    return ImageFont.truetype(str(p if p.exists() else FONT_CJK), size, index=0)


def latin(size, bold=False):
    p = Path(r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf")
    return ImageFont.truetype(str(p if p.exists() else FONT_LATIN), size)


def crest_asset():
    """Standalone FCG shield, transparent background (no dark bar behind it)."""
    if CREST_ASSET.exists():
        return Image.open(CREST_ASSET).convert("RGBA")
    plate = _plate()
    if plate is None:
        return None
    px = plate.load()
    xs, ys = [], []
    for y in range(260):
        for x in range(320):
            c = px[x, y]
            if c[3] > 0 and not (abs(c[0] - 6) < 10 and abs(c[1] - 40) < 10
                                 and abs(c[2] - 43) < 10 and 200 <= c[3] <= 240):
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    im = plate.crop((min(xs) - 4, min(ys) - 4, max(xs) + 5, max(ys) + 5))
    cleaned = []
    for c in list(im.getdata()):
        cleaned.append((0, 0, 0, 0)
                       if (abs(c[0] - 6) < 12 and abs(c[1] - 40) < 12
                           and abs(c[2] - 43) < 12 and 190 <= c[3] <= 245)
                       else c)
    im.putdata(cleaned)
    return im


def phrase_lib(week):
    p = REPO / "tools" / "data" / ("%s-feedback.json" % week.lower())
    return json.loads(p.read_text(encoding="utf-8")).get("phrases", {}) if p.exists() else {}


def comment_lib(week):
    """Optional per-event coach sentence, keyed by event_id.

    Used only when the tag itself has no free comment, so a full moments
    re-run keeps an extra line Easy asked for on a specific player clip.
    """
    p = REPO / "tools" / "data" / ("%s-feedback.json" % week.lower())
    return json.loads(p.read_text(encoding="utf-8")).get("comments", {}) if p.exists() else {}


def week_config(week):
    p = REPO / "tools" / "data" / "weeks.json"
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8")).get("weeks", {}).get(week.upper(), {})


def clip_date(clip, week):
    """Real calendar date the take was filmed, e.g. '23 November 2026'.

    Resolution: explicit clip date -> weeks.json session_dates[day] -> week
    fallback date. The day comes from shotDay / the window prefix, NOT from
    the pinned -MON- slug in the video id (W13 Tuesday reshoots kept MON ids).
    """
    cfg = week_config(week)
    raw = clean_text(clip.get("date") or "")
    day = clean_text(clip.get("shotDay") or "").upper()[:3]
    if not day:
        m = re.match(r"^([A-Z]{3})\b", clean_text(clip.get("window") or "").upper())
        day = m.group(1) if m else ""
    if not raw:
        raw = cfg.get("session_dates", {}).get(day, "") or cfg.get("date", "")
    try:
        d = dt.date.fromisoformat(raw)
    except (TypeError, ValueError):
        return ""
    return "%d %s %d" % (d.day, d.strftime("%B"), d.year)


def source_date(source_root, source_name):
    """Last-resort REAL shoot date: mtime of the CURRENT take (a hardlink keeps
    the camera file's timestamp). Never guessed from the pinned -MON- ID slug."""
    try:
        p = Path(source_root) / str(source_name or "")
        if p.exists():
            return dt.date.fromtimestamp(p.stat().st_mtime).isoformat()
    except OSError:
        pass
    return ""


def plate_meta(*parts):
    """Meta line for the name plate: date instead of a Wnn week code."""
    out = []
    for p in parts:
        p = clean_text(p)
        if not p:
            continue
        p = re.sub(r"\s*[—–-]\s*W\d+\b.*$", "", p).strip()   # "A2 — W15 ..." -> "A2"
        p = re.sub(r"(?:^|[\s·|])*W\d+\b", "", p, flags=re.I)  # "A2 · W15" -> "A2"
        p = re.sub(r"[\s·|]{2,}", " · ", p).strip(" ·|-")
        if p:
            out.append(p)
    return " · ".join(out)


def fit_one_line(d, text, fnt, max_w):
    """Abbreviate with an ellipsis only when the sentence cannot fit."""
    text = clean_text(text)
    if d.textlength(text, font=fnt) <= max_w:
        return text
    out = ""
    for word in text.split():
        trial = (out + " " + word).strip()
        if d.textlength(trial + "…", font=fnt) <= max_w:
            out = trial
        else:
            break
    return (out + "…").strip() or "…"


def focus_lib(week):
    p = REPO / "tools" / "data" / ("%s-focus.json" % week.lower())
    return json.loads(p.read_text(encoding="utf-8")).get("focus", {}) if p.exists() else {}


_PAST_VERBS = (("Take a big step", "Took a big step"), ("Run towards", "Ran towards"),
               ("Play together", "Played together"), ("Help your", "Helped"),
               ("Make a clean", "Made a clean"), ("Time your", "Timed the"),
               ("Speed up", "Sped up"), ("Repeat quick", "Repeated quick"),
               ("Correcting and encouraging", "Corrected and encouraged"),
               ("Pass with", "Passed with"), ("Run and stop", "Ran and stopped"))


def fallback_sentence(age, code, kind, focus):
    """Week files without curated phrases still get a readable English line."""
    raw = clean_text(focus.get(str(age), {}).get(FOCUS_SECTION[code], "")).rstrip(".")
    if not raw:
        return None
    if kind == "needs improvement":
        return "Needs to %s%s." % (raw[0].lower(), raw[1:])
    for present, past in _PAST_VERBS:
        if raw.startswith(present):
            raw = past + raw[len(present):]
            break
    return "%s%s." % (raw[0].upper(), raw[1:])


def feedback_lines(tag, week):
    """One VERBATIM focus point per assessed observation; omit Cannot assess.

    The FP tab is the single source of truth: `wNN-focus.json` is extracted
    from it and the tagging website's `focusLibrary[].desc` uses the same
    strings. The rating (Demonstrated / Needs improvement) only decides the
    MARK drawn next to the line - it must never rewrite the words. Curated
    phrases in wNN-feedback.json and the past-tense fallback are used ONLY for
    weeks that have no focus file yet, so a clip can never disagree with the
    workbook or the tagging app (Easy, 2026-11-29).
    """
    phrases, focus = phrase_lib(week), focus_lib(week)
    out = []
    for m in OBS_RE.finditer(tag.get("observations") or ""):
        age, code = int(m.group(1)), m.group(2).upper()
        status = m.group(3).strip().lower()
        if status.startswith("cannot"):
            continue
        kind = "needs improvement" if status.startswith("needs") else "demonstrated"
        label = "Needs improvement" if kind == "needs improvement" else "Demonstrated"
        exact = clean_text(focus.get(str(age), {}).get(FOCUS_SECTION[code], ""))
        sentence = (exact or phrases.get("%d|%s|%s" % (age, code, label))
                    or fallback_sentence(age, code, kind, focus))
        if sentence:
            out.append({"kind": kind, "text": clean_text(sentence)})
    # 1-5 star scores live in the weekfile / Excel only; they are never drawn
    # on a personal tag clip, and no drill text is burned in either.
    return out


def wrap_words(d, text, fnt, max_w):
    lines, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if cur and d.textbbox((0, 0), trial, font=fnt)[2] > max_w:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines


def _mark(d, x, y, size, kind):
    """Lime checkmark / orange exclamation, drawn so no font glyph is needed."""
    if kind == "demonstrated":
        d.line([(x, y + size * .52), (x + size * .36, y + size * .86),
                (x + size, y + size * .06)], fill=LIME,
               width=max(4, size // 6), joint="curve")
    else:
        d.line([(x + size * .45, y + size * .04), (x + size * .45, y + size * .62)],
               fill=ORANGE, width=max(4, size // 6))
        r = size * .11
        d.ellipse([x + size * .45 - r, y + size * .78 - r,
                   x + size * .45 + r, y + size * .78 + r], fill=ORANGE)


def draw_feedback_blocks(d, im, blocks, px, path):
    """Shared lower-left panel: one mark per assessed focus point."""
    if not blocks:
        im.save(path)
        return path

    f_body, f_comment = latin(26), latin(23)
    avail = W - 2 * px - 130
    rendered, max_w = [], 0
    for blk in blocks:
        fnt = f_comment if blk["kind"] == "comment" else f_body
        parts = wrap_words(d, blk["text"], fnt, avail)
        rendered.append((blk["kind"], parts, fnt))
        for s in parts:
            max_w = max(max_w, d.textbbox((0, 0), s, font=fnt)[2])

    height = 24
    for kind, parts, _ in rendered:
        if kind == "comment":
            height += 16
        height += len(parts) * (36 if kind == "comment" else 44)
    height += 24
    bottom = H - 56
    top = bottom - height
    right = px + 66 + max_w + 30
    d.rounded_rectangle([px, top, right, bottom], radius=18, fill=PANEL_BG)

    y = top + 24
    for kind, parts, fnt in rendered:
        if kind == "comment":
            d.line([(px + 26, y - 6), (right - 26, y - 6)],
                   fill=(144, 191, 29, 150), width=2)
            y += 10
        # ONE mark per assessed focus point, not one per wrapped line: a long
        # FP sentence that wraps to 2 lines still means a single observation.
        for i, s in enumerate(parts):
            if kind == "comment":
                d.text((px + 26, y), s, font=fnt, fill=SOFT_WHITE)
                y += 36
            else:
                if i == 0:
                    _mark(d, px + 26, y + 8, 24, kind)
                d.text((px + 66, y), s, font=fnt, fill=WHITE)
                y += 44
    im.save(path)
    return path


def short_name(tag):
    return (clean_text(tag.get("player")) or "Player").split()[0]


def group_feedback_blocks(tags, week):
    """Distinct feedback lines for a shared window.

    A line assessed identically by EVERY player in the group appears once,
    unprefixed. A line that only some players have is prefixed with their
    short names so the caption never claims an assessment for the wrong kid.
    Coach comments are always attributed.
    """
    all_names = [short_name(t) for t in tags]
    found = {}
    for t in tags:
        lines = [dict(l) for l in feedback_lines(t, week)]
        comment = (t.get("words")
                   or clean_text(comment_lib(week).get(t.get("event_id"), "")))
        if comment:
            lines.append({"kind": "comment", "text": comment})
        for ln in lines:
            key = (ln["kind"], ln["text"])
            found.setdefault(key, []).append(short_name(t))
    blocks = []
    for (kind, text), names in found.items():
        names = list(dict.fromkeys(names))
        shared = len(names) == len(set(all_names)) and set(names) == set(all_names)
        label = "" if shared and kind != "comment" else "%s: " % ", ".join(names)
        blocks.append({"kind": kind, "text": clean_text(label + text)})
    return blocks


def make_group_caption(tags, clip, week, path):
    """Caption for tags sharing the EXACT same window: all names together.

    Used only by the week compilation; the individual Weiyun player clips
    keep their own single-player caption.
    """
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    names = [clean_text(t.get("player") or "Unknown player") for t in tags]
    shoot_date = clip_date(clip, week)
    meta = plate_meta(clip.get("topic"), tags[0].get("team"),
                      "%d PLAYERS" % len(tags), shoot_date)

    LEFT, TOP, CREST_H, PANEL_Y = 56, 46, 150, 48
    crest = crest_asset()
    crest_w = 126
    if crest is not None:
        crest_w = round(crest.width * CREST_H / crest.height)
        im.alpha_composite(crest.resize((crest_w, CREST_H), Image.LANCZOS),
                           (LEFT, TOP))
    px = LEFT + crest_w + 22
    tx = px + 54
    avail_name = W - tx - 70

    joined = "  ·  ".join(names)
    name_lines, f_name = [joined], bold_cjk(42)
    for size in (42, 38, 34, 30, 27, 24):
        f_name = bold_cjk(size)
        if d.textbbox((0, 0), joined, font=f_name)[2] <= avail_name:
            break
    else:
        f_name = bold_cjk(30)
        half = (len(names) + 1) // 2
        name_lines = ["  ·  ".join(names[:half]), "  ·  ".join(names[half:])]
    f_meta = latin(24)
    width = max(max(d.textbbox((0, 0), s, font=f_name)[2] for s in name_lines),
                d.textbbox((0, 0), meta, font=f_meta)[2])
    panel_h = 132 + (len(name_lines) - 1) * 48
    d.rounded_rectangle([px, PANEL_Y, tx + width + 30, PANEL_Y + panel_h],
                        radius=18, fill=PANEL_BG)
    d.rectangle([px + 26, PANEL_Y + 22, px + 29, PANEL_Y + panel_h - 22],
                fill=PANEL_RULE)
    y = PANEL_Y + 20
    for s in name_lines:
        d.text((tx, y), s, font=f_name, fill=WHITE)
        y += 48
    d.text((tx, PANEL_Y + panel_h - 52), meta, font=f_meta, fill=SOFT_WHITE)

    if TAG_CLIP_DRILL_TEXT:
        draw_success_line(d, im, tags[0])
    return draw_feedback_blocks(d, im, group_feedback_blocks(tags, week),
                                px, path)


def draw_success_line(d, im, tag):
    """ONE compact line at the very top: SUCCESS + the drillbox success text.

    Currently OFF (TAG_CLIP_DRILL_TEXT = False): a personal tag is not always
    an example of the drill's Success criterion (Easy, 2026-12-10). Weeks or
    topics without a matching published cell draw nothing in any case.
    """
    cell = drill_cell(tag)
    if not cell:
        return
    label = "SUCCESS · "
    max_w = W - 200
    size = 14
    for size in (26, 24, 22, 20, 18, 16, 14):
        f_lab, f_body = latin(size, True), latin(size)
        if (d.textlength(label, font=f_lab)
                + d.textlength(cell["success"], font=f_body)) <= max_w:
            break
    f_lab, f_body = latin(size, True), latin(size)
    label_w = d.textlength(label, font=f_lab)
    body = fit_one_line(d, cell["success"], f_body, max_w - label_w)
    total = label_w + d.textlength(body, font=f_body)
    x, y_top, h = (W - total) / 2, 6, 40
    d.rounded_rectangle([x - 22, y_top, x + total + 22, y_top + h],
                        radius=12, fill=PANEL_BG)
    ty = y_top + (h - size) / 2 - 2
    d.text((x, ty), label, font=f_lab, fill=LIME)
    d.text((x + label_w, ty), body, font=f_body, fill=WHITE)


def make_feedback_caption(tag, clip, week, path):
    """New Track 3 look: crest + name panel, and assessed-focus feedback panel."""
    im = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    name = tag.get("player") or "Unknown player"
    shoot_date = clip_date(clip, week)
    meta = plate_meta(clip.get("topic"), tag.get("team"), shoot_date)

    # --- top left: crest next to a compact dark-forest panel ---------------
    f_name, f_meta = bold_cjk(42), latin(24)
    LEFT, TOP, CREST_H, PANEL_Y, PANEL_H = 56, 46, 150, 48, 132
    crest = crest_asset()
    crest_w = 126
    if crest is not None:
        crest_w = round(crest.width * CREST_H / crest.height)
        im.alpha_composite(crest.resize((crest_w, CREST_H), Image.LANCZOS), (LEFT, TOP))
    px = LEFT + crest_w + 22
    tx = px + 54
    text_w = max(d.textbbox((0, 0), name, font=f_name)[2],
                 d.textbbox((0, 0), meta, font=f_meta)[2])
    d.rounded_rectangle([px, PANEL_Y, tx + text_w + 30, PANEL_Y + PANEL_H],
                        radius=18, fill=PANEL_BG)
    d.rectangle([px + 26, PANEL_Y + 22, px + 29, PANEL_Y + PANEL_H - 22],
                fill=PANEL_RULE)
    d.text((tx, PANEL_Y + 20), name, font=f_name, fill=WHITE)
    d.text((tx, PANEL_Y + 82), meta, font=f_meta, fill=SOFT_WHITE)

    # --- top centre: optional Success line (off by default) ----------------
    if TAG_CLIP_DRILL_TEXT:
        draw_success_line(d, im, tag)

    # --- bottom left: feedback only ---------------------------------------
    blocks = [dict(line) for line in feedback_lines(tag, week)]
    comment = (tag.get("words")
               or clean_text(comment_lib(week).get(tag.get("event_id"), "")))
    if comment:
        blocks.append({"kind": "comment", "text": comment})
    return draw_feedback_blocks(d, im, blocks, px, path)


def make_moment_caption(tag, clip, week, path):
    """Track 3 caption, drawn into Easy's FCG crest plate (Track3-BG.png).

    Geometry comes from compose_overlay.GEOM["coaching"]: top bar 0..1015 x
    69..172 with the crest at 75..218, status chip at 38..328 / 948..983 and
    the comment panel at 514..1880 / 875..1047. The middle stays transparent
    so the ring around the player is never covered.
    """
    im = (_plate() or Image.new("RGBA", (W, H), (0, 0, 0, 0))).copy()
    d = ImageDraw.Draw(im)
    plated = _plate() is not None
    if plated:
        x1, x2, right = 244, 546, 1848
        top1, top2, label_y, body_y, foot_y = 80, 133, 890, 920, 1008
        title_w, body_w = 990 - x1, right - x2
        d.text((183, 965), "PLAYER MOMENT", font=cjk_font(19), fill=LIME, anchor="mm")
    else:
        # Fallback if the plate is missing: the original full-width lower third.
        x1 = x2 = 82
        right = W - 60
        title_w = body_w = W - 140
        top1, top2, label_y, body_y, foot_y = 866, 924, 842, 924, 1018
        d.rectangle([0, 842, W, H], fill=(6, 40, 43, 214))
        d.rectangle([46, 872, 53, 1028], fill=LIME)

    shoot = clip_date(clip, week) or "—"
    title = "%s · %s   |   %s   |   %s   |   %s" % (
        shoot, clip.get("topic", ""), tag["team"],
        PHASE_LABEL.get(tag["phase"], tag["phase"]), tag["player"])
    l1, f1, _ = fit_text(d, title, title_w, 1, 34 if plated else 40, 20)
    d.text((x1, top1), l1[0] if l1 else title, font=f1, fill=WHITE)

    if plated:
        meta = "2026-F  ·  %s  ·  %s → %s" % (
            tag["reviewer"] or "—", tag["t_start"], tag["t_end"])
        l2, f2, _ = fit_text(d, meta, title_w, 1, 23, 16)
        d.text((x1, top2), l2[0] if l2 else meta, font=f2, fill=MUTED)
        d.text((x2, label_y), "COACH COMMENT", font=cjk_font(21), fill=LIME)

    body = tag.get("words") or re.sub(r";\s*", " · ", tag["observations"])
    l3, f3, lead3 = fit_text(d, body, body_w, 2, 29 if plated else 31, 19)
    for i, line in enumerate(l3[:2]):
        d.text((x2, body_y + i * lead3), line, font=f3,
               fill=WHITE if plated else MUTED)
    foot = "%s · %s → %s · %s%s" % (
        tag["reviewer"] or "—", tag["t_start"], tag["t_end"], tag["event_id"],
        "  ·  #drillbox" if tag["drillbox"] else "")
    d.text((x2, foot_y), foot, font=cjk_font(21 if plated else 22),
           fill=MUTED if plated else LIME)
    im.save(path)
    return path


def make_card(title, subtitle, detail, path, accent=LIME):
    """Full-screen title card used between overview segments."""
    im = Image.new("RGBA", (W, H), DARK)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 12], fill=accent)
    d.rectangle([0, 0, 18, H], fill=accent)
    crest = _crest()
    if crest is not None:
        im.paste(crest, (42, 22), crest)
        d = ImageDraw.Draw(im)
    t, f, _ = fit_text(d, title, W - 220, 1, 92, 44)
    d.text((110, 300), t[0] if t else title, font=f, fill=WHITE)
    if subtitle:
        s, fs, _ = fit_text(d, subtitle, W - 220, 1, 46, 28)
        d.text((110, 430), s[0] if s else subtitle, font=fs, fill=accent)
    if detail:
        dl, fd, lead = fit_text(d, detail, W - 220, 3, 34, 22)
        for i, line in enumerate(dl[:3]):
            d.text((110, 560 + i * lead), line, font=fd, fill=MUTED)
    d.text((110, 990), "FCG · WEEK COMPILATION · PLAYER FEEDBACK",
           font=cjk_font(24), fill=(120, 150, 152, 255))
    im.save(path)
    return path


def make_intro_card(path, week, team, topic_code):
    """1.3 s intro (Easy, 2026-11-29): week + dates, topic, club.

    Exactly three pieces of information, nothing else: no clip counts, no
    cut-cue prose, no summary. Dates are the REAL shoot dates from
    weeks.json session_dates, and the topic name comes from the curriculum
    registry (or the per-week override weeks[Wnn].topic_name).
    """
    im = Image.new("RGBA", (W, H), DARK)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 12], fill=LIME)
    d.rectangle([0, 0, 18, H], fill=LIME)
    crest = _crest()
    if crest is not None:
        im.paste(crest, (60, 40), crest)
        d = ImageDraw.Draw(im)

    club, fc, _ = fit_text(d, CLUB_NAME, W - 340, 1, 40, 24)
    d.text((260, 105), club[0] if club else CLUB_NAME, font=fc, fill=WHITE)

    dates = week_dates_label(week)
    headline = "%s  ·  %s" % (week, dates) if dates else week
    hl, fh, _ = fit_text(d, headline, W - 260, 1, 88, 44)
    d.text((110, 360), hl[0] if hl else headline, font=fh, fill=WHITE)

    topic = "%s  ·  %s" % (topic_code, topic_label(week, topic_code))
    tl, ft, _ = fit_text(d, topic, W - 260, 1, 56, 32)
    d.text((110, 520), tl[0] if tl else topic, font=ft, fill=LIME)

    d.text((110, 960), "WEEK COMPILATION", font=cjk_font(28), fill=MUTED)
    im.save(path)
    return path


def make_transition_card(path, week, team):
    """0.70 s cut cue between two player clips (Easy, 2026-11-29).

    Deliberately NOT a title card: one unmistakable lime chevron on the FCG
    dark forest says "next clip" without slowing the compilation down.
    """
    im = Image.new("RGBA", (W, H), DARK)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 10], fill=LIME)
    d.rectangle([0, 0, 16, H], fill=LIME)
    cx, cy = W // 2, H // 2
    d.line([(cx - 46, cy - 96), (cx + 50, cy), (cx - 46, cy + 96)],
           fill=LIME, width=34, joint="curve")
    d.text((110, H - 78), "FCG · %s · %s · WEEK COMPILATION" % (week, team),
           font=cjk_font(24), fill=MUTED)
    im.save(path)
    return path


# --------------------------------------------------------------------------
# encoding
# --------------------------------------------------------------------------
def run(cmd):
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError((result.stderr or "").strip()[-700:] or "ffmpeg failed")
    return result


def encode_moment(src, dst, start, seconds, caption, crf):
    filt = ("[0:v]scale=%d:%d:force_original_aspect_ratio=decrease,"
            "pad=%d:%d:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30[bg];"
            "[1:v]scale=%d:%d[ol];[bg][ol]overlay=0:0[out]"
            % (W, H, W, H, W, H))
    # -t must be an OUTPUT option (after every -i); placing it between two
    # inputs makes it an input option and the clip runs to the end of the take.
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
           "-ss", str(start), "-i", str(src),
           "-i", str(caption), "-filter_complex", filt,
           "-map", "[out]", "-map", "0:a:0?", "-t", str(seconds),
           "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
           "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "64k", "-ar", "48000", "-ac", "2",
           "-movflags", "+faststart", str(dst)]
    run(cmd)
    return dst


def encode_card(png, dst, seconds, crf):
    cmd = [FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
           "-loop", "1", "-framerate", "30", "-t", str(seconds), "-i", str(png),
           "-f", "lavfi", "-t", str(seconds),
           "-i", "anullsrc=r=48000:cl=stereo",
           "-map", "0:v:0", "-map", "1:a:0",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
           "-pix_fmt", "yuv420p", "-r", "30",
           "-c:a", "aac", "-b:a", "64k", "-ar", "48000", "-ac", "2",
           "-movflags", "+faststart", str(dst)]
    run(cmd)
    return dst


def concat_parts(parts, dst):
    """All parts share identical stream parameters -> stream copy concat."""
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False,
                                     encoding="utf-8") as f:
        for p in parts:
            f.write("file '%s'\n" % str(p).replace("\\", "/"))
        listfile = f.name
    try:
        run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error",
             "-f", "concat", "-safe", "0", "-i", listfile,
             "-c", "copy", "-movflags", "+faststart", str(dst)])
    finally:
        Path(listfile).unlink(missing_ok=True)
    return dst


def sha(path):
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()[:8]


# --------------------------------------------------------------------------
# overview
# --------------------------------------------------------------------------
def merge_windows(tags):
    """Merge duplicate / overlapping / nested tagged windows per source take."""
    by_video = defaultdict(list)
    for t in tags:
        by_video[t["video_id"]].append(t)
    groups = []
    for video_id, items in by_video.items():
        items.sort(key=lambda x: (x["start"], x["end"]))
        cur = None
        for t in items:
            if cur and t["start"] <= cur["end"] + 0.5:
                cur["end"] = max(cur["end"], t["end"])
                cur["players"].append(t["player"])
                cur["comments"].append(t["words"])
                cur["event_ids"].append(t["event_id"])
                cur["drillbox"] = cur["drillbox"] or t["drillbox"]
                cur["tags"] += 1
            else:
                cur = {"video_id": video_id, "phase": t["phase"],
                       "start": t["start"], "end": t["end"],
                       "players": [t["player"]],
                       "comments": [t["words"]],
                       "event_ids": [t["event_id"]],
                       "drillbox": t["drillbox"], "tags": 1}
                groups.append(cur)
    for g in groups:
        g["players"] = list(dict.fromkeys(g["players"]))
        g["seconds"] = round(g["end"] - g["start"], 3)
        g["comment"] = next((c for c in g["comments"] if c), "")
    groups.sort(key=lambda g: (PHASE_ORDER.get(g["phase"], 9), g["start"]))
    return groups


def compilation_groups(tags):
    """Group tags pointing at the EXACT SAME window of the SAME take.

    Only strict identity merges: overlapping or nested-but-different windows
    are separate moments and stay separate clips in the compilation.
    """
    by = defaultdict(list)
    for t in tags:
        by[(t["video_id"], round(t["start"], 3), round(t["end"], 3))].append(t)
    groups = []
    for (video_id, start, end), items in by.items():
        items.sort(key=lambda t: t["event_id"])
        groups.append({"video_id": video_id, "start": start, "end": end,
                       "tags": items})
    groups.sort(key=lambda g: (PHASE_ORDER.get(g["tags"][0]["phase"], 9),
                               g["start"], g["tags"][0]["event_id"]))
    return groups


def build_compilation(team, tags, out_dir, week, topic, crf, tmpdir,
                      transition_s=TRANSITION_S, intro_s=INTRO_S,
                      squad="", filename=None, dataset=None, source_root=None,
                      merge_identical=True):
    """A team's week compilation: player clips in session order, Drillbox out.

    Hard rules (Easy, 2026-11-29, revised):
      * Drillbox cuts NEVER appear here. Bare DRILLBOX rows were already
        dropped by load_tags(); legacy #drillbox PLAYER opt-ins are dropped
        here as well.
      * Intro is EXACTLY 1.3 s: week + real shoot dates, topic code + name,
        and the club name. No clip-count / cut-cue sentence.
      * 0.70 s cut cue between consecutive clips; NO outro or end summary.
      * No 2.5 s per-clip title cards, no re-cutting from the source takes.

    Every input is an already rendered <event_id>.mp4 with identical stream
    parameters (1920x1080 / 30 fps / h264 / AAC 48k stereo), so the concat is
    a stream copy: lossless and seconds, not minutes.

    IDENTICAL WINDOWS (Easy, 2026-12-01): when several players are tagged on
    the exact same take/window, the footage plays ONCE. A group clip is cut
    from the source with all names in one caption and deduped feedback; the
    individual single-player clips are untouched (they still go to Weiyun).
    Pass merge_identical=False to keep the old one-clip-per-tag behaviour.
    """
    picks = [t for t in tags
             if t["team"] == team and not t["drillbox"]
             and str(t["player_id"]).upper() != DRILLBOX_PLAYER_ID]
    picks.sort(key=lambda t: (PHASE_ORDER.get(t["phase"], 9), t["start"],
                              t["event_id"]))
    if not picks:
        raise RuntimeError("No non-Drillbox Track 3 clips for %s / %s" % (week, team))

    groups = (compilation_groups(picks) if merge_identical else
              [{"video_id": t["video_id"], "start": t["start"],
                "end": t["end"], "tags": [t]} for t in picks])
    clips = []
    for i, g in enumerate(groups, 1):
        items = g["tags"]
        first = items[0]
        if len(items) == 1:
            clips.append(out_dir / ("%s.mp4" % first["event_id"]))
            continue
        if dataset is None or source_root is None:
            raise RuntimeError("merging identical windows needs --data/--source "
                               "(dataset + CURRENT takes)")
        key = "|".join([g["video_id"], str(g["start"]), str(g["end"])]
                       + sorted(t["event_id"] for t in items))
        clip_path = out_dir / ("GROUP-%s.mp4"
                               % hashlib.sha1(key.encode("utf-8")).hexdigest()[:12])
        caption = Path(tmpdir) / ("comp-group-%02d.png" % i)
        src_name = first.get("source") or dataset[g["video_id"]]["source_name"]
        clip = dict(dataset[g["video_id"]], topic=topic)
        if not clip.get("date"):
            clip["date"] = source_date(source_root, src_name)
        make_group_caption(items, clip, week, caption)
        src = Path(source_root) / src_name
        if not src.exists():
            raise RuntimeError("CURRENT is missing source take: %s" % src)
        print("  GROUP %d: %s — %d players, one %.2fs cut"
              % (i, g["video_id"], len(items), first["seconds"]))
        encode_moment(src, clip_path, g["start"], first["seconds"], caption, crf)
        clips.append(clip_path)
    missing = [str(p) for p in clips if not p.exists()]
    if missing:
        raise RuntimeError("rendered moments missing:\n  " + "\n  ".join(missing))

    parts = []
    if intro_s > 0:
        png = Path(tmpdir) / "comp-intro.png"
        make_intro_card(png, week, team, topic)
        parts.append(encode_card(png, Path(tmpdir) / "comp-00-intro.mp4",
                                 intro_s, crf))
    dip = None
    if transition_s > 0:
        png = Path(tmpdir) / "comp-dip.png"
        make_transition_card(png, week, team)
        dip = encode_card(png, Path(tmpdir) / "comp-dip.mp4", transition_s, crf)
    for i, clip in enumerate(clips):
        parts.append(clip)
        if dip is not None and i < len(clips) - 1:
            parts.append(dip)
    # No outro card: the compilation ends on the last player clip.

    dst = out_dir / (filename or ("%s-week-compilation.mp4" % team))
    concat_parts(parts, dst)
    summary = [{"phase": g["tags"][0]["phase"], "start": g["start"],
                "end": g["end"], "seconds": g["tags"][0]["seconds"],
                "players": [t["player"] for t in g["tags"]],
                "video_id": g["video_id"], "tags": len(g["tags"]),
                "merged": len(g["tags"]) > 1} for g in groups]
    return dst, summary


def build_overview(team, tags, dataset, source_root, out_dir, week, topic,
                   crf, tmpdir, **kw):
    """Backward-compatible entry point; a week overview IS the compilation."""
    return build_compilation(team, tags, out_dir, week, topic, crf,
                             tmpdir, dataset=dataset, source_root=source_root,
                             **kw)


# --------------------------------------------------------------------------
# Weiyun staging (readable filenames; #drillbox rows are excluded)
# --------------------------------------------------------------------------
def safe_slug(text):
    s = re.sub(r"[^A-Za-z0-9]+", "-", str(text or "")).strip("-")
    return s or "Player"


def write_staging(wk, tags, overview_team, out_dir, stage_json, only=None):
    """Copy non-Drillbox moments + overview to readable Weiyun filenames.

    `only` is the set of newly rendered event_ids for a --new-only run. Every
    tag still consumes a slot in `used` so readable names stay deterministic,
    but only the newly rendered clips are copied into the staging manifest.
    """
    stage_dir = WEIYUN_ROOT / wk
    stage_dir.mkdir(parents=True, exist_ok=True)
    used, mapping = set(), {}
    for t in tags:
        if t["drillbox"]:
            continue
        src = out_dir / ("%s.mp4" % t["event_id"])
        if not src.exists():
            raise RuntimeError("rendered moment missing: %s" % src)
        first = (t["player"].split() or [""])[0]
        base = "%s-%s-%s-%s" % (wk, t["team"].replace("-", ""),
                                t["phase"], safe_slug(first))
        name, n = base + ".mp4", 2
        while name in used:
            name, n = "%s-%d.mp4" % (base, n), n + 1
        used.add(name)
        if only is not None and t["event_id"] not in only:
            continue
        dst = stage_dir / name
        if dst.resolve() != src.resolve():
            shutil.copy2(src, dst)
        mapping[t["event_id"]] = str(dst)
        print("  stage %-42s -> %s" % (t["event_id"], name))
    if overview_team:
        ov = out_dir / ("%s-week-compilation.mp4" % overview_team)
        if not ov.exists():
            raise RuntimeError("week compilation missing: %s" % ov)
        name = "%s-%s-WEEK-COMPILATION.mp4" % (wk, overview_team.replace("-", ""))
        dst = stage_dir / name
        if dst.resolve() != ov.resolve():
            shutil.copy2(ov, dst)
        mapping["overview"] = str(dst)
        print("  stage %-42s -> %s" % ("compilation", name))
    Path(stage_json).parent.mkdir(parents=True, exist_ok=True)
    Path(stage_json).write_text(
        json.dumps(mapping, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print("staging manifest -> %s (%d files)" % (stage_json, len(mapping)))
    return stage_json


# --------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--week", default="W13")
    ap.add_argument("--tags", default="", help="wNN-tags-tab.csv (defaults by week)")
    ap.add_argument("--data", default="", help="tagging/data/wNN-data.js (defaults by week)")
    ap.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    ap.add_argument("--out", type=Path, default=OUT_ROOT)
    ap.add_argument("--overview", default="U11-G",
                    help="team to build the week compilation for; empty = skip")
    ap.add_argument("--crf", type=int, default=28)
    ap.add_argument("--transition", type=float, default=TRANSITION_S,
                    help="split-second cut cue between clips (0 disables)")
    ap.add_argument("--intro", type=float, default=INTRO_S,
                    help="intro slate seconds (spec: exactly 1.3; 0 disables)")
    ap.add_argument("--stage-json", default="",
                    help="wNN-weiyun-staging.json (defaults to tools/data/)")
    ap.add_argument("--stage-only", action="store_true",
                    help="skip rendering; stage already-rendered clips for Weiyun")
    ap.add_argument("--compilation-only", action="store_true",
                    help="skip the per-tag render loop; rebuild the week "
                         "compilation from the already rendered clips")
    ap.add_argument("--new-only", action="store_true",
                    help="skip tags whose rendered clip already matches the "
                         "manifest; stage only newly rendered moments")
    ap.add_argument("--style", choices=("feedback", "plate"), default="feedback",
                    help="moment caption: feedback panels (default) or the legacy crest plate")
    ap.add_argument("--keep-duplicates", action="store_true",
                    help="compilation: do NOT merge tags with identical windows "
                         "(default: one clip per identical window, all names together)")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    caption_fn = make_feedback_caption if args.style == "feedback" else make_moment_caption

    wk = args.week.strip().upper()
    stage_json = (Path(args.stage_json) if args.stage_json else
                  REPO / "tools" / "data" / ("%s-weiyun-staging.json" % wk.lower()))
    tags_path = Path(args.tags) if args.tags else REPO / "tools" / "data" / ("%s-tags-tab.csv" % wk.lower())
    data_path = Path(args.data) if args.data else REPO / "tagging" / "data" / ("%s-data.js" % wk.lower())
    tags = load_tags(tags_path)
    if not tags:
        print("WEEK %s | no Track 3 PLAYER tags (Drillbox-only week) — nothing for Weiyun" % wk)
        Path(stage_json).parent.mkdir(parents=True, exist_ok=True)
        Path(stage_json).write_text("{}\n", encoding="utf-8")
        return
    dataset = load_dataset(data_path)
    source_root = Path(args.source)
    out_dir = Path(args.out) / wk
    topic = dataset[tags[0]["video_id"]].get("topic", "").split("—")[0].strip() or wk

    missing_ids = sorted({t["video_id"] for t in tags} - set(dataset))
    if missing_ids:
        raise RuntimeError("Tags reference clips missing from %s: %s"
                           % (data_path, ", ".join(missing_ids)))
    missing_src = sorted({dataset[t["video_id"]]["source_name"] for t in tags}
                         - {p.name for p in source_root.glob("*.mp4")})
    if missing_src:
        raise RuntimeError("CURRENT is missing source takes: %s" % ", ".join(missing_src))

    for t in tags:
        c = dataset[t["video_id"]]
        t["team"] = c["team"]
        t["source"] = c["source_name"]

    print("WEEK %s | topic %s | %d tags (%d #drillbox, %d Track 3) | source %s"
          % (wk, topic, len(tags), sum(1 for t in tags if t["drillbox"]),
             sum(1 for t in tags if not t["drillbox"]), source_root))
    overview_team = args.overview.strip()
    # WEEK COMPILATION RULE: no Drillbox cuts, only Track 3 player clips.
    ov_tags = [t for t in tags if t["team"] == overview_team
               and not t["drillbox"]] if overview_team else []
    ov_tags.sort(key=lambda t: (PHASE_ORDER.get(t["phase"], 9), t["start"],
                                t["event_id"]))
    if ov_tags:
        gs = compilation_groups(ov_tags) if not args.keep_duplicates else None
        if gs:
            print("IDENTICAL WINDOWS -> %d clip(s) from %d tags%s"
                  % (len(gs), len(ov_tags),
                     " | " + ", ".join("%d players @ %.1f–%.1fs" %
                                      (len(g["tags"]), g["start"], g["end"])
                                      for g in gs) if len(gs) < len(ov_tags) else ""))
    print("COMPILATION %s (%s) | %d player clips | Drillbox excluded "
          "(bare rows dropped at load, %d #drillbox player opt-ins dropped)"
          " | %.2f s transition | %s"
          % (overview_team or "(none)", squad_of(overview_team) or "-",
             len(ov_tags), sum(1 for t in tags if t["team"] == overview_team
                               and t["drillbox"]) if overview_team else 0,
             args.transition,
             ", ".join("%s %.1fs" % (t["phase"], t["seconds"]) for t in ov_tags)))
    if args.dry_run:
        for t in tags:
            print("  %-42s %-9s -> %-9s %6.2fs  %s" % (
                t["event_id"], t["t_start"], t["t_end"], t["seconds"], t["player"]))
        return

    if args.stage_only:
        if not out_dir.exists():
            raise RuntimeError("nothing rendered yet: %s" % out_dir)
        write_staging(wk, tags, overview_team, out_dir, stage_json)
        return

    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = Path(args.out) / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {
        "convention": "<FCG_TRACK3_ROOT>/rendered/<WEEK>/<event_id>.mp4",
        "description": "Track 3: every tagged moment with player + coach comment. LOCAL ONLY - never publish on the website.",
        "weeks": {}, "entries": {}, "overviews": {}}
    manifest.setdefault("entries", {})
    manifest.setdefault("overviews", {})
    manifest.setdefault("weeks", {})

    tmp = tempfile.TemporaryDirectory(prefix="fcg-moments-")
    total = 0
    new_ids = set()
    try:
        for i, t in enumerate([] if args.compilation_only else tags, 1):
            dst = out_dir / ("%s.mp4" % t["event_id"])
            prev = manifest["entries"].get(t["event_id"])
            unchanged = bool(
                args.new_only and dst.exists() and prev
                and prev.get("video_id") == t["video_id"]
                and prev.get("player_id") == t["player_id"]
                and abs(float(prev.get("start", -1)) - t["start"]) < 0.01
                and abs(float(prev.get("seconds", -1)) - t["seconds"]) < 0.05
                and (prev.get("comment") or "") == (t["comment"] or ""))
            if unchanged:
                print("  [skip %2d/%d] %-42s already rendered" %
                      (i, len(tags), t["event_id"]))
                continue
            caption = Path(tmp.name) / ("caption-%02d.png" % i)
            # Full clip metadata lets the caption resolve the real shoot date;
            # topic stays the short code for both caption styles.
            clip_meta = dict(dataset[t["video_id"]], topic=topic)
            if not clip_meta.get("date"):
                clip_meta["date"] = source_date(source_root, t["source"])
            caption_fn(t, clip_meta, wk, caption)
            src = source_root / t["source"]
            print("  [%2d/%d] %-42s %6.2fs  %s" % (
                i, len(tags), t["event_id"], t["seconds"], t["player"]))
            encode_moment(src, dst, t["start"], t["seconds"], caption, args.crf)
            seconds, size = duration_of(dst), dst.stat().st_size
            total += size
            manifest["entries"][t["event_id"]] = {
                "week": wk, "team": t["team"], "phase": t["phase"],
                "player": t["player"], "player_id": t["player_id"],
                "reviewer": t["reviewer"], "comment": t["comment"],
                "observations": t["observations"],
                "confirmation": t["confirmation"],
                "video_id": t["video_id"], "source": t["source"],
                "t_start": t["t_start"], "t_end": t["t_end"],
                "start": t["start"], "seconds": round(seconds, 2),
                "bytes": size, "file": "%s/%s.mp4" % (wk, dst.name),
                "sha": sha(dst), "drillbox": t["drillbox"],
                "caption_style": args.style,
                "plate": "Track3-BG.png" if _plate() is not None else "classic",
                "updated": dt.date.today().isoformat(),
            }
            new_ids.add(t["event_id"])
            print("       -> %.1f s, %.1f MB" % (seconds, size / 1048576))

        if ov_tags:
            print("  building %s week compilation (%d player clips, Drillbox excluded) ..."
                  % (overview_team, len(ov_tags)))
            ov, groups = build_overview(overview_team, ov_tags, dataset,
                                        source_root, out_dir, wk, topic,
                                        args.crf, tmp.name,
                                        transition_s=args.transition,
                                        intro_s=args.intro,
                                        squad=squad_of(overview_team),
                                        merge_identical=not args.keep_duplicates)
            seconds, size = duration_of(ov), ov.stat().st_size
            total += size
            manifest["overviews"]["%s/%s" % (wk, overview_team)] = {
                "week": wk, "team": overview_team,
                "squad": squad_of(overview_team),
                "file": "%s/%s" % (wk, ov.name), "sha": sha(ov),
                "seconds": round(seconds, 2), "bytes": size,
                "tags": len(ov_tags), "moments": len(groups),
                "merged_windows": sum(1 for g in groups if g.get("merged")),
                "drillbox_excluded": True,
                "transition_s": args.transition,
                "intro_s": args.intro, "outro_s": 0,
                "players": sorted({t["player"] for t in ov_tags}),
                "windows": [{"phase": g["phase"], "start": g["start"],
                             "end": g["end"], "seconds": g["seconds"],
                             "players": g["players"]} for g in groups],
                "updated": dt.date.today().isoformat(),
            }
            print("       -> %s  %.1f s, %.1f MB" % (ov.name, seconds, size / 1048576))
    finally:
        tmp.cleanup()

    manifest["updated"] = dt.datetime.now().isoformat(timespec="seconds")
    manifest["weeks"][wk] = {
        "topic": topic, "clips": len(tags),
        "overviews": 1 if ov_tags else 0,
        "bytes": total, "updated": dt.date.today().isoformat()}
    Path(args.out).mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                             encoding="utf-8")
    print("total %.1f MB in %s | manifest -> %s"
          % (total / 1048576, out_dir, manifest_path))
    write_staging(wk, tags, overview_team, out_dir, stage_json,
                  only=new_ids if args.new_only else None)


if __name__ == "__main__":
    main()
