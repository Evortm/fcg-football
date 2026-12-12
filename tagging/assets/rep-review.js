/* Approved rep review for /tagging. Self-contained: no app.js changes.
   Source: data/rep-review.js (generated from the approved rep inbox).
   Coach outcomes are PROPOSALS only; the approval owner signs off elsewhere.
   "Tag" turns a rep window into the app's existing start/end markers by
   clicking its own Set start / Set end buttons; player + focus-point ratings
   stay in the normal tag form (no ledger, no cloud writes from here).

   REP-ONLY TAGGING: on the approved clip, a player tag may use ONLY one of the
   13 approved windows. Manual start/end markers (buttons, keyboard S/E and the
   phone marker actions) are blocked, and every saved tag gets the full rep key
   as a #rep= mark in the comment column. Free time selection stays available
   in Drillbox mode, where the coach picks the example window himself. */
(function () {
  "use strict";
  var D = window.FCG_REP_REVIEW;
  var host = document.getElementById("repReview");
  if (!D || !host) return;

  var KEY = "fcg.repcheck.v1." + D.cycle_id;
  var HEADER = [
    "row_type", "cycle_id", "item_id", "border_rgb", "border_name",
    "start_s", "end_s", "proposed_outcome",
    "coach_outcome (Success|Fail|Unclear|Incomplete|No rep)",
    "player_id", "reviewer", "note", "observation",
    "review_status", "approval_owner", "render_sha1"
  ];
  var tab = "reps";
  var state = load();
  var watchEnd = null, watchStart = 0;
  var chosenRep = "", bypassMarkers = false;

  function load() {
    try {
      var s = JSON.parse(localStorage.getItem(KEY) || "{}");
      return { reps: s.reps || {}, gaps: s.gaps || {}, reviewer: s.reviewer || "" };
    } catch (e) { return { reps: {}, gaps: {}, reviewer: "" }; }
  }
  function save() {
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) {}
  }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function fmt(t) {
    var n = Math.round(Number(t) || 0);
    return String(Math.floor(n / 60)) + ":" + ("0" + (n % 60)).slice(-2);
  }
  function reviewer() {
    var el = document.getElementById("reviewer");
    if (!el) return "";
    return el.value === "__other__"
      ? (document.getElementById("reviewerOther") || {}).value || ""
      : el.value || "";
  }
  function videoId() {
    var el = document.getElementById("videoIdLabel");
    return el ? (el.textContent || "").trim() : "";
  }
  function visible() {
    var id = videoId();
    host.hidden = !!(id && id !== D.video_id);
  }
  function repById(id) {
    for (var i = 0; i < D.reps.length; i++) {
      if (String(D.reps[i].id) === String(id)) return D.reps[i];
    }
    return null;
  }
  /* ------------------------------------------------------- rep-only tagging */
  /* Only this clip, only with ALL 13 signed approvals, only for player tags. */
  function approvedRepClip() {
    return videoId() === D.video_id && D.import_status === "approved" &&
      D.counts.approved.attempts === D.reps.length &&
      D.reps.every(function (r) { return !!r.approved; });
  }
  function drillboxMode() {
    var f = document.getElementById("tagForm");
    return (f && f.dataset.mode === "drillbox") || document.body.dataset.tagMode === "drillbox";
  }
  function repGateActive() { return approvedRepClip() && !drillboxMode(); }
  function gateMessage() {
    return "Choose one of the 13 approved reps with Tag before saving. " +
      "Own time slots are only for Drillbox selection.";
  }
  function formError(msg) {
    var e = document.getElementById("formError");
    if (e) { e.textContent = msg; e.hidden = false; }
  }
  function block(ev, msg) {
    ev.preventDefault();
    if (ev.stopImmediatePropagation) ev.stopImmediatePropagation();
    else ev.stopPropagation();
    formError(msg);
    render(msg);
  }
  /* C.fmtTime -> "00:23.000" (or "0:01:03.000" for long clips). */
  function markerSeconds(t) {
    if (!t) return null;
    var parts = String(t).split(":");
    if (parts.length < 2) return null;
    var s = 0;
    for (var i = 0; i < parts.length; i++) {
      var n = Number(parts[i]);
      if (!isFinite(n)) return null;
      s = s * 60 + n;
    }
    return Math.round(s * 1000) / 1000;
  }
  function repFromMarkers() {
    var a = document.getElementById("setStart"), b = document.getElementById("setEnd");
    if (!a || !b || !a.classList.contains("stamped") || !b.classList.contains("stamped")) return null;
    var s = markerSeconds(a.dataset.time), e = markerSeconds(b.dataset.time);
    if (s === null || e === null) return null;
    for (var i = 0; i < D.reps.length; i++) {
      var r = D.reps[i];
      if (r.approved && Math.abs(r.start - s) <= 0.002 && Math.abs(r.end - e) <= 0.002) return r;
    }
    return null;
  }
  function repMark(r) { return "#rep=" + (r.key || D.cycle_id + ":" + r.id); }
  /* The 18-column tag row has no rep column: the comment column carries the
     full rep key, exactly like #drillbox carries the nomination mark. */
  function injectRepMark(r) {
    var c = document.getElementById("comment");
    if (!c) return;
    var mark = repMark(r), base = String(c.value || "")
      .replace(/\s*#rep=\S+/gi, "").trim();
    var room = 500 - mark.length - 1;
    if (base.length > room) base = base.slice(0, Math.max(0, room)).trim();
    c.value = (base + " " + mark).trim();
    if (c.dispatchEvent) {
      try { c.dispatchEvent(new Event("input", { bubbles: true })); } catch (e) {}
    }
  }
  function applyGateUi() {
    var on = repGateActive(), clip = approvedRepClip();
    ["setStart", "setEnd"].forEach(function (id) {
      var b = document.getElementById(id);
      if (!b) return;
      b.disabled = on;
      b.classList.toggle("rr-rep-locked", on);
      if (on) b.title = "Rep-only tagging: choose a rep with Tag. Own time slots: Drillbox mode only.";
      else if (b.classList.contains("rr-rep-locked")) b.removeAttribute("title");
    });
    Array.prototype.forEach.call(document.querySelectorAll("[data-mark]"), function (b) {
      b.disabled = on;
      b.classList.toggle("rr-rep-locked", on);
    });
    Array.prototype.forEach.call(host.querySelectorAll("[data-tag]"), function (b) {
      b.disabled = drillboxMode();
      b.title = b.disabled
        ? "Drillbox mode uses your own window; switch to Player tag to choose a rep."
        : "Use this approved rep window, then tag a player and rate the focus points";
    });
    host.classList.toggle("rr-reponly", on);
    var note = document.getElementById("rrGateNote");
    if (note) note.textContent = on
      ? "REP-ONLY · player tags must use one of the 13 approved reps · own time slots: Drillbox mode only"
      : (clip ? "DRILLBOX · mark your own ≥ 20 s window" : "");
  }
  function activeRow(id) {
    Array.prototype.forEach.call(host.querySelectorAll("tr.active"),
      function (x) { x.classList.remove("active"); });
    var tr = host.querySelector('tr[data-rep="' + String(id).replace(/"/g, "") + '"]');
    if (tr) tr.classList.add("active");
  }
  /* Prefill the app's OWN start/end markers via its existing buttons: no app.js
     changes, no bypass of its validation, lock or save path. */
  function tagRep(id) {
    var r = repById(id), v = document.getElementById("video");
    var b1 = document.getElementById("setStart"), b2 = document.getElementById("setEnd");
    if (!r || !v || !b1 || !b2) { render("Tagging form not ready"); return; }
    var dur = (v.duration && isFinite(v.duration)) ? v.duration : D.cut_s;
    function at(t) {
      try { v.currentTime = Math.min(Math.max(0, t), Math.max(0, dur - 0.001)); } catch (e) {}
    }
    try { v.pause(); } catch (e) {}
    watchEnd = null;
    /* The two marker buttons are disabled in rep-only mode; re-enable them just
       for this sanctioned, programmatic click and let the capture guard pass. */
    bypassMarkers = true;
    b1.disabled = false; b2.disabled = false;
    try {
      at(r.start); b1.click();
      at(r.end); b2.click();
    } finally {
      bypassMarkers = false;
      applyGateUi();
    }
    at(r.start);
    chosenRep = String(r.id);
    var form = document.getElementById("tagForm");
    if (form && form.scrollIntoView) form.scrollIntoView({ behavior: "smooth", block: "start" });
    var ps = document.getElementById("playerSearch");
    if (ps) setTimeout(function () { try { ps.focus({ preventScroll: true }); } catch (e) {} }, 300);
    render("rep #" + r.id + " " + fmt(r.start) + "–" + fmt(r.end) +
      " · markers set · pick a player and rate every focus point · saves as " + repMark(r));
    activeRow(r.id);
  }
  /* Pause when a watched rep window ends, so the frame stays in view. */
  var vEl = document.getElementById("video");
  if (vEl) vEl.addEventListener("timeupdate", function () {
    if (watchEnd === null) return;
    if (vEl.currentTime >= watchEnd - 0.04 || vEl.currentTime < watchStart - 0.6) {
      watchEnd = null;
      try { vEl.pause(); } catch (e) {}
    }
  });

  function options(list, current) {
    return '<option value="">—</option>' + list.map(function (v) {
      return '<option value="' + esc(v) + '"' + (v === current ? " selected" : "") + ">" + esc(v) + "</option>";
    }).join("");
  }
  function outcomeCls(v) {
    return v === "Success" ? "ok" : (v === "Unclear" || v === "Incomplete" ? "unclear" : "");
  }

  function repTable() {
    var rows = D.reps.map(function (r) {
      var v = state.reps[r.id] || "";
      var final = r.approved || r.proposed;
      return '<tr data-rep="' + esc(r.id) + '"' +
        (chosenRep === String(r.id) ? ' class="active"' : "") + '>' +
        '<td><span class="rr-sw" style="background:' + esc(r.rgb) + '"></span><span class="rr-num">#' + esc(r.id) + '</span></td>' +
        '<td>' + esc(r.name) + '</td>' +
        '<td class="rr-time">' + fmt(r.start) + "–" + fmt(r.end) + '</td>' +
        '<td class="rr-out ' + outcomeCls(final) + '"' +
          (r.approved && r.approved !== r.proposed ?
            ' title="Approved by ' + esc(D.approval_owner) + '; proposed was ' + esc(r.proposed) + '"' : "") +
          '>' + esc(final) + (r.approved && r.approved !== r.proposed ? " \u2713" : "") + '</td>' +
        '<td><select class="rr-sel" data-kind="reps" data-id="' + esc(r.id) + '">' +
          options(D.outcomes, v) + '</select></td>' +
        '<td><button class="rr-play" type="button" data-seek="' + r.start + '" data-end="' + r.end +
          '" title="Play exactly this rep window">▶</button></td>' +
        '<td><button class="rr-tag" type="button" data-tag="' + esc(r.id) +
          '" title="Use this window as the start/end markers, then tag a player and rate the focus points">Tag</button></td>' +
        '<td class="rr-obs">' + esc(r.observation) + '</td></tr>';
    }).join("");
    return '<table class="rr-table"><thead><tr><th>Rep</th><th>Color</th><th>Window</th>' +
      '<th>Approved</th><th>Coach outcome</th><th>Watch</th><th>Tag</th><th>Observation</th></tr></thead>' +
      '<tbody>' + rows + '</tbody></table>';
  }

  function gapTable() {
    var rows = D.gaps.map(function (g) {
      var v = state.gaps[g.id] || "";
      return '<tr>' +
        '<td><span class="rr-num">' + esc(g.id) + '</span></td>' +
        '<td class="rr-time">' + fmt(g.start) + "–" + fmt(g.end) + '</td>' +
        '<td class="rr-out">Not checked</td>' +
        '<td><select class="rr-sel" data-kind="gaps" data-id="' + esc(g.id) + '">' +
          options(D.gap_outcomes, v) + '</select></td>' +
        '<td><button class="rr-play" type="button" data-seek="' + g.start + '">▶</button></td>' +
        '</tr>';
    }).join("");
    return '<table class="rr-table"><thead><tr><th>Gap</th><th>Window</th><th>Status</th>' +
      '<th>Coach check</th><th></th></tr></thead><tbody>' + rows + '</tbody></table>';
  }

  function render(msg) {
    visible();
    var c = D.counts;
    var filled = Object.keys(state.reps).filter(function (k) { return state.reps[k]; }).length +
                 Object.keys(state.gaps).filter(function (k) { return state.gaps[k]; }).length;
    host.innerHTML =
      '<div class="rr-head">' +
        '<h3>Rep review · ' + esc(D.team) + " " + esc(D.drill) + '</h3>' +
        '<span class="rr-badge">' + esc(D.review_status.toUpperCase()) + '</span>' +
        '<span class="rr-badge' + (D.gate_open ? '' : ' warn') + '">' +
          (D.gate_open ? 'GATE OPEN' : 'GATE CLOSED') + '</span>' +
        '<span class="rr-meta">' + c.succeed + ' succeed · ' + c.fail + ' fail · ' +
          c.unscored + ' unclear · ' + D.cut_s + 's cut</span>' +
        '<span class="rr-spacer"></span>' +
        '<button class="rr-btn ghost" type="button" id="rrCopy">Copy checks</button>' +
      '</div>' +
      '<div class="rr-body">' +
        '<div class="rr-tabs">' +
          '<button class="rr-tab' + (tab === 'reps' ? ' on' : '') + '" type="button" data-tab="reps">13 reps</button>' +
          '<button class="rr-tab' + (tab === 'gaps' ? ' on' : '') + '" type="button" data-tab="gaps">13 gaps (' +
            Object.keys(state.gaps).filter(function (k) { return state.gaps[k]; }).length + '/13)</button>' +
        '</div>' +
        (tab === "reps" ? repTable() : gapTable()) +
      '</div>' +
      '<div class="rr-foot"><span class="rr-gate-note" id="rrGateNote"></span>' +
        esc(D.gate_reason) + ' · owner ' + esc(D.approval_owner) +
        ' · ' + esc(D.revision_key.slice(0, 8)) + ' · ' + filled + '/26 checks on this device' +
        (msg ? ' · <span class="rr-msg">' + esc(msg) + '</span>' : '') + '</div>';
    applyGateUi();
  }

  function csv() {
    var rev = reviewer();
    var lines = [HEADER.join(",")];
    function cell(v) { return '"' + String(v == null ? "" : v).replace(/"/g, '""') + '"'; }
    D.reps.forEach(function (r) {
      lines.push([
        "REP", D.cycle_id, r.id, r.rgb, r.name, r.start, r.end, r.proposed,
        state.reps[r.id] || "", "", rev, "", r.observation,
        D.review_status, D.approval_owner, D.revision_key
      ].map(cell).join(","));
    });
    D.gaps.forEach(function (g) {
      lines.push([
        "GAP", D.cycle_id, g.id, "", "", g.start, g.end, "Not checked",
        state.gaps[g.id] || "", "", rev, "", "",
        D.review_status, D.approval_owner, D.revision_key
      ].map(cell).join(","));
    });
    return lines.join("\n");
  }

  host.addEventListener("click", function (ev) {
    var b = ev.target.closest ? ev.target.closest("button") : null;
    if (!b) return;
    if (b.dataset.tab) { tab = b.dataset.tab; render(); return; }
    if (b.dataset.tag) { tagRep(b.dataset.tag); return; }
    if (b.dataset.seek !== undefined) {
      var v = document.getElementById("video");
      if (v) {
        watchStart = Number(b.dataset.seek);
        watchEnd = b.dataset.end === undefined ? null : Number(b.dataset.end);
        v.currentTime = watchStart;
        try { v.play(); } catch (e) {}
        var tr = b.closest("tr");
        if (tr && tr.dataset.rep) activeRow(tr.dataset.rep);
      }
      return;
    }
    if (b.id === "rrCopy") {
      var text = csv();
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(function () { render("26 rows copied"); })
          .catch(function () { render("clipboard blocked"); });
      } else { render("clipboard unavailable"); }
    }
  });

  host.addEventListener("change", function (ev) {
    var s = ev.target;
    if (!s.classList || !s.classList.contains("rr-sel")) return;
    state[s.dataset.kind][s.dataset.id] = s.value;
    state.reviewer = reviewer();
    save();
    render("saved on this device");
  });

  /* Capture-phase guard: manual markers blocked; player tags saved ONLY with a
     full approved rep window. app.js handlers are bubble-phase, so stopping the
     event here prevents any marker change or save from reaching them. */
  document.addEventListener("click", function (ev) {
    if (bypassMarkers || !repGateActive()) return;
    var t = ev.target && ev.target.closest ? ev.target.closest("button,[data-mark]") : null;
    if (!t) return;
    if (t.id === "setStart" || t.id === "setEnd" ||
        (t.hasAttribute && t.hasAttribute("data-mark"))) {
      block(ev, gateMessage());
      return;
    }
    if (t.id !== "saveBtn" && t.id !== "sameTimeBtn") return;
    var del = document.getElementById("deleteBtn");
    if (del && !del.hidden) return;    /* editing an existing tag: leave its window alone */
    var r = repFromMarkers();
    if (!r) { block(ev, gateMessage()); return; }
    injectRepMark(r);
  }, true);
  document.addEventListener("keydown", function (ev) {
    if (!repGateActive()) return;
    var tag = ((ev.target && ev.target.tagName) || "").toLowerCase();
    if (tag === "input" || tag === "textarea" || tag === "select" ||
        (ev.target && ev.target.isContentEditable)) return;
    if (ev.ctrlKey || ev.metaKey || ev.altKey) return;
    var k = String(ev.key || "").toLowerCase();
    if (k !== "s" && k !== "e") return;
    ev.preventDefault();
    if (ev.stopImmediatePropagation) ev.stopImmediatePropagation(); else ev.stopPropagation();
    formError(gateMessage());
    render(gateMessage());
  }, true);

  var clip = document.getElementById("clipSelect");
  if (clip) clip.addEventListener("change", function () {
    setTimeout(function () { chosenRep = ""; visible(); applyGateUi(); }, 0);
  });
  var label = document.getElementById("videoIdLabel");
  if (label && window.MutationObserver) {
    new MutationObserver(function () { visible(); applyGateUi(); }).observe(label,
      { childList: true, characterData: true, subtree: true });
  }
  if (window.MutationObserver) {
    var tf = document.getElementById("tagForm");
    if (tf) new MutationObserver(applyGateUi).observe(tf,
      { attributes: true, attributeFilter: ["data-mode"] });
    new MutationObserver(applyGateUi).observe(document.body,
      { attributes: true, attributeFilter: ["data-tagMode"] });
  }
  render();
})();
