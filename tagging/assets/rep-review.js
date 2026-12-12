/* Approved rep review + compact laptop workspace for /tagging.
   Self-contained: no app.js changes, no cloud writes, no new data.
   Source: data/rep-review.js (generated from the approved rep inbox).

   REDESIGN LAYER: one horizontal rep selection bar (team, drill, approval
   status, all 13 reps, success/fail summary); the selected rep fills with its
   OWN approved color and picks dark/white ink for contrast. Video playback
   and [ / ] keyboard stepping keep the highlight in sync. The 65/35
   workspace, top navigation and selected-player tagging panel are built by
   moving EXISTING app.js nodes, so every listener, validation rule and save
   path stays exactly where it was.

   REP-ONLY TAGGING: on the approved clip, a player tag may use ONLY one of the
   13 approved windows. Manual start/end markers (buttons, keyboard S/E and the
   phone marker actions) are blocked, and every saved tag gets the full rep key
   as a #rep= mark in the comment column. Free time selection stays available
   in Drillbox mode. Coach checks, the gaps tab and the 16-column Copy checks
   CSV are still in the data/CSV; the UI hides them for speed. */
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
  var lastMsg = "";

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
  /* Relative luminance -> dark or light ink on the rep's own fill. */
  function inkFor(rgb) {
    var m = /^#?([0-9a-f]{6})$/i.exec(String(rgb || ""));
    if (!m) return "#F4F7FA";
    var n = parseInt(m[1], 16);
    var c = [(n >> 16) & 255, (n >> 8) & 255, n & 255].map(function (v) {
      var x = v / 255;
      return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4);
    });
    var l = 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2];
    return l > 0.34 ? "#071824" : "#F4F7FA";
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
        : "Play rep #" + ((b.dataset && b.dataset.rep) || "") + " · " +
          ((b.dataset && b.dataset.color) || "") +
          " · set its window, then tag a player and rate the focus points";
    });
    host.classList.toggle("rr-reponly", on);
    var note = document.getElementById("rrGateNote");
    if (note) note.textContent = on
      ? "REP-ONLY · player tags must use one of the 13 approved reps · own time slots: Drillbox mode only"
      : (clip ? "DRILLBOX · mark your own ≥ 20 s window" : "");
  }
  /* Only one active rep. The fill colour is the rep's OWN approved color. */
  function activeRow(id) {
    Array.prototype.forEach.call(host.querySelectorAll(".rr-rep.active"),
      function (x) { x.classList.remove("active"); });
    var b = host.querySelector('.rr-rep[data-rep="' + String(id).replace(/"/g, "") + '"]');
    if (b) b.classList.add("active");
    syncTagPanel();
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
    var ps = document.getElementById("playerSearch");
    if (ps) setTimeout(function () { try { ps.focus({ preventScroll: true }); } catch (e) {} }, 300);
    render("rep #" + r.id + " " + fmt(r.start) + "–" + fmt(r.end) +
      " · markers set · pick a player and rate every focus point · saves as " + repMark(r));
    activeRow(r.id);
  }
  /* One click on a rep button: select it (markers + rep key) AND play exactly
     that window. Same approved-window data, same app-owned video element. */
  function playRep(r) {
    var v = document.getElementById("video");
    if (!v) return;
    watchStart = r.start;
    watchEnd = r.end;
    try { v.currentTime = r.start; v.play(); } catch (e) {}
  }
  function chooseRep(id) {
    var r = repById(id);
    tagRep(id);
    if (r) playRep(r);
  }
  function stepRep(delta) {
    if (!D.reps.length) return;
    var i = 0;
    for (var k = 0; k < D.reps.length; k++) {
      if (String(D.reps[k].id) === chosenRep) { i = k; break; }
    }
    var next = Math.min(D.reps.length - 1, Math.max(0, i + delta));
    if (next !== i || !chosenRep) chooseRep(D.reps[next].id);
  }
  /* Pause when a watched rep window ends, so the frame stays in view; while
     playing, keep the active highlight on the rep actually on screen. */
  var vEl = document.getElementById("video");
  if (vEl) vEl.addEventListener("timeupdate", function () {
    if (watchEnd !== null &&
        (vEl.currentTime >= watchEnd - 0.04 || vEl.currentTime < watchStart - 0.6)) {
      watchEnd = null;
      try { vEl.pause(); } catch (e) {}
      return;
    }
    if (!vEl.paused && vEl.currentTime != null) {
      for (var i = 0; i < D.reps.length; i++) {
        var r = D.reps[i];
        if (vEl.currentTime >= r.start && vEl.currentTime < r.end) {
          if (chosenRep !== String(r.id)) {
            chosenRep = String(r.id);
            activeRow(r.id);
          }
          break;
        }
      }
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

  /* One horizontal row: color swatch, rep number, approved outcome mark.
     --rc/--rc-ink carry the rep's own approved color and contrast ink so the
     selected button can fill without any layout movement. */
  function repStrip() {
    return '<div class="rr-strip" role="group" aria-label="Approved reps">' +
      D.reps.map(function (r) {
        var final = r.approved || r.proposed;
        var mark = final === "Success" ? "\u2713" : (final === "Fail" ? "\u2717" : "?");
        var cls = final === "Fail" ? " bad" : (final === "Success" ? " ok" : " unc");
        return '<button class="rr-rep' + cls +
          (chosenRep === String(r.id) ? " active" : "") + '" type="button"' +
          ' style="--rc:' + esc(r.rgb) + ';--rc-ink:' + inkFor(r.rgb) + '"' +
          ' data-rep="' + esc(r.id) + '" data-tag="' + esc(r.id) + '"' +
          ' data-color="' + esc(r.name) + '"' +
          ' data-seek="' + r.start + '" data-end="' + r.end + '"' +
          ' title="Rep #' + esc(r.id) + " · " + esc(r.name) + " · " +
            fmt(r.start) + "\u2013" + fmt(r.end) + " · " + esc(final) +
            '" aria-label="Rep ' + esc(r.id) + " " + esc(final) + '">' +
          '<span class="rr-sw" style="background:' + esc(r.rgb) + '"></span>' +
          '<span class="rr-num">#' + esc(r.id) + '</span>' +
          '<span class="rr-mark">' + mark + '</span></button>';
      }).join("") + '</div>';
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

  /* Technical metadata, gate details, owner and validation notes live in a
     compact popover instead of the working row. Warnings stay visible. */
  function detailsPanel() {
    return '<details class="rr-details" id="rrDetails">' +
      '<summary title="Approval, gate and validation details">ⓘ</summary>' +
      '<div class="rr-details-body">' +
        '<span class="rr-gate-note" id="rrGateNote"></span>' +
        '<div>' + esc(D.gate_reason) + '</div>' +
        '<div>Owner ' + esc(D.approval_owner) + ' · revision ' + esc(D.revision_key.slice(0, 8)) +
          ' · video ' + esc(D.video_id) + '</div>' +
        '<div>16-column checks CSV includes proposed/approved outcomes, windows, ' +
          'color names and observations.</div>' +
        (lastMsg ? '<div class="rr-msg">' + esc(lastMsg) + '</div>' : '') +
      '</div></details>';
  }

  function render(msg) {
    visible();
    lastMsg = msg || "";
    var c = D.counts;
    host.innerHTML =
      '<div class="rr-bar">' +
        '<span class="rr-team">' + esc(D.team) + ' · ' + esc(D.drill) + '</span>' +
        '<span class="rr-badge">' + esc(D.review_status.toUpperCase()) + '</span>' +
        '<span class="rr-badge' + (D.gate_open ? '' : ' warn') + '">' +
          (D.gate_open ? 'GATE OPEN' : 'GATE CLOSED') + '</span>' +
        repStrip() +
        '<span class="rr-summary"><b class="good">' + c.succeed + ' succeed</b>' +
          ' · <b class="bad">' + c.fail + ' fail</b>' +
          ' · <b>' + c.unscored + ' unclear</b> · ' + D.cut_s + 's cut</span>' +
        '<button class="rr-btn ghost" type="button" id="rrCopy">Copy checks</button>' +
        detailsPanel() +
      '</div>';
    applyGateUi();
    syncTagPanel();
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
    if (b.dataset.tag) { chooseRep(b.dataset.tag); return; }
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

  /* ------------------------------------------------------- workspace chrome */
  /* Move REAL nodes (listeners intact) into the restored positions. The top
     navigation reorganisation is laptop-only; the phone keeps the app's own
     stacked layout (mobile.js still owns .clip-select-wrap there). */
  var LAPTOP = window.matchMedia("(min-width:1081px) and (min-height:560px)");
  var navOriginal = [], navWrappers = [];
  function move(id, parent) {
    var n = document.getElementById(id);
    if (n && parent && n.parentNode !== parent) parent.appendChild(n);
    return n;
  }
  function moveNode(n, parent) {
    if (!n || !parent || n.parentNode === parent) return n;
    navOriginal.push({ node: n, parent: n.parentNode, next: n.nextSibling });
    parent.appendChild(n);
    return n;
  }
  function qs(sel) { return document.querySelector ? document.querySelector(sel) : null; }
  /* One horizontal nav row, exact order:
     logo/title · mode toggle · week · team · drill · reviewer · help · export */
  function navMount() {
    if (!LAPTOP.matches || !window.matchMedia) return;
    var topbar = qs(".topbar"), brand = qs(".brand");
    if (!topbar) return;
    var nav = document.getElementById("rrNav");
    if (!nav) {
      nav = document.createElement("div");
      nav.id = "rrNav"; nav.className = "rr-nav";
      if (brand && brand.nextSibling) topbar.insertBefore(nav, brand.nextSibling);
      else topbar.appendChild(nav);
    }
    /* Exact order, enforced on every call so a late-created selector (app.js
       builds #teamSelect on DOMContentLoaded) still lands in the right slot. */
    var items = [
      { node: document.getElementById("modeSwitch") },
      { node: qs(".week-field") },
      { node: document.getElementById("teamSelect"), cls: "rr-nav-team", label: "Team" },
      { node: document.getElementById("clipSelect"), cls: "rr-nav-drill", label: "Drill" },
      { node: qs(".reviewer-field") },
      { node: document.getElementById("extrasToggle") },
      { node: document.getElementById("exportBtn") }
    ];
    var wanted = {};
    items.forEach(function (it) { if (it.cls) wanted[it.cls] = 1; });
    Array.prototype.slice.call(nav.querySelectorAll(".rr-nav-field")).forEach(function (w) {
      var keep = false;
      Object.keys(wanted).forEach(function (c) { if (w.classList.contains(c)) keep = true; });
      if (!keep) w.parentNode.removeChild(w);
    });
    items.forEach(function (it) {
      var n = it.node;
      if (!n) return;
      if (it.cls) {
        var wrap = nav.querySelector("." + it.cls);
        if (!wrap) {
          wrap = document.createElement("div");
          wrap.className = "rr-nav-field " + it.cls;
          var span = document.createElement("span");
          span.textContent = it.label;
          wrap.appendChild(span);
          if (navWrappers.indexOf(wrap) < 0) navWrappers.push(wrap);
        }
        if (n.parentNode !== wrap) {
          if (n.parentNode) navOriginal.push({ node: n, parent: n.parentNode, next: n.nextSibling });
          wrap.appendChild(n);
        }
        nav.appendChild(wrap);            /* enforce left-to-right order */
      } else {
        if (n.parentNode !== nav) moveNode(n, nav);
        else nav.appendChild(n);
      }
    });
    document.body.classList.add("rr-nav-on");
  }
  function navUnmount() {
    var nav = document.getElementById("rrNav");
    if (!nav) return;
    navWrappers.forEach(function (w) {
      var n = w.querySelector("select");
      if (!n) return;
      var o = navOriginal.filter(function (x) { return x.node === n; })[0];
      if (o) o.parent.insertBefore(n, o.next && o.next.parentNode === o.parent ? o.next : null);
    });
    navOriginal.slice().reverse().forEach(function (o) {
      if (o.node === nav || nav.contains(o.node)) return;
      o.parent.insertBefore(o.node, o.next && o.next.parentNode === o.parent ? o.next : null);
    });
    navOriginal = []; navWrappers = [];
    nav.parentNode.removeChild(nav);
    document.body.classList.remove("rr-nav-on");
  }
  function buildChrome() {
    if (LAPTOP.matches) navMount(); else navUnmount();
    /* Legacy behaviour: the mode toggle lives in the topbar on every screen. */
    if (!LAPTOP.matches) move("modeSwitch", qs(".topbar"));
    var tb = qs(".transport-buttons");
    if (tb && document.createElement && !document.getElementById("rrFullscreen")) {
      var fs = document.createElement("button");
      fs.className = "icon-btn"; fs.id = "rrFullscreen"; fs.type = "button";
      fs.title = "Fullscreen video (Esc to exit)"; fs.textContent = "⛶";
      fs.addEventListener("click", function () {
        var shell = qs(".video-shell");
        if (!shell) return;
        try {
          if (document.fullscreenElement) document.exitFullscreen();
          else if (shell.requestFullscreen) shell.requestFullscreen();
        } catch (e) {}
      });
      tb.appendChild(fs);
    }
    var st = document.getElementById("sameTimeBtn");
    if (st && st.querySelector) {
      var en = st.querySelector(".btn-en");
      if (en) en.textContent = "Same REP, next player";
    }
    syncTagPanel();
  }
  /* Restored Extra information panel: the selected player's name above the
     app's OWN textarea, then the three ORIGINAL action buttons. No assessment
     controls are moved here any more: the rating dropdowns stay in the Teamlist
     rows where app.js created them, with their own listeners intact. */
  function syncTagPanel() {
    if (!LAPTOP.matches) return;
    var name = document.getElementById("rrPlayerName");
    var chip = document.getElementById("rrRepChip");
    var actions = document.getElementById("rrActions");
    var notes = document.getElementById("rrNotes");
    if (!actions || !notes) return;
    var cg = qs(".comment-group");
    if (cg && cg.parentNode !== notes) notes.appendChild(cg);
    ["sameTimeBtn", "clearForm", "saveBtn", "deleteBtn"].forEach(function (id) {
      move(id, actions);
    });
    var row = qs("#teamlistBody .tl-row.picked");
    if (name) {
      var who = row && row.querySelector(".tl-name");
      name.textContent = who ? (who.textContent || "—").replace(/^＋\s*/, "").trim() : "Select a player";
      name.classList.toggle("empty", !who);
    }
    if (chip) {
      var r = repById(chosenRep);
      chip.innerHTML = r
        ? '<span class="rr-sw" style="background:' + esc(r.rgb) + '"></span>REP #' + esc(r.id)
        : '<span class="rr-sw"></span>REP —';
      chip.style.setProperty("--rc", r ? r.rgb : "transparent");
    }
  }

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
    if (k === "[" || k === "]") {
      ev.preventDefault();
      if (ev.stopImmediatePropagation) ev.stopImmediatePropagation(); else ev.stopPropagation();
      stepRep(k === "]" ? 1 : -1);
      return;
    }
    if (k !== "s" && k !== "e") return;
    ev.preventDefault();
    if (ev.stopImmediatePropagation) ev.stopImmediatePropagation(); else ev.stopPropagation();
    formError(gateMessage());
    render(gateMessage());
  }, true);

  var clip = document.getElementById("clipSelect");
  if (clip) clip.addEventListener("change", function () {
    setTimeout(function () { chosenRep = ""; visible(); applyGateUi(); buildChrome(); syncTagPanel(); }, 0);
  });
  if (LAPTOP.addEventListener) LAPTOP.addEventListener("change", buildChrome);
  else if (LAPTOP.addListener) LAPTOP.addListener(buildChrome);
  var label = document.getElementById("videoIdLabel");
  if (label && window.MutationObserver) {
    new MutationObserver(function () { visible(); applyGateUi(); }).observe(label,
      { childList: true, characterData: true, subtree: true });
  }
  if (window.MutationObserver) {
    var tf = document.getElementById("tagForm");
    if (tf) new MutationObserver(function () { applyGateUi(); syncTagPanel(); }).observe(tf,
      { attributes: true, attributeFilter: ["data-mode"] });
    new MutationObserver(function () { applyGateUi(); syncTagPanel(); }).observe(document.body,
      { attributes: true, attributeFilter: ["data-tagMode"] });
    var tb = document.getElementById("teamlistBody");
    if (tb) new MutationObserver(syncTagPanel).observe(tb,
      { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
    var sa = document.getElementById("stageActions");
    if (sa) new MutationObserver(syncTagPanel).observe(sa, { childList: true });
    var tlp = document.getElementById("teamlistPanel");
    if (tlp) new MutationObserver(syncTagPanel).observe(tlp, { childList: true });
  }
  /* app.js builds #teamSelect on DOMContentLoaded, so the nav must be mounted
     AFTER the app's own init (its listener was registered first). */
  if (document.readyState === "loading")
    document.addEventListener("DOMContentLoaded", function () { setTimeout(buildChrome, 0); });
  else setTimeout(buildChrome, 0);
  render();
})();
