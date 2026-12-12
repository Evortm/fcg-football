/* 14 — RESTORE: original individual player-tag workflow (additive UI layer).
   No app.js / core.js / cloud / tag-schema changes. The real Teamlist rows keep
   their own Weeklijst averages, CA / 1-5 dropdowns and OUT columns. The real
   comment textarea, the three real action buttons and the real selectors are
   only MOVED, so all listeners, validation, #rep= marks and queueUpsert stay
   exactly where the app put them.

   Adds only: one POS tracking-color column (clickable circle + palette),
   per-(REP, player) comment drafts, unique-color enforcement when 2+ players
   share one REP, the objective bar above the video and inline shortcut caps.
   No P1-P4 slots, no player limit, no second assessment table. */
(function () {
  "use strict";
  var D = window.FCG_REP_REVIEW;
  var host = document.getElementById("repReview");
  var body = document.getElementById("teamlistBody");
  var head = document.getElementById("teamlistHead");
  var panel = document.getElementById("rrTagPanel");
  if (!D || !host || !body || !head || !panel) return;

  var KEY = "fcg.tagrestore.v1." + D.cycle_id;
  var POSCOL = "30px ";
  var LAPTOP = window.matchMedia("(min-width:1081px) and (min-height:560px)");
  /* Tracking colors are their OWN palette. Never derived from --rc / REP colors.
     Only 8 clearly distinct, solid colors: no shade ramps / near-duplicates.
     Coaches never track 10 players in one REP, so 8 is plenty. */
  var COLORS = [
    { name: "Red", hex: "#FF4D5E" }, { name: "Orange", hex: "#FF9F1C" },
    { name: "Yellow", hex: "#FFE04B" }, { name: "Green", hex: "#4BD07A" },
    { name: "Blue", hex: "#4A7DFF" }, { name: "Purple", hex: "#A06BE8" },
    { name: "Pink", hex: "#F472C0" }, { name: "White", hex: "#F2F6FA" }
  ];
  /* Old 20-color palette names stay readable: previously saved #track= tokens
     and localStorage choices fold into the closest clear color instead of
     silently losing their tracking color. */
  var ALIASES = {
    coral: "Red", brown: "Orange", amber: "Yellow", lime: "Yellow",
    mint: "Green", teal: "Green", cyan: "Blue", sky: "Blue",
    violet: "Purple", magenta: "Purple", grey: "White", silver: "White",
    gray: "White"
  };
  var state = load();
  var pending = false, restoring = false, bypass = false, lastPick = "", lastRep = "";

  function load() {
    try {
      var s = JSON.parse(localStorage.getItem(KEY) || "{}");
      return { players: (s && s.players) || {}, reps: (s && s.reps) || {},
               notes: (s && s.notes) || {} };
    } catch (e) { return { players: {}, reps: {}, notes: {} }; }
  }
  function save() { try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) {} }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function repById(id) {
    for (var i = 0; i < D.reps.length; i++)
      if (String(D.reps[i].id) === String(id)) return D.reps[i];
    return null;
  }
  function repKey(r) { return r.key || D.cycle_id + ":" + r.id; }
  function activeRep() {
    if (host.hidden) return "";
    var b = host.querySelector(".rr-rep.active");
    return b ? String(b.dataset.rep) : "";
  }
  function pickedId() {
    var r = body.querySelector(".tl-row.picked");
    return r ? r.dataset.playerId : "";
  }
  function rowFor(pid) {
    var rows = body.querySelectorAll(".tl-row");
    for (var i = 0; i < rows.length; i++)
      if (rows[i].dataset.playerId === pid) return rows[i];
    return null;
  }
  function shortName(pid) {
    var m = /^\d{4}-([^-]+)-/.exec(String(pid || ""));
    if (m) return m[1];
    var row = rowFor(pid), n = row && row.querySelector(".tl-name");
    return n ? (n.textContent || "").replace(/^＋\s*/, "").trim() : String(pid || "");
  }
  function byName(n) {
    for (var i = 0; i < COLORS.length; i++)
      if (COLORS[i].name.toLowerCase() === String(n || "").toLowerCase()) return COLORS[i];
    return null;
  }
  function token(n) { return String(n || "").replace(/[^a-z0-9]/gi, "").toLowerCase(); }
  /* Resolve a canonical name or a legacy shade to one of the 8 clear colors. */
  function canon(n) {
    var s = String(n || "").toLowerCase();
    for (var i = 0; i < COLORS.length; i++)
      if (COLORS[i].name.toLowerCase() === s) return COLORS[i].name;
    return ALIASES[token(n)] || "";
  }
  function byToken(t) { return canon(t); }
  function hexOf(n) { var c = byName(canon(n)); return c ? c.hex : ""; }
  /* Color state is keyed by REP ID + player ID, never by a position. */
  function colorOf(rid, pid) {
    var s = state.reps[String(rid)];
    return canon((s && s[pid]) || "");
  }
  function setColor(rid, pid, name) {
    if (!rid || !pid) return;
    var k = String(rid), s = state.reps[k] || (state.reps[k] = {});
    name = canon(name);
    if (name) { s[pid] = name; state.players[pid] = name; }
    else delete s[pid];
    save();
  }
  function stripTrack(s) { return String(s || "").replace(/\s*#track=\S+/gi, "").trim(); }
  function stripRep(s) { return String(s || "").replace(/\s*#rep=\S+/gi, "").trim(); }
  function cleanNote(s) {
    return stripTrack(String(s || "").replace(/\s*#drillbox\b/gi, "").replace(/\s*#pos=\S+/gi, ""));
  }
  function noteOf(rid, pid) {
    var n = state.notes[String(rid)];
    return (n && n[pid]) || "";
  }
  function setNote(rid, pid, text) {
    if (!rid || !pid) return;
    var k = String(rid), n = state.notes[k] || (state.notes[k] = {});
    if (text) n[pid] = text; else delete n[pid];
    save();
  }
  function formError(msg) {
    var e = document.getElementById("formError");
    if (e) { e.textContent = msg || ""; e.hidden = !msg; }
  }
  function block(ev, msg) {
    ev.preventDefault();
    if (ev.stopImmediatePropagation) ev.stopImmediatePropagation();
    else ev.stopPropagation();
    formError(msg);
  }

  /* ------------------------------------------------ saved tag = tracking */
  function tracking() {
    var out = [];
    for (var i = 0; i < localStorage.length; i++) {
      var k = localStorage.key(i);
      if (!k || k.indexOf("fcg.tagging.sanitized.v1") !== 0 || /\.beforeClear$/.test(k)) continue;
      try {
        var s = JSON.parse(localStorage.getItem(k)), evs = s && s.events;
        if (!Array.isArray(evs)) continue;
        evs.forEach(function (ev) { if (ev && ev.video_id === D.video_id) out.push(ev); });
      } catch (e) {}
    }
    return out;
  }
  function validPid(p) { return !!p && p !== "DRILLBOX" && p !== "UNKNOWN"; }
  function tagsFor(rid, pid) {
    var r = repById(rid);
    if (!r) return [];
    return tracking().filter(function (ev) {
      if (!validPid(ev.player_id) || (pid && ev.player_id !== pid)) return false;
      var m = /#rep=([^\s]+)/i.exec(String(ev.comment || ""));
      if (m) return m[1] === repKey(r) || m[1] === String(r.id);
      return Math.abs(Number(ev.t_start) - r.start) <= 2 &&
             Math.abs(Number(ev.t_end) - r.end) <= 2;
    });
  }
  function playersIn(rid) {
    var seen = {}, out = [];
    tagsFor(rid).forEach(function (ev) {
      if (!seen[ev.player_id]) { seen[ev.player_id] = 1; out.push(ev.player_id); }
    });
    return out;
  }

  /* Auto-populate tracking colors when available: from this REP's saved tag
     marks first, then the player's last used color / an optional external map.
     A manual correction is never overwritten. Unique within the REP. */
  function autoFill(rid) {
    if (!rid) return;
    var s = state.reps[String(rid)] || (state.reps[String(rid)] = {});
    var used = {};
    Object.keys(s).forEach(function (pid) {
      var c = canon(s[pid]);
      if (c) { s[pid] = c; used[c] = pid; }
    });
    function put(pid, name) {
      name = canon(name);
      if (!pid || !name || s[pid] || used[name] || !byName(name)) return;
      s[pid] = name; used[name] = pid; save();
    }
    tagsFor(rid).forEach(function (ev) {
      var m = /#track=([^\s]+)/i.exec(String(ev.comment || ""));
      if (m) put(ev.player_id, byToken(m[1]));
    });
    var ext = window.FCG_TRACKING_COLORS || {};
    var pids = playersIn(rid), pick = pickedId();
    if (pids.indexOf(pick) < 0 && pick) pids.push(pick);
    pids.forEach(function (pid) {
      put(pid, state.players[pid] || ext[pid] || ext[String(pid).toLowerCase()]);
    });
  }

  /* ------------------------------------------------ POS column + palette */
  function picker() {
    var n = document.getElementById("rtPicker");
    if (n) return n;
    n = document.createElement("div");
    n.id = "rtPicker"; n.className = "rt-picker"; n.hidden = true;
    document.body.appendChild(n);
    return n;
  }
  function closePicker() { var n = document.getElementById("rtPicker"); if (n) n.hidden = true; }
  function openPicker(pid, anchor) {
    var p = picker();
    p.dataset.pid = pid;
    var rid = activeRep(), current = colorOf(rid, pid);
    p.innerHTML = '<div class="rt-picker-head">Tracking color · ' + esc(shortName(pid)) + "</div>" +
      '<div class="rt-swatches">' + COLORS.map(function (c) {
        var used = Object.keys(state.reps[String(rid)] || {}).some(function (k) {
          return k !== pid && colorOf(rid, k) === c.name;
        });
        return '<button type="button" class="rt-sw' + (current === c.name ? " current" : "") +
          '" data-color="' + esc(c.name) + '"' + (used ? ' disabled' : '') +
          ' title="' + esc(c.name) + (used ? " · already used in this REP" : "") + '">' +
          '<span class="rt-sw-dot" style="--tc:' + c.hex + '"></span>' +
          '<span class="rt-sw-name">' + esc(c.name) + "</span></button>";
      }).join("") + "</div>" +
      '<button type="button" class="rt-none" data-color="">No color</button>' +
      '<p class="rt-hint">8 clear colors. One player needs no color. With 2+ players on this REP, each needs a unique color.</p>';
    var r = anchor.getBoundingClientRect();
    p.hidden = false;
    var ph = p.offsetHeight || 220, pw = p.offsetWidth || 190;
    p.style.left = Math.max(6, Math.min(window.innerWidth - pw - 6, r.left - 6)) + "px";
    var top = r.bottom + 6;
    if (top + ph > window.innerHeight - 6) top = Math.max(6, r.top - ph - 6);
    p.style.top = top + "px";
  }
  function applyPosColumn() {
    if (host.hidden) return;
    var t = head.style.gridTemplateColumns;
    if (t && t.indexOf(POSCOL) !== 0) head.style.gridTemplateColumns = POSCOL + t;
    if (!head.querySelector(".rt-head")) {
      var h = document.createElement("span");
      h.className = "rt-head"; h.textContent = "POS";
      h.title = "Tracking color · click a circle to set or correct it";
      head.insertBefore(h, head.firstChild);
    }
    var rid = activeRep();
    Array.prototype.forEach.call(body.querySelectorAll(".tl-row"), function (row) {
      var pid = row.dataset.playerId, cell = row.querySelector(".rt-cell");
      if (!cell) {
        cell = document.createElement("div");
        cell.className = "rt-cell";
        var b = document.createElement("button");
        b.type = "button"; b.className = "rt-dot"; b.dataset.pid = pid;
        b.setAttribute("aria-label", "Tracking color for " + shortName(pid));
        cell.appendChild(b);
        row.insertBefore(cell, row.firstChild);
        var rt = row.style.gridTemplateColumns;
        if (rt && rt.indexOf(POSCOL) !== 0) row.style.gridTemplateColumns = POSCOL + rt;
      }
      var dot = cell.querySelector(".rt-dot"), c = colorOf(rid, pid);
      dot.style.setProperty("--tc", hexOf(c));
      dot.classList.toggle("set", !!c);
      dot.title = shortName(pid) + " · tracking color " + (c || "not set") +
        " · click to set or correct it";
    });
  }

  /* --------------------------------------------------- comment drafts */
  /* One draft per (REP, player). Switching players never copies ratings
     (app.js already resets them) and never copies comments. */
  function restoreNote(rid, pid) {
    var c = document.getElementById("comment");
    if (!c) return;
    var text = noteOf(rid, pid);
    if (!text && pid) {
      var arr = tagsFor(rid, pid);
      if (arr.length) text = cleanNote(stripRep(arr[arr.length - 1].comment));
    }
    restoring = true;
    c.value = (text || "").slice(0, 500);
    try { c.dispatchEvent(new Event("input", { bubbles: true })); } catch (e) {}
    restoring = false;
  }
  function syncNotes() {
    var rid = activeRep(), pick = pickedId();
    if (rid !== lastRep) { lastRep = rid; lastPick = ""; }
    if (pick === lastPick) return;
    lastPick = pick;
    restoreNote(rid, pick);
  }

  /* -------------------------------------- unique colors + save marker */
  /* Runs in the capture phase AFTER rep-review.js injected #rep= (both are
     document capture listeners; registration order decides). */
  document.addEventListener("click", function (ev) {
    var t = ev.target && ev.target.closest ? ev.target.closest("button") : null;
    if (!t || (t.id !== "saveBtn" && t.id !== "sameTimeBtn")) return;
    var rid = activeRep();
    if (!rid || host.hidden) return;
    var pid = pickedId(), list = playersIn(rid);
    if (pid && list.indexOf(pid) < 0) list.push(pid);
    if (!bypass && list.length > 1) {
      var used = {}, missing = [], dup = [];
      list.forEach(function (p) {
        var c = colorOf(rid, p);
        if (!c) missing.push(shortName(p));
        else if (used[c]) dup.push(shortName(p));
        else used[c] = p;
      });
      if (missing.length || dup.length) {
        block(ev, "This REP has " + list.length + " players: give each one a unique POS tracking color. " +
          (missing.length ? "Missing: " + missing.join(", ") + ". " : "") +
          (dup.length ? "Duplicate: " + dup.join(", ") + ". " : "") +
          "Click the color circle to set or correct it.");
        return;
      }
    }
    /* #track= travels in the comment column, like #rep= and #drillbox.
       No new column, no schema change. */
    var c = document.getElementById("comment");
    if (!c) return;
    var name = pid ? colorOf(rid, pid) : "";
    var base = stripTrack(String(c.value || "")).trim();
    if (name) base = (base + " #track=" + token(name)).trim();
    var room = 500 - 0;
    c.value = base.slice(0, room);
    try { c.dispatchEvent(new Event("input", { bubbles: true })); } catch (e) {}
  }, true);

  document.addEventListener("click", function (ev) {
    var e = ev.target, dot = e && e.closest ? e.closest(".rt-dot") : null;
    if (dot) {
      ev.preventDefault(); ev.stopPropagation();
      var p = document.getElementById("rtPicker");
      if (p && !p.hidden && p.dataset.pid === dot.dataset.pid) closePicker();
      else openPicker(dot.dataset.pid, dot);
      return;
    }
    var sw = e && e.closest ? e.closest("#rtPicker .rt-sw,#rtPicker .rt-none") : null;
    if (sw) {
      ev.preventDefault(); ev.stopPropagation();
      var pop = document.getElementById("rtPicker");
      setColor(activeRep(), pop && pop.dataset.pid, sw.dataset.color || "");
      closePicker();
      schedule();
      return;
    }
    if (e && e.closest && !e.closest("#rtPicker")) closePicker();
  });
  document.addEventListener("input", function (ev) {
    if (restoring || !ev.target || ev.target.id !== "comment") return;
    var rid = activeRep(), pid = pickedId();
    if (rid && pid) setNote(rid, pid, cleanNote(stripRep(ev.target.value)));
  });

  /* ---------------------------------------------------------- chrome */
  /* The objective bar sits immediately above the video; the Clip heading is
     gone (Team/Drill moved into the top nav by rep-review.js). */
  function placeChrome() {
    if (!LAPTOP.matches) return;
    var obj = document.getElementById("objectiveStrip");
    var shell = document.querySelector(".stage>.video-shell");
    if (obj && shell && (obj.parentNode !== shell.parentNode || obj.nextSibling !== shell)) {
      shell.parentNode.insertBefore(obj, shell);
    }
    var ferr = document.getElementById("formError");
    if (ferr && ferr.parentNode !== panel) panel.appendChild(ferr);
  }
  /* Fastkeys live inside their own buttons, not in a separate hint row. */
  function keycap(id, label) {
    var b = document.getElementById(id);
    if (!b || b.querySelector(".rw-key")) return;
    var k = document.createElement("kbd");
    k.className = "rw-key"; k.textContent = label;
    b.appendChild(k);
  }
  function buildKeys() {
    [["secondBack", "⇧ ←"], ["frameBack", "←"], ["playBtn", "Space"],
     ["frameFwd", "→"], ["secondForward", "⇧ →"]].forEach(function (a) { keycap(a[0], a[1]); });
    ["setStart", "setEnd"].forEach(function (id) {
      var b = document.getElementById(id), k = b && b.querySelector("kbd");
      if (k) k.className = "rw-key";
    });
  }
  /* Success / focus criteria stay readable in the rep details popover. */
  function infoPopover() {
    var d = document.querySelector(".rr-details-body");
    if (!d || document.getElementById("rtInfo")) return;
    var ob = document.getElementById("objectiveText"), ok = document.getElementById("successText");
    var lg = document.getElementById("teamlistLegend");
    var box = document.createElement("div");
    box.id = "rtInfo"; box.className = "rw-info";
    box.innerHTML = "<strong>Coaching criteria</strong>" +
      "<div>Objective · " + esc((ob && ob.textContent || "—").trim()) + "</div>" +
      "<div>Success · " + esc((ok && ok.textContent || "—").trim()) + "</div>" +
      "<div>Focus · " + esc((lg && lg.textContent || "—").replace(/\s+/g, " ").trim().slice(0, 220)) + "</div>";
    d.appendChild(box);
  }
  function sync() {
    placeChrome();
    buildKeys();
    infoPopover();
    if (host.hidden) { closePicker(); return; }
    var rid = activeRep();
    if (rid) autoFill(rid);
    applyPosColumn();
    syncNotes();
  }
  function schedule() {
    if (pending) return;
    pending = true;
    setTimeout(function () { pending = false; sync(); }, 0);
  }

  var repClick = false, clearDraftFor = null;
  document.addEventListener("click", function (ev) {
    if (ev.target && ev.target.closest && ev.target.closest("#repReview .rr-rep[data-rep]")) repClick = true;
    if (ev.target && ev.target.closest && ev.target.closest("#clearForm")) {
      /* Capture BEFORE app.js resetForm() drops the picked row: Clear wipes
         only THIS player's unsaved comment draft, never a saved tag. */
      clearDraftFor = { rid: activeRep(), pid: pickedId() };
    }
  }, true);
  document.addEventListener("click", function (ev) {
    if (repClick) { repClick = false; sync(); }
    if (clearDraftFor) {
      if (clearDraftFor.pid) setNote(clearDraftFor.rid, clearDraftFor.pid, "");
      clearDraftFor = null;
    }
    if (ev.target && ev.target.closest && ev.target.closest("#saveBtn,#sameTimeBtn,#clearForm"))
      setTimeout(sync, 180);
  });
  window.addEventListener("storage", schedule);
  if (LAPTOP.addEventListener) LAPTOP.addEventListener("change", schedule);
  else if (LAPTOP.addListener) LAPTOP.addListener(schedule);
  if (window.MutationObserver) {
    new MutationObserver(schedule).observe(host,
      { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
    new MutationObserver(schedule).observe(body,
      { childList: true, subtree: true, attributes: true, attributeFilter: ["class"] });
    new MutationObserver(schedule).observe(head, { childList: true });
    var st = document.querySelector(".stage");
    if (st) new MutationObserver(schedule).observe(st, { childList: true });
    var eb = document.getElementById("eventBody");
    if (eb) new MutationObserver(schedule).observe(eb, { childList: true });
  }
  schedule();
})();
