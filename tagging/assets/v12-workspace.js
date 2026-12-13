/* FCG v1.2 — /tagging read-only handover, rating card and publication gate.
   Contract §2.2 / §3.2 / §4.4 / §5 / §6 / §7 / §9 / §10.

   Additive module: the legacy A-R tagging form and rep-proposals.js are only
   HIDDEN (body.v12-active), never removed. A "Legacy fallback" button restores
   them (§10.4). No name-bearing data is read here: public payloads carry only
   player_key, P-number, rep number and outcome (§5.2 / §9.2).

   Exposes FCG_V12 as a testable API (Node) and auto-wires the DOM in browser. */
(function (root, factory) {
  var api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.FCG_V12 = api;
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  /* ------------------------------------------------------------- helpers */
  function globals() {
    var w = (typeof window !== "undefined") ? window : {};
    return {
      C: w.FCG || {},
      S: w.FCG_SCOPE || {},
      P: w.FCG_W15_PROPOSALS || { reps: [], starts: [], videos: [] },
      K: w.FCG_W15_CONFIRMED || { keys: [], confirmations: [] },
      T: w.FCG_W15_V12_STATE || { player_tags: [], assessments: [] }
    };
  }

  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }

  function repKeyOf(startKey) {
    var i = String(startKey).lastIndexOf("|");
    return i < 0 ? String(startKey) : String(startKey).slice(0, i);
  }

  /* w15-proposals.js.starts[].key is rep_key|role_hint, NOT the canonical
     start_key. Prefer the explicit start_key; never append P1 twice (§4.1). */
  function startKeyOf(s, rk) {
    return String(s.start_key ||
      (rk + "|" + (s.position_id || s.track_id || s.role_hint || "")));
  }

  function agePhaseOf(rep, starts) {
    var fmt = String((starts && starts[0] && starts[0].drill_format_id) || "");
    var parts = fmt.split("|");
    if (parts.length >= 3 && /^U\d+/.test(parts[1])) {
      return { age: parts[1], phase: parts[2] };
    }
    var m = String(rep.video_id || "").match(/-(U\d+)-(ACT|D\d)\b/);
    return { age: m ? m[1] : "", phase: m ? m[2] : "" };
  }

  function fmtSec(v) {
    if (v === null || v === undefined || v === "") return "unknown";
    return (Math.round(Number(v) * 1000) / 1000) + "s";
  }

  /* -------------------------------------------------- §2.2 / §6 read-only */
  function buildRepCards(confirmed, proposals, options) {
    var opt = options || {}, g = globals();
    confirmed = confirmed || g.K;
    proposals = proposals || g.P;
    var links = opt.links || {};
    var allowed = {}, confBy = {};
    (confirmed.keys || []).forEach(function (k) { allowed[k] = true; });
    (confirmed.confirmations || []).forEach(function (c) {
      confBy[c.rep_key || c.key] = c;
    });
    var byRep = {};
    (proposals.starts || []).forEach(function (s) {
      var rk = s.rep_key || repKeyOf(s.key);
      (byRep[rk] = byRep[rk] || []).push(s);
    });
    return (proposals.reps || []).filter(function (r) {
      return allowed[r.rep_key || r.key];
    }).map(function (r) {
      var rk = r.rep_key || r.key;
      var ss = (byRep[rk] || []).slice().sort(function (a, b) {
        return String(a.position_id || a.track_id).localeCompare(
          String(b.position_id || b.track_id));
      });
      var ap = agePhaseOf(r, ss);
      var c = confBy[rk] || {};
      var starts = ss.map(function (s) {
        var sk = startKeyOf(s, rk), lk = links[sk] || {};
        var pk = lk.player_key || s.player_key || "";
        var status = lk.tag_status === "confirmed" ? "confirmed" :
          (pk ? "proposed" : "openstaand");
        return {
          start_key: sk, rep_key: rk,
          position_id: s.position_id || s.track_id || s.role_hint,
          source_time_s: s.source_time_s,
          x_norm: s.x_norm, y_norm: s.y_norm,
          player_key: pk, link_status: status,
          link_revision: lk.link_revision || "",
          link_approved_by: lk.link_approved_by || "",
          link_approved_at: lk.link_approved_at || "",
          label: "P" + String(s.position_id || s.track_id || "").replace(/^P/, "")
        };
      });
      return {
        rep_key: rk, rep_number: r.rep_id, video_id: r.video_id,
        revision: r.revision,
        window_start_s: r.window_start_s, window_end_s: r.window_end_s,
        verified_release_s: (r.verified_release_s === "" ||
          r.verified_release_s === null || r.verified_release_s === undefined)
          ? null : r.verified_release_s,
        outcome: c.outcome || "", criteria_version: c.criteria_version ||
          opt.criteria_version || (opt.scope || g.S).criteriaVersion || "",
        age: ap.age, phase: ap.phase,
        starts: starts,
        assess_focus_ids: activeFocusIds({ age: ap.age, phase: ap.phase },
          opt.scope || g.S)
      };
    });
  }

  /* §6.2: only the ACTIVE Assess focus points, from config. No 4/2/3 literal. */
  function activeFocusIds(card, scope) {
    var s = scope || globals().S;
    var byAge = s.assessByAgePhase || {};
    return ((byAge[card.age] || {})[card.phase] || []).slice();
  }

  function focusLabel(id, scope) {
    var s = scope || globals().S;
    return (s.focusNames || {})[id] || id;
  }

  /* Public projection of the private exchange state. Private player_key
     resolution and group validation happen daemon-side (§3.4.3 / §4.3); the
     browser receives only the resulting PII-free allowlist. */
  function activeState(confirmed, v12state, options) {
    var g = globals();
    confirmed = confirmed || g.K;
    v12state = v12state || g.T;
    var opt = options || {};
    var out = {
      confirmedReps: {}, confirmedByEasy: {}, repRevisions: {},
      approvedAssessments: {}, allowedPlayerKeys: {}, links: {},
      criteria_version: confirmed.criteria_version ||
        (opt.scope || g.S).criteriaVersion || ""
    };
    (confirmed.confirmations || []).forEach(function (c) {
      var rk = c.rep_key || c.key;
      out.confirmedReps[rk] = true;
      if ((c.confirmed_by || c.approval_owner) === "Easy") out.confirmedByEasy[rk] = true;
      out.repRevisions[rk] = c.revision;
      if (c.assessment_status === "approved" && c.approved_by === "Easy") {
        out.approvedAssessments[rk] = true;
      }
    });
    (v12state.assessments || []).forEach(function (a) {
      var rk = a.rep_key || a.key;
      if (a.assessment_status === "approved" &&
          (a.approved_by === "Easy" || a.approval_owner === "Easy")) {
        out.approvedAssessments[rk] = true;
      }
      if (a.criteria_version && !out.criteria_version) out.criteria_version = a.criteria_version;
    });
    (v12state.player_tags || []).forEach(function (t) {
      var sk = t.start_key;
      if (!sk) return;
      out.links[sk] = {
        start_key: sk, rep_key: t.rep_key || repKeyOf(sk),
        player_key: t.player_key || "",
        tag_status: t.tag_status || "",
        link_revision: t.link_revision,
        link_approved_by: t.link_approved_by || t.approved_by || "",
        link_approved_at: t.link_approved_at || t.approved_at || ""
      };
      if (t.player_key) out.allowedPlayerKeys[t.player_key] = true;
    });
    return out;
  }

  /* ------------------------------------------------------------- §7 gate */
  function gate(state, active, rating) {
    var reasons = [], g = globals();
    state = state || { links: {}, ratings: [], audit: [] };
    active = active || activeState();
    var sk = rating.start_key;
    var rk = rating.rep_key || repKeyOf(sk);
    var link = (state.links && state.links[sk]) || active.links[sk];
    if (!active.confirmedReps[rk]) reasons.push("rep_not_confirmed");
    if (!active.confirmedByEasy[rk]) reasons.push("rep_not_confirmed_by_Easy");
    if (!link || link.tag_status !== "confirmed") reasons.push("link_not_confirmed");
    if (!link || link.link_approved_by !== "Easy" || !link.link_approved_at) {
      reasons.push("missing_explicit_link_approval");
    }
    if (!rating.player_key || !link || link.player_key !== rating.player_key) {
      reasons.push("player_key_mismatch");
    }
    if (rating.player_key && !active.allowedPlayerKeys[rating.player_key]) {
      reasons.push("player_key_not_in_private_mapping_or_group");
    }
    if (!active.approvedAssessments[rk]) reasons.push("assessment_not_approved");
    if (link && link.link_revision !== rating.link_revision) reasons.push("link_revision_changed");
    if (active.repRevisions[rk] !== rating.rep_revision) reasons.push("rep_revision_changed");
    return { allowed: reasons.length === 0, reasons: reasons };
  }

  function ratingId(r) {
    return [r.start_key, r.focus_id, r.link_revision].join("||");
  }

  /* §7.4: revalidate on save, pin revisions, idempotent, keep audit. */
  function saveRating(state, active, payload) {
    var g = globals();
    state = state || { links: {}, ratings: [], audit: [] };
    active = active || activeState();
    var r = {
      event_id: payload.event_id || "",
      start_key: payload.start_key, rep_key: payload.rep_key || repKeyOf(payload.start_key),
      player_key: payload.player_key,
      link_revision: payload.link_revision, rep_revision: payload.rep_revision,
      focus_id: payload.focus_id,
      rating: payload.rating === undefined ? null : payload.rating,
      comment: payload.comment || "",
      reviewer: payload.reviewer || "",
      criteria_version: payload.criteria_version || active.criteria_version || "",
      assessment_status: "approved",
      created_at: payload.at || "", updated_at: payload.at || ""
    };
    var check = gate(state, active, r);
    if (!check.allowed) {
      state.audit = state.audit || [];
      state.audit.push({ action: "blocked_rating", rating: r, reasons: check.reasons,
                         at: payload.at || "" });
      return { ok: false, saved: false, reasons: check.reasons };
    }
    var res = g.C.upsertRatings
      ? g.C.upsertRatings(state.ratings, r)
      : (function () {
          var rows = (state.ratings || []).slice(), id = ratingId(r), hit = -1;
          rows.forEach(function (x, i) { if (ratingId(x) === id) hit = i; });
          if (hit >= 0) { rows[hit] = r; return { rows: rows, saved: false }; }
          rows.push(r); return { rows: rows, saved: true };
        })();
    state.ratings = res.rows;
    return { ok: true, saved: res.saved, duplicate: false, id: ratingId(r) };
  }

  /* §7.4: every export revalidates against the CURRENT exchange. */
  function exportIndividualResults(state, active) {
    state = state || { links: {}, ratings: [], audit: [] };
    active = active || activeState();
    var exported = [], skipped = [];
    (state.ratings || []).forEach(function (r) {
      var check = gate(state, active, r);
      if (r.blocked) return;
      if (check.allowed) exported.push(r);
      else skipped.push({ id: ratingId(r), reasons: check.reasons });
    });
    return { exported: exported, skipped: skipped };
  }

  /* §7.2 hook for `Copy rows`, CSV export and the tag-sync queue. Legacy A-R
     rows without v1.2 keys stay on the §10.4 emergency fallback path. */
  function filterEvents(events, state, active) {
    var g = globals();
    state = state || readLocalState();
    active = active || activeState();
    var rows = [], blocked = [];
    (events || []).forEach(function (ev) {
      if (!(ev && ev.start_key && (ev.focus_id || ev.link_revision))) {
        rows.push(ev); return;
      }
      var check = gate(state, active, ev);
      if (check.allowed) rows.push(ev);
      else blocked.push({ id: ev.event_id || ratingId(ev), reasons: check.reasons });
    });
    if (blocked.length) {
      var s = readLocalState();
      (s.audit = s.audit || []).push({
        action: "blocked_export", at: new Date().toISOString(), blocked: blocked
      });
      writeLocalState(s);
    }
    return { rows: rows, blocked: blocked };
  }

  function gateEventForSync(ev) {
    if (!(ev && ev.start_key && (ev.focus_id || ev.link_revision))) return true;
    return gate(readLocalState(), activeState(), ev).allowed;
  }

  /* §7.3 / besluit 11.3: geometry rows are structural, never results. */
  function isStructuralTrackingInput(row) {
    return !row.player_key && !!row.position_id && row.x_norm !== undefined;
  }

  /* ------------------------------------------------------- local audit state */
  var RKEY = "fcg.v12.ratings.v1", AKEY = "fcg.v12.audit.v1";
  function readLocalState() {
    var out = { ratings: [], audit: [], links: {} };
    if (typeof localStorage === "undefined") return out;
    try {
      out.ratings = JSON.parse(localStorage.getItem(RKEY) || "[]");
      out.audit = JSON.parse(localStorage.getItem(AKEY) || "[]");
    } catch (e) { out.ratings = []; out.audit = []; }
    out.links = activeState().links;
    return out;
  }
  function writeLocalState(s) {
    if (typeof localStorage === "undefined") return;
    try {
      localStorage.setItem(RKEY, JSON.stringify(s.ratings || []));
      localStorage.setItem(AKEY, JSON.stringify(s.audit || []));
    } catch (e) {}
  }

  /* ------------------------------------------------------------- browser UI */
  var ui = { cards: [], current: "", currentStart: "", el: null };

  function outcomeClass(o) {
    return String(o || "").toLowerCase().replace(/[^a-z]/g, "");
  }

  function rateable(card) {
    return (card.starts || []).filter(function (s) { return s.link_status === "confirmed"; });
  }

  function repButtons() {
    return ui.cards.map(function (c) {
      return '<button type="button" class="v12-rep" data-rep="' + esc(c.rep_key) + '"' +
        (c.rep_key === ui.current ? ' aria-pressed="true"' : ' aria-pressed="false"') + '>' +
        '<span class="v12-rep-n">REP #' + esc(c.rep_number) + '</span>' +
        (c.outcome ? '<span class="v12-out ' + esc(outcomeClass(c.outcome)) + '">' +
          esc(c.outcome.toUpperCase()) + '</span>' : "") +
        '<span class="v12-window">' + esc(fmtSec(c.window_start_s)) + "–" +
          esc(fmtSec(c.window_end_s)) + "</span></button>";
    }).join("");
  }

  function startsTable(card) {
    return (card.starts || []).map(function (s) {
      var badge = s.link_status === "confirmed" ? "confirmed" :
        (s.link_status === "proposed" ? "proposed" : "openstaand");
      return '<div class="v12-pos' + (s.start_key === ui.currentStart ? " active" : "") +
        '" data-start="' + esc(s.start_key) + '">' +
        '<code class="v12-p">' + esc(s.label) + '</code>' +
        '<code class="v12-pk" title="player_key (no name on public pages)">' +
          esc(s.player_key ? s.player_key.slice(0, 8) : "—") + '</code>' +
        '<span class="v12-badge ' + badge + '">' + esc(badge) + '</span></div>';
    }).join("");
  }

  /* Config shape is per-age (8 ages x 4 week focus ids); tolerate a flat
     list too. Never hardcode the four ids or the 4/2/3 phase counts. */
  function weekFocusIds(scope, age) {
    var raw = (scope || globals().S).weekFocusIds || [];
    if (Array.isArray(raw)) return raw.slice();
    return (raw[age] || raw[Object.keys(raw)[0]] || []).slice();
  }

  function focusRows(card) {
    var g = globals(), S = g.S;
    var active = card.assess_focus_ids || [];
    var week = weekFocusIds(S, card.age);
    var out = active.map(function (id) {
      return '<label class="v12-focus"><span>' + esc(focusLabel(id, S)) + '</span>' +
        '<select data-focus="' + esc(id) + '" aria-label="Rating for ' + esc(id) + '">' +
        '<option value="">— no score —</option>' +
        ["CA", "1", "2", "3", "4", "5"].map(function (v) {
          return '<option value="' + v + '">' + v + '</option>';
        }).join("") + '</select></label>';
    });
    /* OUT focus points are stored without a score (§6.2), never shown. */
    week.filter(function (id) { return active.indexOf(id) < 0; })
      .forEach(function (id) { out.push('<input type="hidden" data-out-focus="' +
        esc(id) + '" value="">'); });
    return out.join("");
  }

  function ratingCard(card) {
    var g = globals(), S = g.S;
    var list = rateable(card);
    if (!list.length) {
      return '<div class="v12-empty"><strong>No confirmed player link yet.</strong>' +
        '<span>The rep stays confirmed and visible; individual results are withheld ' +
        'until Easy approves a link in Rep Confirmation (§3.2 / §7.2).</span></div>';
    }
    if (!ui.currentStart || !list.some(function (s) { return s.start_key === ui.currentStart; })) {
      ui.currentStart = list[0].start_key;
    }
    var s = list.filter(function (x) { return x.start_key === ui.currentStart; })[0];
    return '<div class="v12-rate" data-start="' + esc(s.start_key) + '">' +
      '<div class="v12-rate-head"><code>' + esc(s.label) + '</code>' +
        '<code class="v12-pk">' + esc(s.player_key.slice(0, 8)) + '</code>' +
        '<span class="v12-badge confirmed">rev ' + esc(s.link_revision) + '</span></div>' +
      '<div class="v12-focuses">' + focusRows(card) + '</div>' +
      '<label class="v12-comment"><span>Optional note</span>' +
        '<textarea id="v12Comment" rows="2" maxlength="400" placeholder="Optional…"></textarea></label>' +
      '<div class="v12-actions"><button type="button" class="btn" id="v12Save">Save → next player</button>' +
        '<button type="button" class="btn ghost" id="v12Export">Export results</button></div>' +
      '<p class="v12-note">Active Assess focus points only · criteria ' +
        esc(card.criteria_version || S.criteriaVersion || "—") + ' · config ' +
        esc(S.assessConfigVersion || "—") + '</p></div>';
  }

  function renderWorkspace() {
    var g = globals(), el = ui.el;
    if (!el) return;
    var card = ui.cards.filter(function (c) { return c.rep_key === ui.current; })[0];
    if (!card) {
      el.innerHTML = '<div class="v12-empty">No published W15 reps for this clip.</div>';
      return;
    }
    var release = card.verified_release_s === null ? "unknown" : fmtSec(card.verified_release_s);
    el.innerHTML =
      '<div class="card-head"><h2>Confirmed rep</h2>' +
        '<button type="button" class="link" id="v12Legacy">Legacy fallback</button></div>' +
      '<div class="v12-summary">' +
        '<div><span>Rep</span><strong>#' + esc(card.rep_number) + '</strong></div>' +
        '<div><span>Window</span><strong>' + esc(fmtSec(card.window_start_s)) + ' – ' +
          esc(fmtSec(card.window_end_s)) + '</strong></div>' +
        '<div><span>Release</span><strong>' + esc(release) + '</strong></div>' +
        '<div><span>Outcome</span><strong class="v12-out ' + esc(outcomeClass(card.outcome)) +
          '">' + esc(card.outcome || "—") + '</strong></div>' +
      '</div>' +
      '<div class="v12-section-title">Starting positions · ' + esc(card.age) + ' ' +
        esc(card.phase) + ' · read-only</div>' +
      '<div class="v12-poslist">' + startsTable(card) + '</div>' +
      '<div class="v12-section-title">Rate one linked player</div>' +
      ratingCard(card);
    var legacy = document.getElementById("v12Legacy");
    if (legacy) legacy.addEventListener("click", function () {
      document.body.classList.remove("v12-active");
      if (window.FCG_V12_READONLY !== undefined) window.FCG_V12_READONLY = false;
    });
    var save = document.getElementById("v12Save");
    if (save) save.addEventListener("click", function () { saveCurrent(card); });
    var exp = document.getElementById("v12Export");
    if (exp) exp.addEventListener("click", exportResults);
    $$(".v12-pos", el).forEach(function (row) {
      row.addEventListener("click", function () {
        if (row.classList.contains("active") || !rateable(card).some(function (x) {
          return x.start_key === row.dataset.start; })) return;
        ui.currentStart = row.dataset.start; renderWorkspace();
      });
    });
  }

  function $$(sel, root) {
    return Array.prototype.slice.call((root || document).querySelectorAll(sel));
  }

  function currentReviewer() {
    var r = document.getElementById("reviewer");
    return r ? (r.value || "") : "";
  }

  function saveCurrent(card) {
    var g = globals(), at = new Date().toISOString();
    var st = readLocalState(), active = activeState();
    var list = rateable(card);
    var s = list.filter(function (x) { return x.start_key === ui.currentStart; })[0];
    if (!s) return;
    var comment = (document.getElementById("v12Comment") || {}).value || "";
    var focusIds = (card.assess_focus_ids || []).slice();
    var week = weekFocusIds(g.S, card.age);
    week.filter(function (id) { return focusIds.indexOf(id) < 0; })
      .forEach(function (id) { focusIds.push(id); });
    var results = [];
    focusIds.forEach(function (id) {
      var sel = document.querySelector('.v12-focus select[data-focus="' + id + '"]');
      var value = sel ? sel.value : "";
      var out = sel ? null : true;
      results.push(saveRating(st, active, {
        start_key: s.start_key, rep_key: card.rep_key,
        player_key: s.player_key, link_revision: s.link_revision,
        rep_revision: card.revision, focus_id: id,
        rating: out ? null : (value || null), comment: comment,
        reviewer: currentReviewer(), criteria_version: card.criteria_version,
        at: at
      }));
    });
    writeLocalState(st);
    var ok = results.filter(function (r) { return r.ok; }).length;
    var blocked = results.length - ok;
    toast(ok + " rating rows saved" + (blocked ? " · " + blocked + " blocked (audit kept)" : "") +
      " · gated at save", blocked ? "bad" : "good");
    /* §6.3: next linked position in this rep, then next confirmed rep. */
    var idx = list.map(function (x) { return x.start_key; }).indexOf(ui.currentStart);
    if (idx >= 0 && idx + 1 < list.length) ui.currentStart = list[idx + 1].start_key;
    else {
      var ci = ui.cards.map(function (c) { return c.rep_key; }).indexOf(card.rep_key);
      var next = ui.cards[(ci + 1) % ui.cards.length];
      ui.current = next.rep_key;
      var nl = rateable(next);
      ui.currentStart = nl.length ? nl[0].start_key : "";
      seekTo(next.window_start_s);
    }
    renderAll();
  }

  function exportResults() {
    var g = globals(), st = readLocalState();
    var res = exportIndividualResults(st, activeState());
    if (!res.exported.length) {
      toast("No publishable individual results · " + res.skipped.length +
        " blocked (audit kept)", "bad");
      return;
    }
    var csv = g.C.toCsvV12 ? g.C.toCsvV12(res.exported, ",") : "";
    if (!csv) { toast("Export unavailable", "bad"); return; }
    var blob = new Blob([csv], { type: "text/csv;charset=utf-8" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "fcg-v12-individual-results.csv";
    document.body.appendChild(a); a.click();
    setTimeout(function () { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
    toast(res.exported.length + " results exported · " + res.skipped.length +
      " stale rows skipped", "good");
  }

  function seekTo(t) {
    var v = document.getElementById("video");
    if (v && isFinite(t)) { try { v.currentTime = Number(t); v.pause(); } catch (e) {} }
  }

  function toast(msg, kind) {
    var t = document.getElementById("toast");
    if (!t) return;
    t.textContent = msg;
    t.className = "toast " + (kind || "");
    t.hidden = false;
    setTimeout(function () { t.hidden = true; }, 4200);
  }

  function renderAll() {
    var reps = document.getElementById("v12Reps");
    if (reps) {
      reps.innerHTML = '<span class="v12-top-label">W15 · confirmed reps</span>' +
        '<div class="v12-reps">' + repButtons() + '</div>' +
        '<span class="v12-top-note">' + ui.cards.length + ' reps · read-only from exchange</span>';
      $$(".v12-rep", reps).forEach(function (b) {
        b.addEventListener("click", function () {
          ui.current = b.dataset.rep;
          var c = ui.cards.filter(function (x) { return x.rep_key === ui.current; })[0];
          var list = rateable(c);
          ui.currentStart = list.length ? list[0].start_key : "";
          seekTo(c.window_start_s);
          renderAll();
        });
      });
    }
    renderWorkspace();
  }

  function init() {
    if (typeof document === "undefined") return false;
    var reps = document.getElementById("v12Reps"),
        card = document.getElementById("v12Workspace");
    if (!reps || !card) return false;
    ui.el = card;
    var g = globals(), active = activeState();
    ui.cards = buildRepCards(g.K, g.P, { links: active.links, scope: g.S });
    if (!ui.cards.length) {
      reps.innerHTML = '<span class="v12-top-label">W15 · no published reps</span>';
      card.innerHTML = '<div class="v12-empty">No confirmed reps in the published payload.</div>';
      return true;
    }
    ui.current = ui.cards[0].rep_key;
    var list = rateable(ui.cards[0]);
    ui.currentStart = list.length ? list[0].start_key : "";
    document.body.classList.add("v12-active");
    renderAll();
    return true;
  }

  var api = {
    globals: globals,
    repKeyOf: repKeyOf, startKeyOf: startKeyOf, agePhaseOf: agePhaseOf,
    buildRepCards: buildRepCards, activeFocusIds: activeFocusIds,
    weekFocusIds: weekFocusIds,
    activeState: activeState, gate: gate, ratingId: ratingId,
    saveRating: saveRating, exportIndividualResults: exportIndividualResults,
    filterEvents: filterEvents, gateEventForSync: gateEventForSync,
    isStructuralTrackingInput: isStructuralTrackingInput,
    readLocalState: readLocalState, writeLocalState: writeLocalState,
    init: init
  };
  if (typeof document !== "undefined") {
    /* The module is the last script in index.html; init now if the containers
       already exist, otherwise defer. Avoids a DOMContentLoaded race. */
    if (!init()) document.addEventListener("DOMContentLoaded", init);
  }
  return api;
});
