/* Approved rep review for /tagging. Self-contained: no app.js changes.
   Source: data/rep-review.js (generated from the approved rep inbox).
   Coach outcomes are PROPOSALS only; the approval owner signs off elsewhere. */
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
      return '<tr data-rep="' + esc(r.id) + '">' +
        '<td><span class="rr-sw" style="background:' + esc(r.rgb) + '"></span><span class="rr-num">#' + esc(r.id) + '</span></td>' +
        '<td>' + esc(r.name) + '</td>' +
        '<td class="rr-time">' + fmt(r.start) + "–" + fmt(r.end) + '</td>' +
        '<td class="rr-out ' + outcomeCls(r.proposed) + '">' + esc(r.proposed) + '</td>' +
        '<td><select class="rr-sel" data-kind="reps" data-id="' + esc(r.id) + '">' +
          options(D.outcomes, v) + '</select></td>' +
        '<td><button class="rr-play" type="button" data-seek="' + r.start + '">▶</button></td>' +
        '<td class="rr-obs">' + esc(r.observation) + '</td></tr>';
    }).join("");
    return '<table class="rr-table"><thead><tr><th>Rep</th><th>Color</th><th>Window</th>' +
      '<th>Approved</th><th>Coach outcome</th><th></th><th>Observation</th></tr></thead>' +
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
      '<div class="rr-foot">' + esc(D.gate_reason) + ' · owner ' + esc(D.approval_owner) +
        ' · ' + esc(D.revision_key.slice(0, 8)) + ' · ' + filled + '/26 checks on this device' +
        (msg ? ' · <span class="rr-msg">' + esc(msg) + '</span>' : '') + '</div>';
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
    if (b.dataset.seek !== undefined) {
      var v = document.getElementById("video");
      if (v) {
        v.currentTime = Number(b.dataset.seek);
        try { v.play(); } catch (e) {}
        var tr = b.closest("tr");
        if (tr && tr.dataset.rep) {
          Array.prototype.forEach.call(host.querySelectorAll("tr.active"),
            function (x) { x.classList.remove("active"); });
          tr.classList.add("active");
        }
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

  var clip = document.getElementById("clipSelect");
  if (clip) clip.addEventListener("change", function () { setTimeout(visible, 0); });
  var label = document.getElementById("videoIdLabel");
  if (label && window.MutationObserver) {
    new MutationObserver(function () { visible(); }).observe(label,
      { childList: true, characterData: true, subtree: true });
  }
  render();
})();
