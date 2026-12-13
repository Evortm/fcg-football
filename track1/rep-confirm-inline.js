/* Inline W15 rep confirmation INSIDE the drill's rate modal (U7-style).
   Additive layer over rep-check.js: rep-check.js still owns the U7-D1
   RepCheck, this script owns every other cell where GPT preselected reps.

   Reads window.FCG_W15_PROPOSED + window.FCG_W15_CONFIRMED (published truth).
   Human decisions are written to the app's existing PRIVATE cloud store
   (fcg_rep_decisions) through the vendored cloud SDK; localStorage is only an
   offline cache. WorkBuddy's local exchange agent pulls those decisions every
   60 s and writes them to Codex's inbox (contract v1.0 §13.1). No public API,
   no weekfile, Tags tab, video upload or schema writes.
   P1..P3 start-position markers are draggable on the decoded video rectangle.

   Matching is generic: modal title "TEAM · SHEET · A2 W15 · D1 · Drill 1"
   -> normalized team key + drill + topic/week -> a video in FCG_W15_PROPOSED.
   Import more proposals and their cells light up automatically.

   U7 parity: Success / Fail / Unclear / Incomplete per rep, editable IN/OUT
   windows, IN/OUT = video, a live coloured border that follows the playhead,
   Border ON/OFF and a ✓ confirmation tick. Plus: click-through to other ages
   and other drills without closing the modal, and player tagging with the
   SAME roster list as /tagging (assignment only, never a player rating).

   v1.2 §3.1/§3.2/§3.3 (step a): a player pick is ALWAYS tag_status=proposed.
   Only Easy's explicit "Approve links" on a selected set promotes a link to
   confirmed, with one approval event per link carrying link_revision. Reopen /
   Reject bump link_revision and clear the approval. No duplicate player within
   one rep_key. Legacy localStorage entries (no tag_status) stay readable. */
(function () {
  "use strict";
  var D = window.FCG_W15_PROPOSED, C = window.FCG_W15_CONFIRMED || { keys: [] };
  var G = window.W15_GRID || {}, RR = window.FCG_REP_REVIEW || {};
  /* §9.4: positions, roles and phases come from the generated scope config. */
  var S = window.FCG_SCOPE || {}, PID = S.positionIds || [],
      RBP = S.roleByPosition || {}, PBR = S.positionByRole || {},
      PRANGE = S.positionRange || "",
      POSALT = PID.join("|"), ROLEALT = Object.keys(PBR).join("|");
  /* Default rep-first workspace: training-group rosters per grid cell, and an
     OPTIONAL private AI-hint map (predictions.csv is never published here). */
  var CELLS = window.FCG_W15_CELL_ROSTERS || {}, AI = window.FCG_W15_AI_HINTS || null;
  var modal = document.getElementById("modal");
  var title = document.getElementById("m-title");
  var host = document.getElementById("m-reps");
  var whoEl = document.getElementById("mwho");
  if (!D || !C || !modal || !title || !host) return;

  var KEY = "fcg.w15repconfirm.v1.W15";
  var OWNER = D.approval_owner || "Easy";
  var OUT = RR.outcomes || ["Success", "Fail", "Unclear", "Incomplete"];
  /* Clear, named colours only. One border colour per repetition, exactly like
     the U7 RepCheck; never a gradient and never a 20-shade picker. */
  var COLORS = [
    { name: "Red", hex: "#FF4D5E" }, { name: "Orange", hex: "#FF9F1C" },
    { name: "Yellow", hex: "#FFE04B" }, { name: "Green", hex: "#4BD07A" },
    { name: "Blue", hex: "#4A7DFF" }, { name: "Purple", hex: "#A06BE8" },
    { name: "Pink", hex: "#F472C0" }, { name: "White", hex: "#F2F6FA" }
  ];
  var state = load(), flash = "", curVideo = null, liveChip = null;
  /* ---------- private cloud decision store (contract v1.0 §13.1) ---------- */
  var CFG = window.W15_PUBLIC_CONFIG || null, db = null, syncOK = false, syncMsg = "OFFLINE";
  var TABLE = "fcg_rep_decisions", pendingSync = {}, syncTimer = null, syncing = false;
  var OWNER_DECISIONS = D.approval_owner || "Easy";

  function load() {
    var s = {};
    try { s = JSON.parse(localStorage.getItem(KEY) || "{}") || {}; } catch (e) { s = {}; }
    return { reviewer: s.reviewer || "Easy", approved: s.approved || {},
      times: s.times || {}, border: s.border !== false, selected: s.selected || "",
      outcomes: s.outcomes || {}, players: s.players || {},
      draftPlayers: s.draftPlayers || {},
      positions: s.positions || {}, markers: s.markers !== false, synced: s.synced || {} };
  }
  function save() {
    state.reviewer = who();
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) {}
  }
  function setSync(msg, ok) { syncOK = !!ok; syncMsg = msg; }
  function initSync() {
    if (!window.WorkBuddyCloud || !CFG) { setSync("OFFLINE · config missing", false); return; }
    try {
      var cloud = WorkBuddyCloud.createWorkBuddyCloud({
        endpoint: CFG.endpoint, oauthRelayBaseUrl: CFG.oauthRelayBaseUrl,
        publishableKey: CFG.publishableKey
      });
      db = cloud.database;
      pullDecisions(true);
      setInterval(function () { pullDecisions(false); }, 5000);
    } catch (e) { setSync("OFFLINE · cloud SDK error", false); }
  }
  function decisionKey(channel, k) { return channel + "|" + k; }
  /* One upsert per decision key; last writer wins by updated_at. An optional
     shared timestamp keeps a link + its approval event revision-consistent. */
  function record(channel, repKey, startKey, payload, statuses, at) {
    var dk = decisionKey(channel, startKey || repKey);
    var row = {
      decision_key: dk, week: D.week, topic: D.topic, rep_key: repKey,
      start_key: startKey || null, channel: channel,
      review_status: (statuses && statuses.review_status) || null,
      tag_status: (statuses && statuses.tag_status) || null,
      assessment_status: (statuses && statuses.assessment_status) || null,
      payload: payload, actor: who(), updated_at: at || new Date().toISOString()
    };
    pendingSync[dk] = row;
    if (syncTimer) clearTimeout(syncTimer);
    syncTimer = setTimeout(flushSync, 350);
    if (!db) setSync("OFFLINE · decision kept locally", false);
    return row;
  }
  async function flushSync() {
    if (!db || syncing) return;
    syncing = true;
    var rows = Object.keys(pendingSync).map(function (k) { return pendingSync[k]; });
    pendingSync = {};
    try {
      for (var i = 0; i < rows.length; i++) {
        var q = db.from(TABLE).upsert(rows[i], { onConflict: "decision_key" });
        var res = q.select ? await q.select() : await q;
        if (res.error) throw res.error;
        state.synced[rows[i].decision_key] = rows[i].updated_at;
      }
      setSync("LIVE · " + rows.length + " decision" + (rows.length === 1 ? "" : "s") +
        " synced " + new Date().toLocaleTimeString(), true);
      save();
    } catch (e) {
      rows.forEach(function (r) { pendingSync[r.decision_key] = r; });
      setSync("SAVE FAILED · " + String((e && (e.message || e.code)) || e).slice(0, 60), false);
    } finally { syncing = false; if (flash === "") render(); }
  }
  function newer(row) {
    var k = row.decision_key, local = state.synced[k];
    return !local || new Date(row.updated_at) > new Date(local);
  }
  function applyDecision(row) {
    var x = row.payload || {}, k = row.rep_key, sk = row.start_key;
    if (row.channel === "rep_window") {
      if (x.review_status === "confirmed") state.approved[k] = {
        key: k, video_id: x.video_id, cycle_id: x.cycle_id, revision: x.revision,
        rep_id: x.rep_id, confirmed_by: OWNER_DECISIONS,
        confirmed_at: x.confirmed_at || row.updated_at, review_status: "confirmed" };
      else state.approved[k] = { key: k, review_status: "proposed" };
      if (x.edited) state.times[k] = { start: x.window_start_s, end: x.window_end_s,
        edited_by: row.actor, edited_at: row.updated_at };
      else delete state.times[k];
      if (x.outcome) state.outcomes[k] = { outcome: x.outcome, set_by: row.actor,
        set_at: row.updated_at };
      else delete state.outcomes[k];
    } else if (row.channel === "player_tag" && sk) {
      /* §10.2 dual-read: old rows have no tag_status / link_revision. A stale
         tag row must never overwrite a newer local approval state. */
      var curTag = state.players[sk];
      var revTag = Number(x.link_revision) || 0;
      if (!(curTag && (Number(curTag.link_revision) || 0) > revTag)) {
        state.players[sk] = {
          player_id: x.player_id || "",
          tag_status: x.tag_status || "proposed",
          link_revision: revTag || (curTag ? (Number(curTag.link_revision) || 0) : 0),
          link_approved_by: (curTag && curTag.tag_status === "confirmed" &&
            x.tag_status === "confirmed") ? (curTag.link_approved_by || "") : "",
          link_approved_at: (curTag && curTag.tag_status === "confirmed" &&
            x.tag_status === "confirmed") ? (curTag.link_approved_at || "") : "",
          tagged_by: row.actor, tagged_at: row.updated_at
        };
      }
    } else if (row.channel === "link_approval" && sk && x.target === "player_tag") {
      /* §3.2: confirmed is ONLY produced by this separate approval event. */
      var l = state.players[sk];
      var revApp = Number(x.link_revision) || 0;
      if (l && revApp >= (Number(l.link_revision) || 0)) {
        l.link_revision = revApp;
        if (x.action === "approve" && x.approved_by === OWNER_DECISIONS) {
          l.tag_status = "confirmed";
          l.link_approved_by = OWNER_DECISIONS;
          l.link_approved_at = x.approved_at || row.updated_at;
        } else if (x.action === "reopen" || x.action === "reject") {
          l.tag_status = x.action === "reject" ? "rejected" : "proposed";
          l.link_approved_by = ""; l.link_approved_at = "";
        }
      }
    } else if (row.channel === "start_position" && sk) {
      state.positions[sk] = { x_norm: x.x_norm, y_norm: x.y_norm,
        edited_by: row.actor, edited_at: row.updated_at };
    }
    state.synced[row.decision_key] = row.updated_at;
  }
  async function pullDecisions(first) {
    if (!db) return;
    try {
      var res = await db.from(TABLE).select("*").eq("week", D.week).eq("topic", D.topic);
      if (res.error) throw res.error;
      var rows = res.data || [], n = 0;
      /* A tag row and its approval event can arrive in any order; apply the
         chain oldest-first so a newer revision always wins. */
      rows.sort(function (a, b) {
        return String(a.updated_at || "").localeCompare(String(b.updated_at || ""));
      });
      rows.forEach(function (r) { if (newer(r)) { applyDecision(r); n++; } });
      if (n) { save(); render(); }
      setSync("LIVE · " + rows.length + " decisions in shared store", true);
    } catch (e) {
      setSync("OFFLINE · " + String((e && (e.message || e.code)) || e).slice(0, 60), false);
    }
    if (first) render();
  }
  function repWindowPayload(k) {
    var r = repByKey(k), a = state.approved[k], w = r ? win(r) : null;
    return {
      video_id: r ? r.video_id : "", cycle_id: r ? r.cycle_id : "",
      revision: r ? r.revision : "", rep_id: r ? r.rep_id : "",
      review_status: localConfirmed(k) ? "confirmed" : "proposed",
      confirmed_at: a ? a.confirmed_at : "", outcome: outcomeOf(k),
      edited: r ? edited(r) : false,
      window_start_s: w ? w.start : null, window_end_s: w ? w.end : null,
      original_start_s: r ? Number(r.window_start_s) : null,
      original_end_s: r ? Number(r.window_end_s) : null,
      original: { window_start_s: r ? Number(r.window_start_s) : null },
      new: { window_start_s: w ? w.start : null }
    };
  }
  function recordRep(k) {
    record("rep_window", k, null, repWindowPayload(k),
      { review_status: localConfirmed(k) ? "confirmed" : "proposed",
        assessment_status: outcomeOf(k) ? "assessed" : "unassessed" });
  }
  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function norm(s) { return String(s == null ? "" : s).toUpperCase().replace(/[^A-Z0-9]/g, ""); }
  function who() { return whoEl ? (whoEl.value || "Easy") : "Easy"; }
  function isOwner() { return who() === OWNER; }
  function fmt(t) {
    var n = Math.round((Number(t) || 0) * 10) / 10;
    var m = Math.floor(n / 60), sec = Math.round((n - m * 60) * 10) / 10;
    var whole = Math.floor(sec);
    return m + ":" + ("0" + whole).slice(-2) + (sec % 1 ? "." + Math.round((sec % 1) * 10) : "");
  }
  /* m:ss, m:ss.d or plain seconds (comma decimals accepted) -> tenths */
  function parseTime(raw) {
    var s = String(raw == null ? "" : raw).trim().replace(",", ".");
    if (!s) return null;
    var m = /^(\d+):([0-5]?\d(?:\.\d+)?)$/.exec(s);
    var n = m ? (Number(m[1]) * 60 + Number(m[2])) :
      (/^\d+(?:\.\d+)?$/.test(s) ? Number(s) : NaN);
    return isFinite(n) ? Math.round(n * 10) / 10 : null;
  }
  function published() { var o = {}; (C.keys || []).forEach(function (k) { o[k] = 1; }); return o; }
  function localConfirmed(k) {
    var a = state.approved[k]; return !!a && a.review_status === "confirmed";
  }
  function repByKey(k) {
    for (var i = 0; i < D.reps.length; i++) if (D.reps[i].key === k) return D.reps[i];
    return null;
  }
  function titleParts() {
    return (title.textContent || "").split("\u00b7").map(function (s) { return s.trim(); });
  }
  /* "Whatever drill I open": derive the active video from the modal title. */
  function matchVideo() {
    if (!modal.classList.contains("on")) return null;
    var p = titleParts();
    if (p[2] !== (D.topic + " " + D.week)) return null;
    var team = norm(p[0]), drill = p[3];
    for (var i = 0; i < D.videos.length; i++) {
      var v = D.videos[i];
      if (norm(v.team) === team && String(v.drill) === drill) return v;
    }
    return null;
  }
  function repsFor(v) {
    return v ? D.reps.filter(function (r) { return r.video_id === v.video_id; }) : [];
  }
  /* Every cell gets the U7-style rep-first workspace by default, even when
     Codex has not (yet) delivered a validated batch for it. Such a cell has
     NO reps: the empty state is explicit, no windows are invented and no
     decision is written to the private store. */
  function defaultVideo() {
    if (!modal.classList.contains("on")) return null;
    var p = titleParts();
    if (p[2] !== (D.topic + " " + D.week)) return null;
    var tm = gridTeams().filter(function (t) { return norm(t.key) === norm(p[0]); })[0];
    var drill = p[3] || "";
    if (!tm || phases().indexOf(drill) < 0) return null;
    var cell = (CELLS.cells || {})[tm.key + "|" + drill] || {};
    return {
      video_id: "PENDING-" + D.week + "-" + D.topic + "-" + norm(tm.key) + "-" + drill,
      team: p[0], drill: drill, cycle_id: "", revision: 1,
      roster: cell.roster || [], roster_group: cell.group || tm.group || "",
      roster_session: cell.session || "", hasVideo: cell.hasVideo !== false,
      virtual: true
    };
  }
  /* U7-D1 keeps its own RepCheck ledger; never clobber that pane. */
  function activeVideo() {
    if (repCheckActive()) return null;
    return matchVideo() || defaultVideo();
  }
  /* AI predictions are a SEPARATE channel (contract §4.4 / §9.4): shown as a
     hint only, never preselected and never written as an official outcome.
     The map comes from the private store, never from the published site data. */
  function aiHint(k) {
    if (!AI || !AI.hints) return "";
    var h = AI.hints[k];
    if (!h || h.abstained || !h.predicted_outcome) return "";
    return '<span class="rc-ai" title="AI prediction (not an assessment)">' +
      esc("AI " + h.predicted_outcome) +
      (h.confidence ? " " + Number(h.confidence).toFixed(2) : "") + '</span>';
  }
  function video() { return modal.querySelector("#m-media video"); }
  function phases() { return G.phases || S.phases || []; }
  function gridTeams() { return G.teams || []; }
  function phaseTeams(ph) {
    var p = G.parts && G.parts[ph]; return (p && p.teams) || gridTeams();
  }
  function teamIndex() {
    var key = norm(titleParts()[0]);
    var t = gridTeams();
    for (var i = 0; i < t.length; i++) if (norm(t[i].key) === key) return i;
    return -1;
  }
  function phaseIndex() { return phases().indexOf(titleParts()[3]); }
  function preselects(ph, ti) {
    var t = gridTeams()[ti]; if (!t) return 0;
    return D.videos.filter(function (v) {
      return norm(v.team) === norm(t.key) && String(v.drill) === ph;
    }).reduce(function (n, v) {
      return n + D.reps.filter(function (r) { return r.video_id === v.video_id; }).length;
    }, 0);
  }
  /* The U7-D1 cycle is owned by rep-check.js; never clobber its pane when a
     mutation batch arrives while our marker is still set (see navigate()). */
  function repCheckActive() {
    var c = RR.import_contract || {}, row = c.training_row || {}, p = titleParts();
    return modal.classList.contains("on") && row.team_key &&
      p[0] === row.team_key && p[2] === (RR.topic + " " + RR.week) &&
      p[3] === c.drill_id;
  }
  /* Click-through: reuse the page's OWN controls (no duplicated state).
     Closing and reopening must be separate tasks, otherwise MutationObserver
     batches the two states and rep-check.js cannot claim the U7 pane. */
  function navigate(pi, ti) {
    var pb = document.querySelector('#qparts .qpart[data-p="' + pi + '"]');
    if (pb && !pb.classList.contains("on")) pb.click();       // setPart + applyPhase
    var cl = document.getElementById("m-close"); if (cl) cl.click();
    setTimeout(function () {
      var cell = document.querySelector('.cell[data-i="' + ti + '"] .rate') ||
        document.querySelector('.cell[data-i="' + ti + '"]');
      if (cell) cell.click();                                 // openModal(ti)
    }, 0);
  }
  /* Colour per repetition within the opened drill: #1 is always Red, then the
     clear palette cycles. Same drill always gets the same colours. */
  function colorOf(r) {
    var reps = D.reps.filter(function (x) { return x.video_id === r.video_id; });
    return COLORS[reps.indexOf(r) % COLORS.length];
  }
  function win(r) {
    var t = state.times[r.key];
    return t ? { start: t.start, end: t.end } :
      { start: Number(r.window_start_s), end: Number(r.window_end_s) };
  }
  function edited(r) {
    var w = win(r);
    return Math.abs(w.start - Number(r.window_start_s)) > 0.001 ||
      Math.abs(w.end - Number(r.window_end_s)) > 0.001;
  }
  function nEdited() { return D.reps.filter(edited).length; }
  function outcomeOf(k) { var o = state.outcomes[k]; return o ? o.outcome : ""; }
  function playerOf(sk) {
    var p = state.players[sk];
    if (!p) {  // tolerate the legacy `...|role_hint` key in old localStorage
      var m = new RegExp("^(.*)\\|(" + POSALT + ")$").exec(sk || "");
      var legacy = m ? m[1] + "|" + RBP[m[2]] : null;
      if (legacy) p = state.players[legacy];
      if (!p) p = state.players[(sk || "").replace(new RegExp("\\|(" + ROLEALT + ")$"),
        function (x) { return "|" + PBR[x.slice(1)]; })];
    }
    return p && p.tag_status !== "rejected" ? (p.player_id || "") : "";
  }
  /* ---------- v1.2 §3.1-§3.3: link state, dedupe, explicit approval ------- */
  function linkOf(sk) { return state.players[sk] || null; }
  function linkStatus(sk) {
    var l = linkOf(sk);
    return l ? (l.tag_status || "proposed") : "proposed";
  }
  function linkRevision(sk) {
    var l = linkOf(sk); return l ? (Number(l.link_revision) || 0) : 0;
  }
  function duplicatePlayerInRep(repKey, pid, exceptSk) {
    if (!pid || !repKey) return false;
    return (D.starts || []).some(function (s) {
      var other = s.start_key || s.key;
      return s.rep_key === repKey && other !== exceptSk && playerOf(other) === pid;
    });
  }
  function playersUsedInRep(repKey, exceptSk) {
    var used = {};
    (D.starts || []).forEach(function (s) {
      var other = s.start_key || s.key, pid = playerOf(other);
      if (s.rep_key === repKey && other !== exceptSk && pid) used[pid] = 1;
    });
    return used;
  }
  function recordLink(sk, l, at) {
    var s = startByStartKey(sk) || {};
    return record("player_tag", s.rep_key || "", sk, {
      player_id: l.player_id || "", player_key: l.player_key || "",
      position_id: s.position_id || s.track_id, role_hint: s.role_hint || "",
      video_id: s.video_id, tag_status: l.tag_status || "proposed",
      link_revision: l.link_revision,
      link_approved_by: l.link_approved_by || "",
      link_approved_at: l.link_approved_at || "",
      tagged_by: l.tagged_by || "", tagged_at: l.tagged_at || "",
      new: { player_id: l.player_id || "" }
    }, { tag_status: l.tag_status || "proposed" }, at);
  }
  function selectedLinkKeys() {
    var out = [], boxes = host.querySelectorAll(".rc-linkpick:checked");
    for (var i = 0; i < boxes.length; i++) out.push(boxes[i].getAttribute("data-start"));
    return out;
  }
  function approveLinks() {
    if (!isOwner()) {
      note("Only " + OWNER + " can approve player links (v1.2 §3.2). Current reviewer: " + who() + ".");
      return;
    }
    var keys = selectedLinkKeys().filter(function (sk) {
      var l = linkOf(sk);
      return l && l.player_id && l.tag_status !== "rejected";
    });
    if (!keys.length) { note("Select one or more linked " + PRANGE + " positions to approve."); return; }
    var at = new Date().toISOString();
    keys.forEach(function (sk) {
      var l = linkOf(sk), s = startByStartKey(sk) || {};
      l.tag_status = "confirmed";
      l.link_approved_by = OWNER;
      l.link_approved_at = at;
      /* One approval event per link, never implied by rep confirmation or save. */
      record("link_approval", s.rep_key || "", sk, {
        target: "player_tag", action: "approve", start_key: sk,
        player_id: l.player_id, player_key: l.player_key || "",
        link_revision: l.link_revision, approved_by: OWNER, approved_at: at
      }, { tag_status: "confirmed" }, at);
      recordLink(sk, l, at);
    });
    save();
    note(keys.length + " link" + (keys.length === 1 ? "" : "s") + " approved by " + OWNER +
      " · each has its own approval event, revision pinned (Copy tags = fallback)");
  }
  function changeLinks(mode) {
    if (!isOwner()) { note("Only " + OWNER + " can reopen or reject player links."); return; }
    var keys = selectedLinkKeys();
    if (!keys.length) { note("Select one or more " + PRANGE + " positions first."); return; }
    var at = new Date().toISOString(), n = 0;
    keys.forEach(function (sk) {
      var l = linkOf(sk), s = startByStartKey(sk) || {};
      if (!l) return;
      l.link_revision = (Number(l.link_revision) || 0) + 1;
      l.link_approved_by = ""; l.link_approved_at = "";
      l.tag_status = mode === "reject" ? "rejected" : "proposed";
      record("link_approval", s.rep_key || "", sk, {
        target: "player_tag", action: mode, start_key: sk,
        player_id: l.player_id || "", player_key: l.player_key || "",
        link_revision: l.link_revision, approved_by: "", approved_at: "",
        reason: "link " + mode + " by " + who(), at: at
      }, { tag_status: l.tag_status }, at);
      recordLink(sk, l, at);
      n++;
    });
    save();
    note(n + " link" + (n === 1 ? "" : "s") + " " + (mode === "reject" ? "rejected" : "reopened") +
      " · revision bumped, earlier approval no longer current");
  }
  function startsFor(r) {
    return (D.starts || []).filter(function (s) { return s.rep_key === r.key; });
  }
  function roster() { return curVideo ? (curVideo.roster || []) : []; }
  function nTagged() {
    return (D.starts || []).filter(function (s) { return !!playerOf(s.start_key || s.key); }).length;
  }
  function nConfirmedLinks() {
    return (D.starts || []).filter(function (s) {
      return linkStatus(s.start_key || s.key) === "confirmed";
    }).length;
  }

  function confirmOne(k, on) {
    if (!isOwner()) { note("Only " + OWNER + " can confirm repetitions. Current reviewer: " + who() + "."); return; }
    var r = repByKey(k);
    if (!r) return;
    if (on) state.approved[k] = {
      key: k, video_id: r.video_id, cycle_id: r.cycle_id, revision: r.revision,
      rep_id: r.rep_id, confirmed_by: OWNER, confirmed_at: new Date().toISOString(),
      review_status: "confirmed"
    };
    else if (state.approved[k]) state.approved[k].review_status = "proposed";
    save(); recordRep(k);
    note((on ? "Confirmed" : "Unconfirmed") + " REP #" + r.rep_id + " (" + r.video_id + "). " +
      "Synced automatically to Codex via the private store (Copy confirmations = fallback).");
  }
  function confirmAll() {
    if (!isOwner()) { note("Only " + OWNER + " can confirm repetitions."); return; }
    var n = 0;
    repsFor(curVideo).forEach(function (r) {
      if (localConfirmed(r.key)) return;
      state.approved[r.key] = {
        key: r.key, video_id: r.video_id, cycle_id: r.cycle_id, revision: r.revision,
        rep_id: r.rep_id, confirmed_by: OWNER, confirmed_at: new Date().toISOString(),
        review_status: "confirmed"
      };
      n++;
      recordRep(r.key);
    });
    save();
    note(n + " repetitions confirmed for " + (curVideo ? curVideo.team : "this drill") +
      " · syncing to the private store and Codex automatically.");
  }
  /* Identical envelope + rows to rep-confirm.html, so the same importer works.
     "outcome" is additive: the U7-style Success/Fail/Unclear/Incomplete pick. */
  function confirmedRows() {
    return D.reps.filter(function (r) { return localConfirmed(r.key); }).map(function (r) {
      var a = state.approved[r.key];
      return {
        key: r.key, video_id: r.video_id, cycle_id: r.cycle_id, revision: r.revision,
        rep_id: r.rep_id, confirmed_by: a.confirmed_by, confirmed_at: a.confirmed_at,
        review_status: "confirmed", outcome: outcomeOf(r.key)
      };
    });
  }
  function exportJson() {
    return JSON.stringify({
      source: "W15 review site · rep-confirm.html · Copy confirmations",
      channel: "Copy confirmations (W15 review app)",
      approval_owner: OWNER,
      exported_at: new Date().toISOString(),
      confirmations: confirmedRows()
    }, null, 2);
  }
  /* Window corrections travel like U7's "Copy times": WorkBuddy reruns the
     proposals generator and publishes both deployments. */
  function correctionRows() {
    return D.reps.filter(edited).map(function (r) {
      var w = win(r), t = state.times[r.key] || {};
      return {
        key: r.key, video_id: r.video_id, cycle_id: r.cycle_id, revision: r.revision,
        rep_id: r.rep_id, window_start_s: w.start, window_end_s: w.end,
        original_start_s: Number(r.window_start_s), original_end_s: Number(r.window_end_s),
        edited_by: t.edited_by || OWNER, edited_at: t.edited_at || ""
      };
    });
  }
  function timesJson() {
    return JSON.stringify({
      source: "W15 review site · rate modal · Copy times",
      channel: "Copy times (W15 review app)",
      approval_owner: OWNER,
      exported_at: new Date().toISOString(),
      corrections: correctionRows()
    }, null, 2);
  }
  /* Player tags use the SAME training-group roster + the same 3 role slots as
     /tagging's TEAMLIST (List session filtered by the clip's group). Kids from
     one group can play matches in different teams. */
  function playerRows() {
    return (D.starts || []).filter(function (s) { return !!playerOf(s.start_key || s.key); }).map(function (s) {
      var sk = s.start_key || s.key, t = state.players[sk] || {}, r = repByKey(s.rep_key) || {};
      return {
        key: sk, rep_key: s.rep_key, video_id: s.video_id || r.video_id,
        cycle_id: r.cycle_id || "", revision: r.revision || "",
        rep_id: s.rep_id || r.rep_id || "",
        role_hint: s.role_hint || "", track_id: s.track_id || "",
        start_key: sk, player_id: t.player_id,
        tagged_by: t.tagged_by || OWNER, tagged_at: t.tagged_at || "",
        tag_status: t.tag_status || "proposed",
        link_revision: Number(t.link_revision) || 0,
        link_approved_by: t.link_approved_by || "",
        link_approved_at: t.link_approved_at || ""
      };
    });
  }
  function tagsJson() {
    return JSON.stringify({
      source: "W15 review site · rate modal · Copy tags",
      channel: "Copy tags (W15 review app)",
      approval_owner: OWNER,
      exported_at: new Date().toISOString(),
      corrections: correctionRows(),
      player_tags: playerRows()
    }, null, 2);
  }
  function copy(text, label) {
    function fallback() {
      var t = document.createElement("textarea"); t.value = text;
      document.body.appendChild(t); t.select();
      try { document.execCommand("copy"); note(label); }
      catch (e) { note("Clipboard blocked — use the full table / Download JSON instead."); }
      t.parentNode.removeChild(t);
    }
    if (navigator.clipboard && navigator.clipboard.writeText)
      navigator.clipboard.writeText(text).then(function () { note(label); }, fallback);
    else fallback();
  }
  function note(s) { flash = s; render(); }

  /* ---------- local window editing (proposals, never the published data) --- */
  function setTime(k, which, raw) {
    var r = repByKey(k);
    if (!r) return;
    var n = parseTime(raw);
    if (n === null) { note("Use m:ss, m:ss.d or seconds (e.g. 0:36.4)"); return; }
    var w = win(r), v = D.videos.filter(function (x) { return x.video_id === r.video_id; })[0];
    var max = v ? Number(v.duration_s) : 170;
    n = Math.max(0, Math.min(n, max));
    if (which === "start" && n >= w.end) { note("IN must be before OUT (" + fmt(w.end) + ")"); return; }
    if (which === "end" && n <= w.start) { note("OUT must be after IN (" + fmt(w.start) + ")"); return; }
    state.times[k] = { start: which === "start" ? n : w.start, end: which === "end" ? n : w.end,
      edited_by: who(), edited_at: new Date().toISOString() };
    state.selected = k;
    save(); recordRep(k);
    note("#" + r.rep_id + " " + (which === "start" ? "IN" : "OUT") + " \u2192 " + fmt(n) +
      " \u00b7 all " + PRANGE + " coordinates of this rep need re-validation (Copy times = fallback)");
  }
  function setOutcome(k, raw) {
    var r = repByKey(k); if (!r) return;
    var v = String(raw || "");
    if (v && OUT.indexOf(v) < 0) { note("Unknown outcome"); return; }
    if (v) state.outcomes[k] = { outcome: v, set_by: who(), set_at: new Date().toISOString() };
    else delete state.outcomes[k];
    state.selected = k; save(); recordRep(k);
    note("REP #" + r.rep_id + " \u2192 " + (v || "\u21ba proposed (Unclear)") +
      " \u00b7 synced automatically");
  }
  function setPlayer(sk, pid) {
    var s = startByStartKey(sk);
    if (!s) return;
    sk = s.start_key || s.key;
    var ok = !pid || roster().some(function (p) { return p.id === pid; });
    if (!ok) { note("Player is not in this training group's /tagging list"); render(); return; }
    /* §3.3: one player_key per rep_key, across all positions. */
    if (pid && duplicatePlayerInRep(s.rep_key, pid, sk)) {
      note("This player is already linked to another " + PRANGE +
        " position in REP #" + s.rep_id + " (v1.2 §3.3 — no duplicates within a rep)");
      render(); return;
    }
    var prev = linkOf(sk);
    if (prev && (prev.player_id || "") === (pid || "") &&
        (prev.tag_status || "proposed") === "proposed") return;
    /* §3.2: a pick is a PROPOSAL. Any change clears an earlier approval and
       bumps link_revision, so old ratings can never silently follow. */
    var at = new Date().toISOString();
    state.players[sk] = {
      player_id: pid || "", player_key: (prev && prev.player_key) || "",
      tag_status: "proposed", link_revision: linkRevision(sk) + 1,
      link_approved_by: "", link_approved_at: "",
      tagged_by: who(), tagged_at: at
    };
    state.selected = s.rep_key; save();
    recordLink(sk, state.players[sk], at);
    var name = pid ? (roster().filter(function (p) { return p.id === pid; })[0] || {}).name : "\u2014";
    note((s.position_id || s.track_id || s.role_label) + " \u2192 " + (name || pid) +
      " \u00b7 PROPOSED (awaiting " + OWNER + "'s separate link approval)");
  }
  function selectedRep() {
    var reps = repsFor(curVideo);
    for (var i = 0; i < reps.length; i++) if (reps[i].key === state.selected) return reps[i];
    return reps[0] || null;
  }
  function fromVideo(which) {
    var v = video(), r = selectedRep();
    if (!v || !r) { note("No video loaded"); return; }
    setTime(r.key, which, String(Math.round(v.currentTime * 10) / 10));
  }
  function resetTimes() {
    var reps = repsFor(curVideo), n = 0;
    reps.forEach(function (r) {
      if (state.times[r.key]) { delete state.times[r.key]; recordRep(r.key); n++; }
    });
    save(); note(n + " window correction" + (n === 1 ? "" : "s") + " reset for this drill");
  }

  /* ---------- P1..P3 draggable start positions on the video (§4.3) ------ */
  function posOf(s) {
    var d = state.positions[s.start_key || s.key];
    return { x_norm: d ? d.x_norm : Number(s.x_norm),
             y_norm: d ? d.y_norm : Number(s.y_norm) };
  }
  function startByStartKey(sk) {
    var a = D.starts || [];
    for (var i = 0; i < a.length; i++)
      if ((a[i].start_key || a[i].key) === sk) return a[i];
    return null;
  }
  function media() { return modal.querySelector("#m-media"); }
  function overlay() {
    var m = media();
    if (!m) return null;
    var o = m.querySelector("#rcOverlay");
    if (o) return o;
    o = document.createElement("div");
    o.id = "rcOverlay"; o.className = "rc-overlay";
    m.appendChild(o);
    return o;
  }
  function overlayRect() {
    var m = media(), v = video();
    if (!m || !v) return null;
    var a = m.getBoundingClientRect(), b = v.getBoundingClientRect();
    return { left: b.left - a.left, top: b.top - a.top, width: b.width, height: b.height };
  }
  function labelFor(s) { return s.position_id || s.track_id || s.role_label || "P"; }
  function placeMarkers() {
    var o = overlay(), r = overlayRect(), sel = selectedRep(), m = media();
    if (!o || !m) return;
    if (!curVideo || !sel || state.markers === false || !r || !r.width) {
      o.hidden = true; o.innerHTML = ""; return;
    }
    o.hidden = false;
    o.style.left = r.left + "px"; o.style.top = r.top + "px";
    o.style.width = r.width + "px"; o.style.height = r.height + "px";
    o.innerHTML = startsFor(sel).map(function (s) {
      var p = posOf(s), pid = playerOf(s.start_key || s.key);
      var nm = pid ? (roster().filter(function (x) { return x.id === pid; })[0] || {}).name : "";
      return '<div class="rc-mark" data-start="' + esc(s.start_key || s.key) + '"' +
        ' role="button" tabindex="0" style="left:' + (p.x_norm * 100) + '%;top:' +
        (p.y_norm * 100) + '%" title="' + esc(labelFor(s) + " · drag to correct · x " +
          p.x_norm.toFixed(4) + " y " + p.y_norm.toFixed(4)) + '" aria-label="' +
        esc(labelFor(s) + " starting position") + '">' +
        '<span class="rc-mark-dot"></span><span class="rc-mark-label">' + esc(labelFor(s)) +
        (nm ? " \u00b7 " + esc(nm) : "") + '</span></div>';
    }).join("");
  }
  function setPosition(sk, x, y) {
    var s = startByStartKey(sk);
    if (!s) return;
    x = Math.max(0, Math.min(1, Math.round(x * 10000) / 10000));
    y = Math.max(0, Math.min(1, Math.round(y * 10000) / 10000));
    state.positions[sk] = { x_norm: x, y_norm: y, edited_by: who(),
      edited_at: new Date().toISOString() };
    save();
    record("start_position", s.rep_key, sk,
      { x_norm: x, y_norm: y, position_id: labelFor(s), video_id: s.video_id,
        position_source: "human_correction",
        original: { x_norm: Number(s.x_norm), y_norm: Number(s.y_norm) },
        new: { x_norm: x, y_norm: y } }, {});
    note(labelFor(s) + " \u2192 x " + x.toFixed(4) + " y " + y.toFixed(4) +
      " \u00b7 position correction synced");
    placeMarkers();
  }
  function normalizedFrom(ev) {
    var o = overlay(); if (!o) return null;
    var r = o.getBoundingClientRect();
    if (!r.width || !r.height) return null;
    return { x: (ev.clientX - r.left) / r.width, y: (ev.clientY - r.top) / r.height };
  }
  var draggingMark = null;
  document.addEventListener("pointerdown", function (ev) {
    var mk = ev.target && ev.target.closest ? ev.target.closest(".rc-mark") : null;
    var o = overlay();
    if (!mk || !o || !o.contains(mk)) return;
    ev.preventDefault(); ev.stopPropagation();
    draggingMark = mk; mk.classList.add("dragging");
    try { mk.setPointerCapture(ev.pointerId); } catch (e) {}
  }, true);
  document.addEventListener("pointermove", function (ev) {
    if (!draggingMark) return;
    var p = normalizedFrom(ev); if (!p) return;
    var x = Math.max(0, Math.min(1, p.x)), y = Math.max(0, Math.min(1, p.y));
    draggingMark.style.left = (x * 100) + "%"; draggingMark.style.top = (y * 100) + "%";
    draggingMark.dataset.x = String(x); draggingMark.dataset.y = String(y);
  }, true);
  function endDrag() {
    if (!draggingMark) return;
    var mk = draggingMark; draggingMark = null;
    mk.classList.remove("dragging");
    if (mk.dataset.x != null) setPosition(mk.dataset.start, Number(mk.dataset.x), Number(mk.dataset.y));
  }
  document.addEventListener("pointerup", endDrag, true);
  document.addEventListener("pointercancel", endDrag, true);
  document.addEventListener("keydown", function (ev) {
    var mk = ev.target && ev.target.closest ? ev.target.closest(".rc-mark") : null;
    if (!mk || !/^Arrow(Left|Right|Up|Down)$/.test(ev.key || "")) return;
    ev.preventDefault();
    var s = startByStartKey(mk.dataset.start); if (!s) return;
    var p = posOf(s), d = ev.shiftKey ? 0.02 : 0.002;
    var x = p.x_norm + (ev.key === "ArrowLeft" ? -d : ev.key === "ArrowRight" ? d : 0);
    var y = p.y_norm + (ev.key === "ArrowUp" ? -d : ev.key === "ArrowDown" ? d : 0);
    setPosition(s.start_key || s.key, x, y);
  });
  window.addEventListener("resize", placeMarkers);

  /* ---------- pieces of the panel --------------------------------------- */
  function navBar() {
    var pi = phaseIndex(), ti = teamIndex(), ts = gridTeams(), ph = phases();
    var ages = ts.map(function (t, i) {
      var n = preselects(ph[pi] || "", i);
      return '<option value="' + i + '"' + (i === ti ? " selected" : "") + '>' +
        esc(t.key) + (n ? " \u00b7 " + n + " reps" : "") + '</option>';
    }).join("");
    var drills = ph.map(function (p, i) {
      var n = preselects(p, ti);
      return '<option value="' + i + '"' + (i === pi ? " selected" : "") + '>' +
        esc(p) + (n ? " \u00b7 " + n + " reps" : "") + '</option>';
    }).join("");
    return '<div class="rc-nav">' +
      '<span class="rc-lab">AGE</span><select id="rcNavAge" title="Other age groups for this drill">' + ages + '</select>' +
      '<button type="button" id="rcNavPrev" title="Previous age group">\u2039</button>' +
      '<button type="button" id="rcNavNext" title="Next age group">\u203a</button>' +
      '<span class="rc-lab">DRILL</span><select id="rcNavDrill" title="Other drills for this age group">' + drills + '</select>' +
      '<span class="rc-navhint">jump straight to another cell \u00b7 no need to close first</span></div>';
  }
  /* Same outcome select as the U7 RepCheck, plus a short "⟳ proposed" reset. */
  function outcomeSelect(r) {
    var cur = outcomeOf(r.key);
    return '<select class="rc-sel rc-out' + (cur === "Incomplete" ? " long" : "") +
      '" data-outcome="' + esc(r.key) + '" aria-label="Outcome for rep ' + esc(r.rep_id) +
      '" title="Pick the rep outcome (Success / Fail / Unclear / Incomplete)">' +
      '<option value=""' + (cur ? "" : " selected") + '>\u21ba proposed</option>' +
      OUT.map(function (o) {
        return '<option value="' + esc(o) + '"' + (cur === o ? " selected" : "") + '>' + esc(o) + '</option>';
      }).join("") + '</select>';
  }
  function playerPanel(sel) {
    var starts = sel ? startsFor(sel) : [], list = roster();
    if (!starts.length || !list.length) return "";
    var row = starts.map(function (s) {
      var sk = s.start_key || s.key, lab = s.position_id || s.track_id || s.role_label;
      var cur = playerOf(sk) || s.player_id || "", st = linkStatus(sk);
      var used = playersUsedInRep(s.rep_key, sk);
      var stLabel = st === "confirmed" ? "CONFIRMED" :
        (st === "rejected" ? "REJECTED" : (cur ? "PROPOSED" : "openstaand"));
      return '<span class="rc-tagrow"><label>' + esc(lab) + '</label>' +
        '<select class="rc-player" data-start="' + esc(sk) + '" aria-label="Player for ' +
          esc(lab) + '">' +
        '<option value="">\u2014 pick player \u2014</option>' +
        list.map(function (p) {
          return '<option value="' + esc(p.id) + '"' + (p.id === cur ? " selected" : "") +
            (used[p.id] ? " disabled" : "") + '>' +
            esc(p.name) + (p.cn ? " (" + esc(p.cn) + ")" : "") +
            (used[p.id] ? " \u00b7 already in this rep" : "") + '</option>';
        }).join("") + '</select>' +
        '<label class="rc-linkpick-lab" title="Select for ' + esc(OWNER) + '\'s explicit link approval">' +
        '<input type="checkbox" class="rc-linkpick" data-start="' + esc(sk) + '"> approve</label>' +
        '<span class="rc-linkstat ' + esc(st) + '" title="link_revision ' + linkRevision(sk) +
          '">' + stLabel + (linkRevision(sk) ? " \u00b7 r" + linkRevision(sk) : "") + '</span>' +
        '</span>';
    }).join("");
    return '<div class="rc-tags"><b>TAG PLAYERS \u00b7 REP #' + esc(sel.rep_id) + '</b>' +
      '<span class="rc-hint">' +
        esc((curVideo && curVideo.roster_group ? curVideo.roster_group + " group \u00b7 " : "")) +
        'same list as /tagging \u00b7 picks are PROPOSED until ' + esc(OWNER) +
        ' approves the selected links</span>' +
      row + '<span class="rc-msg">' + nTagged() + ' tagged \u00b7 ' + nConfirmedLinks() +
        ' confirmed links (v1.2 §3.2)</span></div>';
  }

  /* Default layout on a cell without a validated rep batch: same rep-first
     skeleton (reps on top, player selection below), with an honest empty
     state. Draft player picks stay in localStorage on this device only. */
  function draftPlayerPanel(v) {
    var list = v.roster || [], slots = PID.slice();
    var row = slots.map(function (pos) {
      var sk = v.video_id + "|" + pos, cur = state.draftPlayers[sk] || "";
      return '<span class="rc-tagrow"><label>' + pos + '</label>' +
        '<select class="rc-player" data-draft="' + esc(sk) + '" aria-label="Player for ' + pos + '">' +
        '<option value="">\u2014 pick player \u2014</option>' +
        list.map(function (p) {
          return '<option value="' + esc(p.id) + '"' + (p.id === cur ? " selected" : "") + '>' +
            esc(p.name) + (p.cn ? " (" + esc(p.cn) + ")" : "") + '</option>';
        }).join("") + '</select></span>';
    }).join("");
    return '<div class="rc-tags"><b>TAG PLAYERS \u00b7 ' + esc(v.team) + ' ' + esc(v.drill) + '</b>' +
      '<span class="rc-hint">' +
      (v.roster_group ? esc(v.roster_group + " group \u00b7 ") : "") +
      'training-group roster \u00b7 local draft, no ratings</span>' + row +
      '<span class="rc-msg">' + slots.filter(function (pos) {
        return !!state.draftPlayers[v.video_id + "|" + pos];
      }).length + ' tagged</span></div>';
  }
  function renderEmpty(v) {
    var box = modal.querySelector(".box");
    if (box) box.classList.add("repmode");
    host.hidden = false;
    host.dataset.inlineConfirm = "1";
    host.innerHTML =
      '<div class="rc-head"><b>REP CONFIRM \u00b7 ' + esc(v.team) + ' \u00b7 ' + esc(v.drill) + '</b>' +
        '<span class="rc-badge off">NO PRESELECTED REPS</span>' +
        '<span class="rc-badge off">STANDARD WORKSPACE</span></div>' +
      navBar() +
      '<div class="rc-counts"><span>PROPOSED</span><b>0 reps</b><i></i>' +
        '<span>CONFIRMED</span><b>0/0</b><i></i>' +
        '<span>PUBLISHED</span><b>0/0</b> visible in /tagging</div>' +
      '<div class="rc-grid rc-empty"><b>NO VALIDATED REP BATCH FOR THIS CELL</b>' +
        '<span>Reps are proposed by Codex per video_id (times.csv + starts.csv) and ' +
        'confirmed here. No windows are generated by the app. Once the batch for ' +
        esc(v.team + " \u00b7 " + v.drill) + ' is imported, this grid fills automatically.</span>' +
        (v.hasVideo ? "" : '<span>No video for this cell in the W15 grid.</span>') + '</div>' +
      (v.roster && v.roster.length ? draftPlayerPanel(v) :
        '<div class="rc-tags"><b>TAG PLAYERS</b><span class="rc-hint">' +
        'no training-group roster in the W15 List for this cell</span></div>') +
      '<div class="rc-actions"><span class="rc-lab">AI OUTCOME</span>' +
        '<span class="rc-badge off">NO PREDICTIONS DELIVERED</span>' +
        '<span class="rc-msg">' + esc(flash) + '</span></div>' +
      '<div class="rc-foot">The rep-first layout is the default for every drill and ' +
        'every team. <b>AGE</b> / <b>DRILL</b> jump straight to another cell. ' +
        'Player picks on a cell without reps are a <b>local draft</b> only: they are ' +
        'not published, not synced to Codex and not an assessment. AI predictions ' +
        'appear as a separate hint on each rep card, never as the selected outcome.</div>';
    flash = "";
    clearLive();
    placeMarkers();
  }

  function render() {
    var v = activeVideo();
    curVideo = v;
    if (v && v.virtual) { renderEmpty(v); return; }
    if (!v) {
      if (host.dataset.inlineConfirm) {
        delete host.dataset.inlineConfirm;
        /* rep-check.js may already have written its U7 pane in this batch. */
        if (!repCheckActive()) { host.hidden = true; host.innerHTML = ""; }
      }
      clearLive();
      placeMarkers();
      return;                       // U7 RepCheck (or a plain cell) owns the pane
    }
    var box = modal.querySelector(".box");
    if (box) box.classList.add("repmode");
    host.hidden = false;
    host.dataset.inlineConfirm = "1";

    var pub = published(), reps = repsFor(v), n = reps.length,
      nl = reps.filter(function (r) { return localConfirmed(r.key); }).length,
      np = reps.filter(function (r) { return !!pub[r.key]; }).length,
      allPub = Object.keys(pub).length;

    var chips = reps.map(function (r) {
      var p = !!pub[r.key], l = localConfirmed(r.key), ok = p || l, w = win(r), ed = edited(r);
      var cls = p ? "published" : (l ? "local" : "pending");
      var out = outcomeOf(r.key), oc = out === "Success" ? "ok" :
        (out === "Fail" ? "bad" : (out === "Unclear" || out === "Incomplete" ? "unc" : ""));
      var col = colorOf(r);
      return '<div class="rc-chip ' + cls + " " + oc + (p ? " approved" : "") + (ed ? " edited" : "") +
        '" data-cfk="' + esc(r.key) + '" style="--rc:' + col.hex + '" title="' +
        esc("#" + r.rep_id + " " + col.name + "  " + fmt(w.start) + "-" + fmt(w.end) +
          (ed ? " (edited)" : "") + "  |  " +
          (p ? "PUBLISHED" : (l ? "CONFIRMED" : "PROPOSED")) +
          (out ? "  |  " + out : "") + "  |  " +
          (isOwner() ? "click: " + (l ? "unconfirm" : "confirm") + " this rep" :
            "only " + OWNER + " confirms") + "  |  \u25b6: watch") + '">' +
        '<span class="rc-bar"></span>' + outcomeSelect(r) + aiHint(r.key) +
        '<b>#' + esc(r.rep_id) + '</b>' +
        '<span class="rc-time">' +
          '<input class="rc-t' + (ed ? " edited" : "") + '" data-cfk="' + esc(r.key) +
            '" data-time="start" value="' + fmt(w.start) + '" title="IN \u00b7 editable">' +
          '<i>\u2013</i>' +
          '<input class="rc-t' + (ed ? " edited" : "") + '" data-cfk="' + esc(r.key) +
            '" data-time="end" value="' + fmt(w.end) + '" title="OUT \u00b7 editable">' +
        '</span>' +
        '<span class="rc-play" data-seek="' + w.start + '" title="Watch this rep">\u25b6</span>' +
        '<span class="rc-ok' + (ok ? " on" : "") + '" data-confirm="' + esc(r.key) + '" title="' +
          (isOwner() ? (l ? "Unconfirm" : "Confirm") + " this rep" : "Only " + esc(OWNER) + " confirms") +
          '">\u2713</span>' +
      '</div>';
    }).join("");
    var opts = reps.map(function (r) {
      var w = win(r);
      return '<option value="' + esc(r.key) + '">#' + esc(r.rep_id) + " " +
        fmt(w.start) + "-" + fmt(w.end) + '</option>';
    }).join("");
    var sel = selectedRep();

    host.innerHTML =
      '<div class="rc-head"><b>REP CONFIRM \u00b7 ' + esc(v.cycle_id) + '</b>' +
        '<span class="rc-badge' + (np ? "" : " off") + '">' +
          (np ? "CONFIRMATIONS PUBLISHED" : "PROPOSED") + '</span>' +
        '<span class="rc-badge' + (nl === n ? "" : " off") + '">' + nl + ' / ' + n + ' CONFIRMED</span>' +
        '<span class="rc-badge' + (syncOK ? "" : " off") + '" id="rcSync" title="Private cloud store \u2192 60 s local exchange \u2192 Codex inbox">' +
          esc(syncMsg) + '</span>' +
        '<a class="rc-link" href="rep-confirm.html?sharecode=XL2NZY7V2G">\u2197 full table</a></div>' +
      navBar() +
      '<div class="rc-counts">' +
        '<span>PROPOSED</span><b>' + n + ' reps</b><i></i>' +
        '<span>CONFIRMED</span><b>' + nl + '/' + n + '</b><i></i>' +
        '<span>PUBLISHED</span><b>' + np + '/' + n + '</b> visible in /tagging<i></i>' +
        '<span class="rc-checks">as <b>' + esc(who()) + '</b> \u00b7 ' + allPub + '/' + D.reps.length +
          ' published overall \u00b7 ' + nEdited() + ' times edited \u00b7 ' + nTagged() +
          ' players tagged \u00b7 rev ' + esc(v.revision) + '</span></div>' +
      '<div class="rc-grid">' + chips + '</div>' +
      playerPanel(sel) +
      '<div class="rc-actions">' +
        '<span class="rc-lab">TIMES</span>' +
        '<select id="rcTimeRep" title="Pick the rep to set from the video">' + opts + '</select>' +
        '<button type="button" id="rcIn" title="Set IN of the selected rep to the video position">IN = video</button>' +
        '<button type="button" id="rcOut" title="Set OUT of the selected rep to the video position">OUT = video</button>' +
        '<span class="rc-now" id="rcNow">video \u2014</span>' +
        '<button type="button" id="rcResetTimes">Reset times</button>' +
        '<button type="button" id="rcBorder">Border: ' + (state.border === false ? "OFF" : "ON") + '</button>' +
        '<button type="button" id="rcMarkers">' + PRANGE + ': ' + (state.markers === false ? "OFF" : "ON") + '</button>' +
        '<button type="button" id="rcResetPos">Reset positions</button>' +
        '<button type="button" id="rcCopyTimes">Copy times</button>' +
        '<button type="button" id="rcCopyTags">Copy tags</button>' +
        '<button type="button" id="rcApproveLinks"' + (isOwner() ? "" : " disabled") +
          ' title="v1.2 §3.2: approve the ticked player links, one event per link">Approve links (' +
          esc(OWNER) + ')</button>' +
        '<button type="button" id="rcReopenLinks"' + (isOwner() ? "" : " disabled") +
          ' title="Bump link_revision, clear approval, keep as proposal">Reopen links</button>' +
        '<button type="button" id="rcRejectLinks"' + (isOwner() ? "" : " disabled") +
          ' title="Reject the ticked links; keep for audit">Reject links</button>' +
        '<button type="button" id="rcConfirmAll"' + (isOwner() ? "" : " disabled") + '>Confirm all (' +
          esc(OWNER) + ')</button>' +
        '<button type="button" id="rcConfirmCopy">Copy confirmations</button>' +
        '<a class="rc-link rc-tbl" href="rep-confirm.html?sharecode=XL2NZY7V2G">\u2197 full table</a>' +
        '<span class="rc-msg">' + esc(flash) + '</span></div>' +
      '<div class="rc-foot">' + esc(OWNER) + ' confirms the GPT-preselected windows here, inside this drill\'s ' +
        'rate modal. <b>AGE</b> / <b>DRILL</b> jump straight to another cell. Pick <b>Success / Fail / ' +
        'Unclear / Incomplete</b> in each card, or leave \u21ba proposed. <b>IN / OUT</b> are editable; ' +
        '<b>IN = video</b> / <b>OUT = video</b> take the playhead. ' +
        '<b>TAG PLAYERS</b> uses the same training-group roster as /tagging (assignment only, no ratings). ' +
        'A pick is only <b>PROPOSED</b>: tick the position and use <b>Approve links (' + esc(OWNER) +
        ')</b> for a separate approval (one event per link, revision pinned); <b>Reopen / Reject</b> ' +
        'clear it. A player can appear only once per rep (v1.2 §3.2-§3.3). ' +
        '<b>' + PRANGE + '</b> markers sit on the video: drag them (or use arrow keys / Shift+arrows) ' +
        'to correct a start position; <b>Reset positions</b> restores the proposal. ' +
        'All decisions go automatically to the private store \u2192 60 s exchange \u2192 Codex; ' +
        '<b>Copy ...</b> buttons are emergency fallback only. The <b>coloured border</b> follows the ' +
        'video clock. Only <b>published</b> confirmations make a repetition visible in ' +
        '<b>/tagging</b>. \u2713 = confirm \u00b7 \u25b6 = watch.</div>';
    var selEl = host.querySelector("#rcTimeRep");
    if (selEl && sel) selEl.value = sel.key;
    flash = "";
    placeMarkers();
    var vid = video();
    if (vid && !vid.dataset.rcMarkersWired) {
      vid.dataset.rcMarkersWired = "1";
      vid.addEventListener("loadedmetadata", placeMarkers);
    }
  }

  /* ---------- live coloured border, follows the (possibly edited) window --- */
  function clearLive() {
    var media = modal.querySelector("#m-media");
    if (media) { media.classList.remove("rclive"); media.removeAttribute("data-rclabel"); }
    if (liveChip) { liveChip.classList.remove("playing"); liveChip = null; }
  }
  function liveTick() {
    var v = matchVideo();
    if (!v) { clearLive(); return; }
    var vid = video(), t = vid ? vid.currentTime : 0, cur = null, w = null;
    repsFor(v).forEach(function (r) {
      if (cur) return;
      var cw = win(r);
      if (t >= cw.start && t < cw.end) { cur = r; w = cw; }
    });
    var nowEl = host.querySelector("#rcNow");
    if (nowEl) nowEl.textContent = "video " + (vid ? fmt(t) : "\u2014") +
      (cur ? "  #" + cur.rep_id + " " + colorOf(cur).name : "");
    var media = modal.querySelector("#m-media");
    if (media) {
      if (cur && state.border !== false) {
        media.classList.add("rclive");
        media.style.setProperty("--rclive", colorOf(cur).hex);
        media.setAttribute("data-rclabel", "#" + cur.rep_id + " " + colorOf(cur).name +
          "  " + fmt(w.start) + "\u2013" + fmt(w.end));
      } else { media.classList.remove("rclive"); media.removeAttribute("data-rclabel"); }
    }
    if (liveChip) liveChip.classList.remove("playing");
    liveChip = cur ? host.querySelector('.rc-chip[data-cfk="' + CSS.escape(cur.key) + '"]') : null;
    if (liveChip) liveChip.classList.add("playing");
  }

  host.addEventListener("click", function (ev) {
    var t = ev.target;
    if (t.closest && (t.closest(".rc-t") || t.closest("select"))) return;
    var sk = t.closest ? t.closest("[data-seek]") : null;
    if (sk) {
      var v = video();
      var parent = sk.closest ? sk.closest(".rc-chip[data-cfk]") : null;
      if (parent) { state.selected = parent.getAttribute("data-cfk"); save(); render(); }
      v = video();
      if (v) { v.currentTime = Number(sk.getAttribute("data-seek")); try { v.play(); } catch (e) {} }
      return;
    }
    var cf = t.closest ? t.closest("[data-confirm]") : null;
    if (cf) { confirmOne(cf.getAttribute("data-confirm"), !localConfirmed(cf.getAttribute("data-confirm"))); return; }
    var chip = t.closest ? t.closest(".rc-chip[data-cfk]") : null;
    if (chip) {
      var k = chip.getAttribute("data-cfk");
      /* the rep you tap becomes the one shown in the player-tag panel */
      state.selected = k; save();
      confirmOne(k, !localConfirmed(k));
      return;
    }
    var b = t.closest ? t.closest("button") : null;
    if (!b) return;
    if (b.id === "rcConfirmAll") confirmAll();
    else if (b.id === "rcConfirmCopy")
      copy(exportJson(), confirmedRows().length + " confirmations copied \u00b7 paste into WorkBuddy to publish");
    else if (b.id === "rcCopyTimes")
      copy(timesJson(), correctionRows().length + " window corrections copied \u00b7 paste into WorkBuddy to publish");
    else if (b.id === "rcCopyTags")
      copy(tagsJson(), correctionRows().length + " times + " + playerRows().length +
        " player tags copied \u00b7 paste into WorkBuddy to publish");
    else if (b.id === "rcApproveLinks") approveLinks();
    else if (b.id === "rcReopenLinks") changeLinks("reopen");
    else if (b.id === "rcRejectLinks") changeLinks("reject");
    else if (b.id === "rcIn") fromVideo("start");
    else if (b.id === "rcOut") fromVideo("end");
    else if (b.id === "rcResetTimes") resetTimes();
    else if (b.id === "rcBorder") { state.border = state.border === false; save(); render(); }
    else if (b.id === "rcMarkers") { state.markers = state.markers === false; save(); render(); }
    else if (b.id === "rcResetPos") {
      var sel = selectedRep(), n = 0;
      if (sel) startsFor(sel).forEach(function (s) {
        var sk = s.start_key || s.key;
        if (state.positions[sk]) {
          delete state.positions[sk]; n++;
          record("start_position", s.rep_key, sk,
            { x_norm: Number(s.x_norm), y_norm: Number(s.y_norm),
              position_id: labelFor(s), video_id: s.video_id,
              position_source: "video_measured", new: { x_norm: Number(s.x_norm),
                y_norm: Number(s.y_norm) } }, {});
        }
      });
      save(); note(n + " " + PRANGE + " marker" + (n === 1 ? "" : "s") + " restored to the proposed position");
    }
    else if (b.id === "rcNavPrev" || b.id === "rcNavNext") {
      var ti = teamIndex(), ts = gridTeams(), pi = phaseIndex();
      if (ti < 0 || !ts.length) return;
      var nt = (ti + (b.id === "rcNavNext" ? 1 : -1) + ts.length) % ts.length;
      navigate(pi, nt);
    }
  });
  host.addEventListener("change", function (ev) {
    var t = ev.target;
    if (t.classList && t.classList.contains("rc-t"))
      setTime(t.getAttribute("data-cfk"), t.getAttribute("data-time"), t.value);
    else if (t.id === "rcTimeRep") { state.selected = t.value; save(); render(); }
    else if (t.id === "rcNavAge") navigate(phaseIndex(), Number(t.value));
    else if (t.id === "rcNavDrill") navigate(Number(t.value), teamIndex());
    else if (t.hasAttribute && t.hasAttribute("data-outcome")) setOutcome(t.getAttribute("data-outcome"), t.value);
    else if (t.hasAttribute && t.hasAttribute("data-start")) setPlayer(t.getAttribute("data-start"), t.value);
    else if (t.hasAttribute && t.hasAttribute("data-draft")) {
      state.draftPlayers[t.getAttribute("data-draft")] = t.value;
      save();
      note("Local draft tag saved on this device \u00b7 not published (no validated rep batch)");
    }
  });
  host.addEventListener("keydown", function (ev) {
    var t = ev.target;
    if (t.classList && t.classList.contains("rc-t")) {
      if (ev.key === "Enter") { ev.preventDefault(); t.blur(); }
      else if (ev.key === "Escape") {
        ev.preventDefault();
        var r = repByKey(t.getAttribute("data-cfk")), w = r ? win(r) : null;
        if (w) t.value = fmt(w[t.getAttribute("data-time")]);
        t.blur();
      }
    }
  });
  if (whoEl) whoEl.addEventListener("change", function () { save(); render(); });
  window.addEventListener("storage", function (e) { if (e.key === KEY) { state = load(); render(); } });
  if (window.MutationObserver) {
    new MutationObserver(render).observe(modal, { attributes: true, attributeFilter: ["class"] });
    new MutationObserver(render).observe(title, { childList: true, characterData: true, subtree: true });
  }
  /* Recovery guard: rep-check.js renders into the same host on the same
     mutations, so make sure our pane is the last writer on an active cell. */
  setInterval(function () {
    if (activeVideo() && host.dataset.inlineConfirm !== "1") render();
  }, 500);
  setInterval(liveTick, 100);

  window.FCG_INLINE_CONFIRM = {
    render: render, exportJson: exportJson, timesJson: timesJson, tagsJson: tagsJson,
    match: matchVideo, active: activeVideo, aiHint: aiHint,
    win: win, edited: edited, outcomeOf: outcomeOf, playerOf: playerOf,
    linkOf: linkOf, linkStatus: linkStatus, linkRevision: linkRevision,
    duplicatePlayerInRep: duplicatePlayerInRep, selectedLinkKeys: selectedLinkKeys,
    approveLinks: approveLinks, changeLinks: changeLinks, setPlayer: setPlayer,
    nConfirmedLinks: nConfirmedLinks, record: record,
    posOf: posOf, placeMarkers: placeMarkers, setPosition: setPosition,
    syncMsg: function () { return syncMsg; }, syncOK: function () { return syncOK; },
    state: function () { return state; }, key: KEY
  };
  render();
  initSync();
})();
