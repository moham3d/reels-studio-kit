/* Taaraf Studio — reel control room.
 *
 * Self-contained module for reel_detail (/reels/{id}). Injects a gate rail +
 * sticky action bar and Audio / Scenes / Motion / ArtCraft / Review tabs.
 *
 * Rules this module lives by:
 *  - Nothing saves implicitly. Every edit is a *candidate* until an explicit
 *    Save button (with a diff summary confirm) posts it.
 *  - Render / Publish delegate to the existing page controls (#renderBtn,
 *    #publishMenuBtn). There is no second publish path and no bulk publish.
 *  - A locked reel disables every write control with a named reason; a 423
 *    from the server is surfaced readably and re-syncs the lock state.
 *  - Auth goes through window.App.apiFetch (X-Api-Key + media session) when
 *    present, exactly like the rest of the page.
 */
(function () {
  "use strict";
  if (window.__crControlRoom) return;
  window.__crControlRoom = true;

  var reelId = "";
  try {
    reelId = decodeURIComponent((location.pathname.split("/").filter(Boolean).pop()) || "");
  } catch (e) { reelId = ""; }
  if (!reelId || reelId === "reels") return;

  var isLegacy = new URLSearchParams(location.search).get("legacy") === "1";
  if (isLegacy) {
    var mountLegacyBanner = function () {
      var layout = document.getElementById("detailLayout");
      if (!layout || !layout.parentNode) return;
      var bar = document.createElement("div");
      bar.className = "cr-banner cr-banner--candidate";
      bar.style.marginTop = "14px";
      bar.appendChild(document.createTextNode("Legacy detail layout (?legacy=1) — "));
      var a = document.createElement("a");
      a.className = "cr-link";
      a.href = location.pathname;
      a.textContent = "Switch back to Control Room";
      bar.appendChild(a);
      layout.parentNode.insertBefore(bar, layout);
    };
    if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", mountLegacyBanner);
    else mountLegacyBanner();
    return;
  }

  /* ------------------------------------------------------------ utilities */

  function $(id) { return document.getElementById(id); }
  function el(tag, cls, text) {
    var n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  }
  function clone(v) { return v == null ? v : JSON.parse(JSON.stringify(v)); }
  function isObj(v) { return v != null && typeof v === "object" && !Array.isArray(v); }
  function num(v, fallback) {
    var n = typeof v === "number" ? v : parseFloat(v);
    return isFinite(n) ? n : (fallback == null ? NaN : fallback);
  }
  function fmt(v, digits) {
    var n = num(v);
    return isFinite(n) ? n.toFixed(digits == null ? 2 : digits) : "—";
  }
  function sameJson(a, b) { return JSON.stringify(a == null ? null : a) === JSON.stringify(b == null ? null : b); }
  function hashOf(v) {
    var s = JSON.stringify(v == null ? null : v), h = 0;
    for (var i = 0; i < s.length; i++) h = ((h << 5) - h + s.charCodeAt(i)) | 0;
    return String(h) + ":" + s.length;
  }
  function toast(msg, tone) {
    if (window.App && App.toast) App.toast(msg, tone || "info");
  }
  function confirmBox(message, label) {
    if (window.App && App.confirm) return App.confirm(message, label || "Confirm");
    return Promise.resolve(window.confirm(message));
  }
  function escUrl(u) { return String(u || ""); }

  /* ---------------------------------------------------------------- state */

  var S = {
    meta: null,            // GET /reels/api/{id}
    review: null,          // GET /reels/api/{id}/review (404 -> null)
    reviewLoaded: false,
    savedPlan: null,       // GET edit-plan (404 -> null)
    plan: null,            // candidate edit plan (deep clone of savedPlan)
    planValidation: null,  // {hash, result} for the exact candidate validated
    savedSegments: [],     // meta.bgm_segments as saved
    segments: [],          // candidate bgm_segments rows
    bgmTracks: [],         // GET /reels/api/bgm .tracks
    audioTiming: null,     // GET audio-timing (404 -> null)
    savedMotion: null,     // GET motion-plan (404 -> null)
    motion: null,          // candidate motion plan
    motionPreviewHash: "", // candidate hash last previewed unsaved
    previewedThisSession: false,
    busy: {},              // named in-flight operations
    stingResult: null,     // last place-sting computation
    loaded: false,
    loadError: ""
  };

  function locked() { return !!(S.meta && S.meta.locked); }
  function lockReason() {
    return "Reel is locked — unlock it with the lock button in the page header before writing.";
  }
  function planDirty() { return !!S.plan && !sameJson(S.plan, S.savedPlan); }
  function segmentsDirty() { return !sameJson(normSegments(S.segments), normSegments(S.savedSegments)); }
  function motionDirty() { return !!S.motion && !sameJson(S.motion, S.savedMotion); }
  function anyDirty() { return planDirty() || segmentsDirty() || motionDirty(); }
  function dirtyNames() {
    var out = [];
    if (planDirty()) out.push("edit plan");
    if (segmentsDirty()) out.push("BGM segments");
    if (motionDirty()) out.push("motion plan");
    return out;
  }

  /* ------------------------------------------------------------------ api */

  function api(path, opts) {
    opts = opts || {};
    var init = { method: opts.method || "GET", headers: {} };
    if (opts.body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(opts.body);
    }
    var fetcher = (window.App && App.apiFetch)
      ? App.apiFetch(path, init)
      : fetch(path, Object.assign({ credentials: "same-origin" }, init));
    return Promise.resolve(fetcher).then(function (res) {
      return res.text().then(function (text) {
        var data = null;
        try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
        if (!res.ok) {
          var err = new Error(readableError(res.status, data, text));
          err.status = res.status;
          err.code = data && (data.code || data.reason_code);
          err.payload = data;
          if (res.status === 423) refreshMetaOnly();
          throw err;
        }
        return data;
      });
    });
  }
  function readableError(status, data, text) {
    var server = (data && (data.error || data.detail || data.message)) || "";
    if (status === 423) {
      return "Reel locked (423" + (data && data.code ? " " + data.code : "") + "): " +
        (server || "this reel is locked.") +
        " Unlock it with the lock button in the page header, then retry. Nothing was saved.";
    }
    if (status === 401) return "Not connected (401): enter the studio API key to continue.";
    if (status === 409) return "Conflict (409): " + (server || "the server rejected this plan.") + " Nothing was saved.";
    return "Request failed (" + status + ")" + (server ? ": " + server : (text ? ": " + text.slice(0, 300) : ""));
  }
  function apiId(suffix) { return "/reels/api/" + encodeURIComponent(reelId) + (suffix || ""); }

  function setBusy(name, on) {
    if (on) S.busy[name] = true; else delete S.busy[name];
    renderBar();
  }
  function isBusy(name) { return !!S.busy[name]; }

  /* ------------------------------------------------------------- DOM root */

  var root, gatesEl, barEl, reasonsEl, tabsEl, panelsEl, statusEl;
  var tabPanels = {};   // key -> section
  var tabButtons = {};  // key -> button
  var TABS = [
    ["overview", "Overview"],
    ["audio", "Audio"],
    ["scenes", "Scenes & Assets"],
    ["motion", "Motion beats"],
    ["artcraft", "ArtCraft"],
    ["review", "Review"],
    ["publish", "Publish & Reset"]
  ];
  var activeTab = "overview";
  var scenesDynamicEl = null;

  function buildShell() {
    root = el("section", "cr-root");
    root.id = "controlRoom";
    root.setAttribute("aria-label", "Reel control room");

    gatesEl = el("div", "cr-gates");
    gatesEl.setAttribute("aria-label", "Production gates");
    root.appendChild(gatesEl);

    barEl = el("div", "cr-bar");
    root.appendChild(barEl);
    reasonsEl = el("div", "cr-reasons");
    reasonsEl.setAttribute("aria-live", "polite");

    tabsEl = el("div", "cr-tabs");
    tabsEl.setAttribute("role", "tablist");
    tabsEl.setAttribute("aria-label", "Control room panels");
    TABS.forEach(function (t) {
      var b = el("button", "cr-tab", t[1]);
      b.type = "button";
      b.setAttribute("role", "tab");
      b.id = "cr-tab-" + t[0];
      b.setAttribute("aria-controls", "cr-panel-" + t[0]);
      b.addEventListener("click", function () { selectTab(t[0], false); });
      tabButtons[t[0]] = b;
      tabsEl.appendChild(b);
    });
    root.appendChild(tabsEl);

    panelsEl = el("div");
    TABS.forEach(function (t) {
      var p = el("section", "cr-panel");
      p.id = "cr-panel-" + t[0];
      p.setAttribute("role", "tabpanel");
      p.setAttribute("aria-labelledby", "cr-tab-" + t[0]);
      tabPanels[t[0]] = p;
      panelsEl.appendChild(p);
    });
    root.appendChild(panelsEl);

    statusEl = el("div", "cr-small cr-muted");
    statusEl.setAttribute("aria-live", "polite");
    statusEl.style.marginTop = "10px";
    root.appendChild(statusEl);

    // Replace-don't-append: mount Control Room directly after #jobStrip and
    // adopt the live metadata, preview, assets, b-rolls, publishing, and danger
    // panels into dedicated tabs. Hide #detailLayout, #saveBar, and duplicated
    // header Save/Render buttons (keeping #renderBtn in DOM for click delegation).
    var jobStrip = $("jobStrip");
    var layout = $("detailLayout");
    if (jobStrip && jobStrip.parentNode) jobStrip.parentNode.insertBefore(root, jobStrip.nextSibling);
    else if (layout && layout.parentNode) layout.parentNode.insertBefore(root, layout);
    else (document.querySelector("main") || document.body).appendChild(root);

    if (layout) layout.hidden = true;
    var saveBar = $("saveBar");
    if (saveBar) saveBar.hidden = true;
    var headerSave = $("headerSaveBtn");
    if (headerSave) headerSave.hidden = true;
    var headerRender = $("renderBtn");
    if (headerRender) headerRender.hidden = true;
    if ($("authLock") && !$("authLock").hidden) root.hidden = true;

    adoptLegacyPanels();
  }

  function adoptLegacyPanels() {
    // Overview tab: Preview + Metadata/Script form + explicit Save Metadata bar
    var ov = tabPanels.overview;
    var ovHead = el("div", "cr-panel-head");
    var ovTitle = el("div");
    ovTitle.appendChild(el("div", "cr-panel-title", "Overview — preview, identity, presets & script"));
    ovTitle.appendChild(el("p", "cr-panel-sub", "Edit reel metadata, presets, narration script, and cover/background prompts. Nothing saves until you press Save metadata."));
    ovHead.appendChild(ovTitle);
    var metaSaveWrap = el("div", "cr-actions");
    var metaSaveBtn = barButton("Save metadata", "cr-btn--teal", function () {
      var target = $("headerSaveBtn") || document.querySelector('[data-action="save"]');
      if (target) target.click();
    });
    metaSaveBtn.id = "crMetaSaveBtn";
    metaSaveBtn.disabled = true;
    metaSaveWrap.appendChild(metaSaveBtn);
    ovHead.appendChild(metaSaveWrap);
    ov.appendChild(ovHead);

    var dirtyBar = el("div", "cr-banner cr-banner--candidate");
    dirtyBar.id = "crMetaSaveBar";
    dirtyBar.hidden = true;
    dirtyBar.appendChild(el("span", "", "Unsaved metadata/script edits — press Save metadata to persist."));
    dirtyBar.appendChild(el("span", "cr-spacer"));
    dirtyBar.appendChild(barButton("Save metadata", "cr-btn--teal cr-btn--sm", function () {
      var target = $("headerSaveBtn") || document.querySelector('[data-action="save"]');
      if (target) target.click();
    }));
    ov.appendChild(dirtyBar);

    var ovGrid = el("div", "cr-overview-grid");
    ovGrid.setAttribute("data-cr-hosted", "1");
    var form = $("reelForm");
    var previewPanel = $("previewPanel");
    if (form) ovGrid.appendChild(form);
    if (previewPanel) ovGrid.appendChild(previewPanel);
    ov.appendChild(ovGrid);

    // Scenes tab: dynamic shot inspector + persistent adopted Assets & B-rolls
    scenesDynamicEl = el("div");
    scenesDynamicEl.id = "cr-scenes-dynamic";
    tabPanels.scenes.appendChild(scenesDynamicEl);
    var scenesAdopted = el("div", "cr-adopted-grid");
    scenesAdopted.setAttribute("data-cr-hosted", "1");
    var assetsPanel = $("assetsPanel");
    var brollsPanel = $("brollsPanel");
    if (assetsPanel) scenesAdopted.appendChild(assetsPanel);
    if (brollsPanel) scenesAdopted.appendChild(brollsPanel);
    tabPanels.scenes.appendChild(scenesAdopted);

    // Publish & Reset tab: persistent adopted Publishing + Reset & danger zone
    var pub = tabPanels.publish;
    var pubHead = el("div", "cr-panel-head");
    var pubTitle = el("div");
    pubTitle.appendChild(el("div", "cr-panel-title", "Publish & danger zone"));
    pubTitle.appendChild(el("p", "cr-panel-sub", "Single publish workflow with explicit confirmation, plus snapshot reset/restore and permanent deletion."));
    pubHead.appendChild(pubTitle);
    pub.appendChild(pubHead);
    var pubGrid = el("div", "cr-adopted-grid");
    pubGrid.setAttribute("data-cr-hosted", "1");
    var publishPanel = $("publishPanel");
    var dangerPanel = $("dangerPanel");
    if (publishPanel) pubGrid.appendChild(publishPanel);
    if (dangerPanel) pubGrid.appendChild(dangerPanel);
    pub.appendChild(pubGrid);
  }

  function selectTab(key, scroll) {
    activeTab = key;
    TABS.forEach(function (t) {
      var on = t[0] === key;
      tabButtons[t[0]].setAttribute("aria-selected", on ? "true" : "false");
      tabPanels[t[0]].hidden = !on;
    });
    if (scroll) root.scrollIntoView({ behavior: "smooth", block: "start" });
  }

  function flash(node) {
    if (!node) return;
    node.scrollIntoView({ behavior: "smooth", block: "center" });
    node.classList.remove("cr-flash");
    void node.offsetWidth; // restart animation
    node.classList.add("cr-flash");
    setTimeout(function () { node.classList.remove("cr-flash"); }, 3800);
  }
  function setStatus(msg) { if (statusEl) statusEl.textContent = msg || ""; }

  /* ------------------------------------------------------------ gate rail */

  // Furthest gate reached, derived from status / assets / review only.
  // "Previewed" has no persisted server flag, so it lights from a preview run
  // in this session, or implicitly once a later gate is reached.
  function gateState() {
    var m = S.meta || {};
    var assets = m.assets || {};
    var status = String(m.status || "draft");
    var published = status === "published" ||
      !!(m.youtube_url || m.facebook_url || m.instagram_url || m.tiktok_url);
    var rendered = published || status === "rendered" || status === "scheduled" || !!assets.video;
    var review = S.review || m.review || null;
    var reviewed = !!review;
    var reviewBlocked = !!(review && (review.verdict === "needs_changes" || review.blocking));
    var previewed = S.previewedThisSession || reviewed || rendered;
    var furthest = published ? 4 : rendered ? 3 : reviewed ? 2 : previewed ? 1 : 0;
    var evidence = [
      (assets.script ? "script" : "no script") + " · " + (assets.vo ? "VO" : "no VO") +
        " · status " + status,
      S.previewedThisSession ? "preview stills rendered this session"
        : previewed ? "implied by a later gate (no server preview flag)"
        : "no preview rendered yet",
      review
        ? ("verdict " + (review.verdict || "?") +
           (review.score != null ? " · score " + review.score : "") +
           (review.summary ? " · " + review.summary : ""))
        : "no review on record",
      assets.video ? ("final video " + (assets.video.name || "present"))
        : status === "scheduled" ? "scheduled, no final video asset"
        : "no final video yet",
      published
        ? ["youtube_url", "facebook_url", "instagram_url", "tiktok_url"]
            .filter(function (k) { return m[k]; })
            .map(function (k) { return k.replace("_url", ""); }).join(" · ") || "status published"
        : status === "scheduled" ? "scheduled" + (m.scheduled_at ? " · " + m.scheduled_at : "")
        : "not published"
    ];
    return { furthest: furthest, reviewBlocked: reviewBlocked, evidence: evidence };
  }

  function renderGates() {
    if (!gatesEl) return;
    gatesEl.replaceChildren();
    var names = ["Draft", "Previewed", "Reviewed", "Rendered", "Published"];
    var g = gateState();
    names.forEach(function (name, i) {
      var state = i < g.furthest ? "done" : i === g.furthest ? "current" : "todo";
      if (i === 2 && g.reviewBlocked && g.furthest === 2) state = "blocked";
      var gate = el("div", "cr-gate is-" + state);
      var dot = el("span", "cr-gate-dot", state === "done" ? "✓" : state === "blocked" ? "!" : "");
      dot.setAttribute("aria-hidden", "true");
      gate.appendChild(dot);
      gate.appendChild(el("div", "cr-gate-name", name));
      var ev = el("div", "cr-gate-evidence", g.evidence[i]);
      ev.dir = "auto";
      gate.appendChild(ev);
      gatesEl.appendChild(gate);
    });
  }

  /* --------------------------------------------------------- sticky bar */

  function barButton(label, cls, onClick) {
    var b = el("button", "cr-btn" + (cls ? " " + cls : ""), label);
    b.type = "button";
    b.addEventListener("click", onClick);
    return b;
  }
  // Gate a button: disabled with a named reason (title + reasons line).
  function gate(btn, reason, reasons, label) {
    btn.disabled = !!reason;
    btn.title = reason || "";
    if (reason) reasons.push([label, reason]);
    return btn;
  }
  function renderReasons(node, reasons) {
    node.replaceChildren();
    reasons.forEach(function (pair, i) {
      if (i) node.appendChild(document.createTextNode("  ·  "));
      node.appendChild(el("b", "", pair[0] + ":"));
      node.appendChild(document.createTextNode(" " + pair[1]));
    });
    return node;
  }
  // Field edits update candidate state on every keystroke but only refresh
  // the bar/gates immediately; the full panel re-render is deferred until
  // focus leaves the field, so typing never loses focus or eats a click.
  function softEdit() {
    renderGates();
    renderBar();
    clearTimeout(S._softTimer);
    S._softTimer = setTimeout(function tick() {
      var active = document.activeElement;
      if (active && root && root.contains(active) &&
          /^(INPUT|TEXTAREA|SELECT)$/.test(active.tagName)) {
        S._softTimer = setTimeout(tick, 900);
        return;
      }
      renderAll();
    }, 1100);
  }
  // Preserve transient form values (ArtCraft spec, sting inputs, toggles)
  // across panel re-renders.
  function captureTransient() {
    function val(id) { var n = $(id); return n ? n.value : undefined; }
    function checked(id) { var n = $(id); return n ? n.checked : undefined; }
    if ($("cr-ac-spec")) S._ac = {
      format: val("cr-ac-format"), scene: val("cr-ac-scene"),
      duration: val("cr-ac-duration"), qa: checked("cr-ac-qa"), spec: val("cr-ac-spec")
    };
    if ($("cr-gpu-asset")) S._gpu = { scene: val("cr-gpu-scene"), asset: val("cr-gpu-asset") };
    if ($("cr-sting-reveal")) S._stingForm = {
      track: val("cr-sting-track"), reveal: val("cr-sting-reveal"),
      maxBuild: val("cr-sting-maxbuild"), tail: val("cr-sting-tail"), volume: val("cr-sting-volume")
    };
    if ($("cr-motion-align")) S._motionAlign = checked("cr-motion-align");
    if ($("cr-asr-force")) S._asrForce = checked("cr-asr-force");
  }

  function renderBar() {
    if (!barEl) return;
    barEl.replaceChildren();
    var reasons = [];
    var m = S.meta || {};
    var assets = m.assets || {};
    var review = S.review || m.review || null;
    var reviewBlocked = !!(review && (review.verdict === "needs_changes" || review.blocking));
    var renderJob = m.render_job || {};
    var renderActive = renderJob.status === "running" || renderJob.status === "queued";
    var dirty = dirtyNames();

    var lockChip = el("span", "cr-chip " + (locked() ? "cr-chip--locked" : "cr-chip--unlocked"),
      locked() ? "Locked" : "Unlocked");
    lockChip.title = locked() ? lockReason() : "Writes are enabled. Lock/unlock stays with the header lock button.";
    barEl.appendChild(lockChip);

    var editorChip = el("span", "cr-chip");
    editorChip.appendChild(document.createTextNode("Editor "));
    var ed = el("strong", "", m.editor || "(unattributed)");
    ed.dir = "auto";
    editorChip.appendChild(ed);
    barEl.appendChild(editorChip);

    if (dirty.length) {
      barEl.appendChild(el("span", "cr-chip cr-chip--dirty",
        "Unsaved candidate: " + dirty.join(", ")));
    }
    barEl.appendChild(el("span", "cr-bar-spacer"));

    // Preview — candidate plan stills (unsaved) or saved plan; motion fallback.
    var previewBtn = barButton(isBusy("preview") ? "Previewing…" : "Preview", "", function () { runPreview(); });
    var previewReason = "";
    if (!S.loaded) previewReason = S.loadError || "Reel data has not loaded yet.";
    else if (isBusy("preview")) previewReason = "A preview is already running.";
    else if (!S.plan && !S.motion) previewReason = "No edit plan or motion plan to preview — author or save a plan first.";
    barEl.appendChild(gate(previewBtn, previewReason, reasons, "Preview"));

    // Validate — candidate edit plan against plan/validate (no save).
    var validateBtn = barButton(isBusy("validate") ? "Validating…" : "Validate", "", function () { runValidate(true); });
    var validateReason = "";
    if (!S.loaded) validateReason = S.loadError || "Reel data has not loaded yet.";
    else if (isBusy("validate")) validateReason = "Validation is already running.";
    else if (!S.plan) validateReason = "No edit plan loaded to validate.";
    barEl.appendChild(gate(validateBtn, validateReason, reasons, "Validate"));

    // Save plan — only a validated, dirty candidate, and never while locked.
    var saveBtn = barButton(isBusy("savePlan") ? "Saving…" : "Save plan", "cr-btn--teal", function () { savePlan(); });
    var saveReason = "";
    if (!S.loaded) saveReason = S.loadError || "Reel data has not loaded yet.";
    else if (locked()) saveReason = lockReason();
    else if (isBusy("savePlan")) saveReason = "A save is already running.";
    else if (!S.plan) saveReason = "No edit plan loaded.";
    else if (!planDirty()) saveReason = "Candidate matches the saved plan — nothing to save.";
    else if (!S.planValidation || S.planValidation.hash !== hashOf(S.plan))
      saveReason = "Validate the current candidate first (Validate button).";
    else if (!S.planValidation.result.ok)
      saveReason = "Validation is blocking (" +
        ((S.planValidation.result.reason_codes || []).join(", ") || "see Scenes tab") +
        ") — fix the candidate and validate again.";
    barEl.appendChild(gate(saveBtn, saveReason, reasons, "Save plan"));

    // Render — delegates to the existing page button.
    var renderBtn = barButton("Render", "", function () {
      var target = $("renderBtn");
      if (!target) { toast("Existing Render button (#renderBtn) not found on this page.", "error"); return; }
      target.click();
      setStatus("Render handed to the existing page Render button; watch the render job strip above.");
      setTimeout(refreshMetaOnly, 1600);
    });
    var renderReason = "";
    if (!S.loaded) renderReason = S.loadError || "Reel data has not loaded yet.";
    else if (locked()) renderReason = lockReason();
    else if (renderActive) renderReason = "A render job is already " + renderJob.status + ".";
    else if (dirty.length) renderReason = "Unsaved candidate edits (" + dirty.join(", ") +
      ") — render uses the saved plan, so save or discard them first.";
    else if (!S.savedPlan && !S.savedMotion) renderReason = "No saved edit plan or motion plan to render.";
    barEl.appendChild(gate(renderBtn, renderReason, reasons, "Render"));

    // Publish — opens the existing publish menu; no new publish path.
    var publishBtn = barButton("Publish", "cr-btn--gold", function () {
      var menuBtn = $("publishMenuBtn");
      var menu = $("publishMenu");
      if (!menuBtn) { toast("Existing Publish menu (#publishMenuBtn) not found on this page.", "error"); return; }
      if (menu && !menu.open) menuBtn.click();
      menuBtn.scrollIntoView({ behavior: "smooth", block: "center" });
      setStatus("Publish menu opened above — choose the platform there. Nothing publishes from this bar directly.");
    });
    var publishReason = "";
    if (!S.loaded) publishReason = S.loadError || "Reel data has not loaded yet.";
    else if (renderActive) publishReason = "A render job is still " + renderJob.status + " — wait for the final video.";
    else if (!assets.video) publishReason = "No final video yet — render before publishing.";
    else if (dirty.length) publishReason = "Unsaved candidate edits (" + dirty.join(", ") +
      ") — save or discard them so the published video matches the plan on record.";
    else if (reviewBlocked) publishReason = "Latest review is needs_changes" +
      (review && review.score != null ? " (score " + review.score + ")" : "") +
      " — resolve the Review tab failures before publishing.";
    barEl.appendChild(gate(publishBtn, publishReason, reasons, "Publish"));

    var refreshBtn = barButton(isBusy("load") ? "Refreshing…" : "Refresh", "cr-btn--ghost cr-btn--sm", function () {
      if (anyDirty()) {
        confirmBox("Refresh reloads saved state and discards unsaved candidate edits (" +
          dirtyNames().join(", ") + "). Continue?", "Discard & refresh").then(function (ok) {
          if (ok) loadAll(true);
        });
      } else loadAll(true);
    });
    refreshBtn.disabled = isBusy("load");
    barEl.appendChild(refreshBtn);

    renderReasons(reasonsEl, reasons);
    barEl.appendChild(reasonsEl);
    renderTabBadges();
  }

  function renderTabBadges() {
    var dirty = { audio: segmentsDirty(), scenes: planDirty(), motion: motionDirty(), artcraft: false, review: false };
    TABS.forEach(function (t) {
      var b = tabButtons[t[0]];
      if (!b) return;
      b.replaceChildren(document.createTextNode(t[1]));
      if (dirty[t[0]]) {
        var d = el("span", "cr-dot");
        d.title = "Unsaved candidate edits";
        b.appendChild(d);
      }
      if (t[0] === "review" && S.review) {
        var fails = (S.review.checks || []).filter(function (c) { return c.status === "fail"; }).length;
        var badge = el("span", "cr-badge" + (fails ? "" : " cr-badge--ok"),
          fails ? String(fails) : (S.review.score != null ? String(S.review.score) : "ok"));
        badge.title = fails ? fails + " failing review check(s)" : "Review score";
        b.appendChild(badge);
      }
    });
  }

  /* ------------------------------------------------- banners & diff utils */

  function candidateBanner(kind, dirty, changeCount, onDiscard) {
    var b = el("div", "cr-banner " + (locked() ? "cr-banner--locked"
      : dirty ? "cr-banner--candidate" : "cr-banner--saved"));
    var text;
    if (locked()) text = "Locked — read-only. " + lockReason();
    else if (dirty) text = "Candidate — unsaved edits" +
      (changeCount != null ? " (" + changeCount + " change" + (changeCount === 1 ? "" : "s") + ")" : "") +
      ". Nothing is saved until you press the explicit Save button and confirm the diff.";
    else text = "Saved state — edits below become a candidate; nothing saves implicitly.";
    var span = el("span", "", text);
    span.dir = "auto";
    b.appendChild(span);
    b.appendChild(el("span", "cr-spacer"));
    if (dirty && onDiscard && !locked()) {
      var d = barButton("Discard candidate", "cr-btn--ghost cr-btn--sm", onDiscard);
      b.appendChild(d);
    }
    return b;
  }

  function shortVal(v) {
    if (v === undefined) return "—";
    var s = typeof v === "string" ? v : JSON.stringify(v);
    return s.length > 90 ? s.slice(0, 87) + "…" : s;
  }
  // Human diff lines between saved and candidate (objects/arrays, depth-capped).
  function diffLines(saved, candidate, path, out, depth) {
    out = out || []; depth = depth || 0;
    if (out.length >= 60 || sameJson(saved, candidate)) return out;
    if (depth > 4 || !isObj(saved) && !Array.isArray(saved) || !isObj(candidate) && !Array.isArray(candidate)) {
      out.push((path || "(root)") + ": " + shortVal(saved) + " → " + shortVal(candidate));
      return out;
    }
    var keys = {};
    Object.keys(saved || {}).forEach(function (k) { keys[k] = true; });
    Object.keys(candidate || {}).forEach(function (k) { keys[k] = true; });
    Object.keys(keys).sort().forEach(function (k) {
      var p = Array.isArray(candidate) || Array.isArray(saved)
        ? (path || "") + "[" + k + "]" : (path ? path + "." + k : k);
      diffLines(saved ? saved[k] : undefined, candidate ? candidate[k] : undefined, p, out, depth + 1);
    });
    return out;
  }
  function issueList(items) {
    var ul = el("ul", "cr-issues");
    items.forEach(function (it) {
      var li = el("li", "cr-issue cr-issue--" + (it.tone || "warn"));
      if (it.code) {
        li.appendChild(el("code", "", it.code));
        li.appendChild(document.createTextNode(" — "));
      }
      var span = el("span", "", it.text || "");
      span.dir = "auto";
      li.appendChild(span);
      if (it.hint) {
        var h = el("div", "cr-small cr-muted", it.hint);
        h.dir = "auto";
        li.appendChild(h);
      }
      ul.appendChild(li);
    });
    return ul;
  }
  function resultBox(id) {
    var d = el("div", "cr-result");
    if (id) d.id = id;
    return d;
  }
  function showError(box, err) {
    box.replaceChildren(issueList([{ tone: "error", text: (err && err.message) || String(err) }]));
  }

  /* ============================================================ AUDIO TAB */

  function trackByName(name) {
    return S.bgmTracks.filter(function (t) { return t.filename === name; })[0] || null;
  }
  function normSegments(list) {
    return (list || []).map(function (s) {
      return {
        track: String((s && s.track) || ""),
        start_sec: num(s && s.start_sec, 0),
        end_sec: num(s && s.end_sec, 0),
        offset_sec: num(s && s.offset_sec, 0),
        fade_in_sec: num(s && s.fade_in_sec, 0.5),
        fade_out_sec: num(s && s.fade_out_sec, 0.8),
        volume: num(s && s.volume, 0.22)
      };
    });
  }
  // Client-side mirror of bgm_catalog.validate_bgm_segments (server re-checks
  // on PUT): known track, 0<=start<end, offset+window<=duration+0.5, fades
  // within window, same-kind overlaps rejected (sting over bed is allowed).
  function validateSegments(list) {
    var errors = [], warnings = [];
    var rows = normSegments(list);
    rows.forEach(function (s, i) {
      var t = trackByName(s.track);
      if (!s.track || (S.bgmTracks.length && !t))
        errors.push("bgm_segments[" + i + "].track '" + s.track + "' not found in GET /reels/api/bgm.");
      if (!(s.start_sec >= 0 && s.end_sec > s.start_sec))
        errors.push("bgm_segments[" + i + "] must satisfy 0 <= start_sec < end_sec (got " +
          fmt(s.start_sec) + ".." + fmt(s.end_sec) + ").");
      var win = s.end_sec - s.start_sec;
      if (t && num(t.duration_s) > 0 && s.offset_sec + win > num(t.duration_s) + 0.5)
        errors.push("bgm_segments[" + i + "] (" + s.track + ", duration=" + fmt(t.duration_s, 1) +
          "s) is too short for offset_sec=" + fmt(s.offset_sec, 1) + "s + window=" + fmt(win, 1) + "s.");
      if (s.fade_in_sec > win + 1e-6 || s.fade_out_sec > win + 1e-6 ||
          (s.fade_in_sec + s.fade_out_sec) > win + 1e-6)
        errors.push("bgm_segments[" + i + "] fade durations (fade_in_sec=" + fmt(s.fade_in_sec) +
          "s, fade_out_sec=" + fmt(s.fade_out_sec) + "s) exceed segment duration (" + fmt(win) + "s).");
      if (s.volume < 0 || s.volume > 1.5)
        warnings.push("bgm_segments[" + i + "].volume " + s.volume + " is outside 0..1.5; the server clamps it.");
      if (s.offset_sec < 0) warnings.push("bgm_segments[" + i + "].offset_sec is negative; the server clamps it to 0.");
    });
    ["bed", "sting"].forEach(function (kind) {
      var kindRows = rows.map(function (s, i) { return { s: s, i: i, t: trackByName(s.track) }; })
        .filter(function (r) { return r.t && r.t.kind === kind; })
        .sort(function (a, b) { return a.s.start_sec - b.s.start_sec || a.s.end_sec - b.s.end_sec; });
      for (var j = 1; j < kindRows.length; j++) {
        var prev = kindRows[j - 1], cur = kindRows[j];
        if (prev.s.end_sec > cur.s.start_sec + 1e-6)
          errors.push("Overlapping " + kind + " bgm_segments: bgm_segments[" + prev.i + "] (" + prev.s.track +
            " " + fmt(prev.s.start_sec) + ".." + fmt(prev.s.end_sec) + "s) overlaps bgm_segments[" + cur.i +
            "] (" + cur.s.track + " " + fmt(cur.s.start_sec) + ".." + fmt(cur.s.end_sec) + "s).");
      }
    });
    return { errors: errors, warnings: warnings };
  }
  function planDuration() {
    var ends = [0];
    if (S.audioTiming) ends.push(num(S.audioTiming.duration_sec, 0));
    normSegments(S.segments).forEach(function (s) { ends.push(s.end_sec); });
    var p = S.plan || S.savedPlan;
    if (p) ["brolls", "motionOverlays", "captions", "snippets", "scenes"].forEach(function (k) {
      (p[k] || []).forEach(function (it) { if (isObj(it)) ends.push(num(it.endSec != null ? it.endSec : it.end_sec, 0)); });
    });
    return Math.max.apply(null, ends);
  }
  function captionFlags(cap, idx, caps) {
    var flags = [];
    var start = num(cap.startSec), end = num(cap.endSec);
    var dur = end - start;
    var text = String(cap.text || "");
    if (!(end > start)) flags.push("end ≤ start");
    if (dur > 0 && dur < text.length / 22) flags.push("fast read (" + fmt(dur) + "s for " + text.length + " chars)");
    var next = caps[idx + 1];
    if (next && end > num(next.startSec) + 1e-6) flags.push("overlaps next caption");
    var at = S.audioTiming;
    if (at) {
      if (idx === 0 && start < num(at.speech_start_sec, 0) - 0.05)
        flags.push("starts " + fmt(num(at.speech_start_sec) - start) + "s before speech (" + fmt(at.speech_start_sec) + "s)");
      if (end > num(at.duration_sec, 0) + 0.5)
        flags.push("ends past VO duration " + fmt(at.duration_sec) + "s");
    }
    return flags;
  }

  function renderAudio() {
    var panel = tabPanels.audio;
    panel.replaceChildren();
    var head = el("div", "cr-panel-head");
    var titleWrap = el("div");
    titleWrap.appendChild(el("div", "cr-panel-title", "Audio — BGM segments, captions, sting placement"));
    titleWrap.appendChild(el("p", "cr-panel-sub",
      "bgm_segments override bgm_track whenever non-empty; stings may layer over beds, " +
      "same-kind overlaps and over-long fades are rejected (mirrored client-side, re-checked by the server on save). " +
      "Saving uses PUT /reels/api/{id} {bgm_segments} only, and re-mixes the VO+BGM track when a voiceover exists."));
    head.appendChild(titleWrap);
    panel.appendChild(head);
    panel.appendChild(candidateBanner("audio", segmentsDirty(),
      diffLines(normSegments(S.savedSegments), normSegments(S.segments), "bgm_segments").length,
      function () { S.segments = clone(S.savedSegments); S.stingResult = null; renderAll(); }));

    /* ---- ruler ---- */
    var rulerSection = el("div", "cr-section");
    rulerSection.appendChild(el("div", "cr-section-title", "Timeline ruler"));
    rulerSection.appendChild(buildRuler());
    panel.appendChild(rulerSection);

    /* ---- segments editor ---- */
    var segSection = el("div", "cr-section");
    segSection.appendChild(el("div", "cr-section-title", "BGM segments (candidate)"));
    var v = validateSegments(S.segments);
    segSection.appendChild(buildSegmentsTable(v));
    var segActions = el("div", "cr-actions");
    segActions.style.marginTop = "10px";
    var addBtn = barButton("+ Add segment", "cr-btn--sm", function () {
      var bed = S.bgmTracks.filter(function (t) { return t.kind === "bed"; })[0] || S.bgmTracks[0];
      var lastEnd = normSegments(S.segments).reduce(function (m, s) { return Math.max(m, s.end_sec); }, 0);
      S.segments.push({
        track: bed ? bed.filename : "", start_sec: lastEnd, end_sec: lastEnd + 10,
        offset_sec: 0, fade_in_sec: 0.5, fade_out_sec: 0.8, volume: 0.22
      });
      renderAll();
    });
    addBtn.disabled = locked() || !S.bgmTracks.length;
    addBtn.title = locked() ? lockReason() : (!S.bgmTracks.length ? "BGM catalog has not loaded." : "");
    segActions.appendChild(addBtn);
    var saveSegBtn = barButton(isBusy("saveSegments") ? "Saving…" : "Save BGM segments (PUT)", "cr-btn--teal", saveSegments);
    var segReason = locked() ? lockReason()
      : isBusy("saveSegments") ? "A save is already running."
      : !segmentsDirty() ? "Candidate matches saved bgm_segments — nothing to save."
      : v.errors.length ? v.errors.length + " validation error(s) below must be fixed first."
      : "";
    var segReasons = [];
    segActions.appendChild(gate(saveSegBtn, segReason, segReasons, "Save BGM segments"));
    segSection.appendChild(segActions);
    if (segReasons.length) {
      var r = el("div", "cr-reasons");
      renderReasons(r, segReasons);
      segSection.appendChild(r);
    }
    var issues = v.errors.map(function (t) { return { tone: "error", text: t }; })
      .concat(v.warnings.map(function (t) { return { tone: "warn", text: t }; }));
    if (!S.segments.length)
      issues.push({ tone: "warn", text: "No bgm_segments — the single bgm_track bed (" +
        ((S.meta && S.meta.bgm_track) || "none set") + ") applies. Add a segment to switch to segmented mixing." });
    if (issues.length) segSection.appendChild(issueList(issues));
    segSection.appendChild(resultBox("cr-seg-result"));
    panel.appendChild(segSection);

    /* ---- place sting ---- */
    panel.appendChild(buildPlaceSting());

    /* ---- captions lane + transcribe ---- */
    panel.appendChild(buildCaptions());
  }

  function buildRuler() {
    var dur = Math.max(planDuration(), 1);
    var ruler = el("div", "cr-ruler");
    ruler.setAttribute("aria-label", "Audio timeline ruler, 0 to " + fmt(dur, 1) + " seconds");
    var step = dur > 90 ? 15 : dur > 45 ? 10 : 5;
    for (var t = 0; t <= dur + 0.001; t += step) {
      var tick = el("span", "cr-ruler-tick", fmt(t, 0) + "s");
      tick.style.left = (t / dur * 100) + "%";
      ruler.appendChild(tick);
    }
    function lane(label) {
      var l = el("div", "cr-lane");
      l.appendChild(el("span", "cr-lane-label", label));
      ruler.appendChild(l);
      return l;
    }
    function block(laneEl, start, end, cls, label, title, onClick) {
      var b = el("div", "cr-block " + cls, label);
      b.style.left = (Math.max(0, start) / dur * 100) + "%";
      b.style.width = Math.max(0.4, (end - start) / dur * 100) + "%";
      b.title = title;
      if (onClick) b.addEventListener("click", onClick);
      laneEl.appendChild(b);
      return b;
    }
    var bedLane = lane("Beds"), stingLane = lane("Stings");
    var v = validateSegments(S.segments);
    normSegments(S.segments).forEach(function (s, i) {
      var track = trackByName(s.track);
      var kind = track ? track.kind : "bed";
      var invalid = v.errors.some(function (e) { return e.indexOf("bgm_segments[" + i + "]") >= 0; });
      block(kind === "sting" ? stingLane : bedLane, s.start_sec, s.end_sec,
        "cr-block--" + kind + (invalid ? " is-invalid" : ""),
        s.track, "bgm_segments[" + i + "] " + s.track + " " + fmt(s.start_sec) + "–" + fmt(s.end_sec) +
          "s · vol " + s.volume + " · offset " + fmt(s.offset_sec) + "s",
        function () { flash($("cr-seg-row-" + i)); });
    });
    if (S.audioTiming && (S.audioTiming.speech_phrases || []).length) {
      var speechLane = lane("Speech");
      S.audioTiming.speech_phrases.forEach(function (p) {
        block(speechLane, num(p.startSec), num(p.endSec), "cr-block--speech", "",
          "Speech " + fmt(p.startSec) + "–" + fmt(p.endSec) + "s");
      });
    }
    var caps = (S.plan && S.plan.captions) || (S.savedPlan && S.savedPlan.captions) || [];
    if (caps.length) {
      var capLane = lane("Captions");
      caps.forEach(function (c, i) {
        var flags = captionFlags(c, i, caps);
        var b = block(capLane, num(c.startSec), num(c.endSec),
          "cr-block--caption" + (flags.length ? " is-flagged" : ""), String(c.text || ""),
          "Caption " + (i + 1) + " " + fmt(c.startSec) + "–" + fmt(c.endSec) + "s" +
            (flags.length ? " · " + flags.join("; ") : ""));
        b.dir = "auto";
      });
    }
    return ruler;
  }

  function numInput(value, step, onChange) {
    var input = el("input", "cr-input");
    input.type = "number";
    input.step = step || "0.1";
    input.min = "0";
    input.value = value == null ? "" : value;
    input.disabled = locked();
    input.addEventListener("input", function () { onChange(num(input.value, 0)); });
    return input;
  }

  function buildSegmentsTable(v) {
    var wrap = el("div", "cr-table-wrap");
    var table = el("table", "cr-table");
    var thead = el("thead");
    var hr = el("tr");
    ["#", "Track", "Kind", "Start s", "End s", "Offset s", "Fade in s", "Fade out s", "Volume", ""]
      .forEach(function (h) { hr.appendChild(el("th", "", h)); });
    thead.appendChild(hr);
    table.appendChild(thead);
    var tbody = el("tbody");
    if (!S.segments.length) {
      var tr = el("tr");
      var td = el("td", "cr-muted", "No segments. The single bgm_track bed applies until you add one.");
      td.colSpan = 10;
      tr.appendChild(td);
      tbody.appendChild(tr);
    }
    S.segments.forEach(function (seg, i) {
      var track = trackByName(seg.track);
      var invalid = v.errors.some(function (e) { return e.indexOf("bgm_segments[" + i + "]") >= 0; });
      var row = el("tr", invalid ? "is-invalid" : "");
      row.id = "cr-seg-row-" + i;
      row.appendChild(el("td", "cr-num", String(i)));
      var trackTd = el("td", "cr-w-track");
      var select = el("select", "cr-select");
      select.disabled = locked() || !S.bgmTracks.length;
      select.setAttribute("aria-label", "Segment " + i + " track");
      ["bed", "sting"].forEach(function (kind) {
        var group = document.createElement("optgroup");
        group.label = kind === "bed" ? "Beds" : "Stings";
        S.bgmTracks.filter(function (t) { return t.kind === kind; }).forEach(function (t) {
          var opt = el("option", "",
            t.filename + " · " + fmt(t.duration_s, 1) + "s" +
            (kind === "sting" && t.t_hit != null ? " · t_hit " + fmt(t.t_hit) + "s" : ""));
          opt.value = t.filename;
          group.appendChild(opt);
        });
        select.appendChild(group);
      });
      if (seg.track && !track) {
        var missing = el("option", "", seg.track + " (not in catalog)");
        missing.value = seg.track;
        select.appendChild(missing);
      }
      select.value = seg.track || "";
      select.addEventListener("change", function () { seg.track = select.value; renderAll(); });
      trackTd.appendChild(select);
      row.appendChild(trackTd);
      var kindTd = el("td");
      kindTd.appendChild(el("span", "cr-kind cr-kind--" + (track ? track.kind : "snippet"),
        track ? track.kind : "?"));
      row.appendChild(kindTd);
      [["start_sec"], ["end_sec"], ["offset_sec"], ["fade_in_sec"], ["fade_out_sec"], ["volume"]]
        .forEach(function (f) {
          var td = el("td", "cr-w-num");
          var input = numInput(seg[f[0]], f[0] === "volume" ? "0.01" : "0.1", function (val) {
            seg[f[0]] = val;
            softEdit();
          });
          input.setAttribute("aria-label", "Segment " + i + " " + f[0]);
          td.appendChild(input);
          row.appendChild(td);
        });
      var rmTd = el("td");
      var rm = barButton("Remove", "cr-btn--danger cr-btn--sm", function () {
        S.segments.splice(i, 1);
        renderAll();
      });
      rm.disabled = locked();
      rm.title = locked() ? lockReason() : "Remove this candidate segment row";
      rmTd.appendChild(rm);
      row.appendChild(rmTd);
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    return wrap;
  }

  function saveSegments() {
    var v = validateSegments(S.segments);
    if (v.errors.length) { toast("Fix BGM segment validation errors first.", "error"); return; }
    var lines = diffLines(normSegments(S.savedSegments), normSegments(S.segments), "bgm_segments");
    confirmBox("Save BGM segments via PUT /reels/api/" + reelId + "?\n\n" +
      (lines.length ? lines.join("\n") : "(no diff)") +
      "\n\nNon-empty segments override bgm_track. If a voiceover exists the server re-mixes VO+BGM after saving.",
      "Save segments").then(function (ok) {
      if (!ok) return;
      setBusy("saveSegments", true);
      api(apiId(""), { method: "PUT", body: { bgm_segments: normSegments(S.segments) } })
        .then(function (data) {
          S.meta = data || S.meta;
          S.savedSegments = clone((data && data.bgm_segments) || normSegments(S.segments));
          S.segments = clone(S.savedSegments);
          toast("BGM segments saved.", "ok");
          renderAll();
          var box = $("cr-seg-result");
          if (box && data && data.audio_sync)
            box.replaceChildren(issueList([{ tone: "ok", text: "audio_sync: " + JSON.stringify(data.audio_sync) }]));
        })
        .catch(function (err) {
          renderAll();
          var box = $("cr-seg-result");
          if (box) showError(box, err);
          toast(err.message, "error");
        })
        .then(function () { setBusy("saveSegments", false); renderAll(); });
    });
  }

  function buildPlaceSting() {
    var section = el("div", "cr-section");
    section.appendChild(el("div", "cr-section-title", "Place sting (t_hit alignment)"));
    section.appendChild(el("p", "cr-panel-sub",
      "Computes a ready bgm_segments entry so the sting's measured hit lands on the reveal second " +
      "(POST /reels/api/bgm/place-sting). Computing saves nothing; inserting adds a candidate row above."));
    var stings = S.bgmTracks.filter(function (t) { return t.kind === "sting"; });
    var row = el("div", "cr-form-row");
    row.style.marginTop = "10px";
    function field(label, control) {
      var f = el("div", "cr-field");
      f.appendChild(el("label", "", label));
      f.appendChild(control);
      row.appendChild(f);
      return control;
    }
    var stingSelect = el("select", "cr-select");
    stingSelect.id = "cr-sting-track";
    stings.forEach(function (t) {
      var opt = el("option", "", t.filename + (t.t_hit != null ? " · t_hit " + fmt(t.t_hit) + "s" : ""));
      opt.value = t.filename;
      stingSelect.appendChild(opt);
    });
    if (S._stingForm && S._stingForm.track) stingSelect.value = S._stingForm.track;
    field("Sting track", stingSelect);
    var reveal = el("input", "cr-input"); reveal.type = "number"; reveal.step = "0.1"; reveal.min = "0";
    reveal.id = "cr-sting-reveal"; reveal.placeholder = "e.g. 20.6";
    if (S._stingForm) reveal.value = S._stingForm.reveal || "";
    field("Reveal at (s)", reveal);
    var maxBuild = el("input", "cr-input"); maxBuild.type = "number"; maxBuild.step = "0.1"; maxBuild.min = "0";
    maxBuild.id = "cr-sting-maxbuild"; maxBuild.placeholder = "optional";
    if (S._stingForm) maxBuild.value = S._stingForm.maxBuild || "";
    field("Max build (s)", maxBuild);
    var tail = el("input", "cr-input"); tail.type = "number"; tail.step = "0.1"; tail.min = "0";
    tail.id = "cr-sting-tail"; tail.placeholder = "optional";
    if (S._stingForm) tail.value = S._stingForm.tail || "";
    field("Tail (s)", tail);
    var vol = el("input", "cr-input"); vol.type = "number"; vol.step = "0.01"; vol.min = "0"; vol.max = "1.5";
    vol.id = "cr-sting-volume"; vol.placeholder = "suggested";
    if (S._stingForm) vol.value = S._stingForm.volume || "";
    field("Volume", vol);
    var compute = barButton(isBusy("sting") ? "Computing…" : "Compute placement", "", function () {
      var body = { sting: stingSelect.value, reveal_sec: num(reveal.value) };
      if (!isFinite(body.reveal_sec)) { toast("Enter a reveal time in seconds.", "error"); return; }
      if (maxBuild.value !== "") body.max_build_sec = num(maxBuild.value);
      if (tail.value !== "") body.tail_sec = num(tail.value);
      if (vol.value !== "") body.volume = num(vol.value);
      setBusy("sting", true);
      api("/reels/api/bgm/place-sting", { method: "POST", body: body })
        .then(function (data) { S.stingResult = data; })
        .catch(function (err) { S.stingResult = { error: err.message }; toast(err.message, "error"); })
        .then(function () { setBusy("sting", false); renderAll(); });
    });
    compute.disabled = !stings.length || isBusy("sting");
    compute.title = !stings.length ? "No sting tracks in the BGM catalog." : "";
    var btnField = el("div", "cr-field");
    btnField.appendChild(el("label", "", " "));
    btnField.appendChild(compute);
    row.appendChild(btnField);
    section.appendChild(row);

    if (S.stingResult) {
      var box = resultBox();
      if (S.stingResult.error) {
        box.appendChild(issueList([{ tone: "error", text: S.stingResult.error }]));
      } else {
        var seg = S.stingResult.segment || {};
        box.appendChild(issueList([{ tone: "ok", text:
          "Hit lands at " + fmt(S.stingResult.hit_at_sec) + "s · t_hit " + fmt(S.stingResult.t_hit) +
          "s · build " + fmt(S.stingResult.build_sec) + "s · offset " + fmt(S.stingResult.offset_sec) +
          "s · segment " + seg.track + " " + fmt(seg.start_sec) + "–" + fmt(seg.end_sec) +
          "s · volume " + seg.volume }]));
        var insert = barButton("Insert as candidate segment row", "cr-btn--teal cr-btn--sm", function () {
          S.segments.push(clone(seg));
          S.stingResult = null;
          renderAll();
          flash($("cr-seg-row-" + (S.segments.length - 1)));
        });
        insert.disabled = locked();
        insert.title = locked() ? lockReason() : "Adds a candidate row; still needs explicit Save BGM segments";
        insert.style.marginTop = "8px";
        box.appendChild(insert);
      }
      section.appendChild(box);
    }
    return section;
  }

  function buildCaptions() {
    var section = el("div", "cr-section");
    section.id = "cr-captions";
    section.appendChild(el("div", "cr-section-title", "Captions lane & ASR"));
    var at = S.audioTiming;
    if (at) {
      section.appendChild(el("p", "cr-panel-sub",
        "Audio timing: VO " + fmt(at.duration_sec) + "s · speech " + fmt(at.speech_start_sec) +
        "–" + fmt(at.speech_end_sec) + "s · " + (at.pause_count != null ? at.pause_count : "—") +
        " pauses · " + ((at.speech_phrases || []).length) + " speech phrases."));
    } else {
      section.appendChild(el("p", "cr-panel-sub",
        "Audio timing unavailable (no voiceover, or GET audio-timing failed) — caption flags use plan timing only."));
    }
    var caps = (S.plan && S.plan.captions) || (S.savedPlan && S.savedPlan.captions) || [];
    var driftChecks = ((S.review && S.review.checks) || []).filter(function (c) {
      return /^(ASR_|CAPTION_|AUDIO_)/.test(c.reason_code || "") && c.status !== "pass";
    });
    if (driftChecks.length) {
      section.appendChild(issueList(driftChecks.map(function (c) {
        return { tone: c.status === "fail" ? "error" : "warn", code: c.reason_code, text: c.detail };
      })));
    }
    if (!caps.length) {
      section.appendChild(issueList([{ tone: "warn", text: "No captions in the edit plan yet." }]));
    } else {
      var wrap = el("div", "cr-table-wrap");
      wrap.style.marginTop = "10px";
      var table = el("table", "cr-table");
      var hr = el("tr");
      ["#", "Start s", "End s", "Dur s", "Caption", "Flags"].forEach(function (h) {
        hr.appendChild(el("th", "", h));
      });
      var thead = el("thead"); thead.appendChild(hr); table.appendChild(thead);
      var tbody = el("tbody");
      caps.forEach(function (c, i) {
        var flags = captionFlags(c, i, caps);
        var row = el("tr", flags.length ? "is-invalid" : "");
        row.appendChild(el("td", "cr-num", String(i + 1)));
        row.appendChild(el("td", "cr-num", fmt(c.startSec)));
        row.appendChild(el("td", "cr-num", fmt(c.endSec)));
        row.appendChild(el("td", "cr-num", fmt(num(c.endSec) - num(c.startSec))));
        var textTd = el("td", "cr-ar", String(c.text || ""));
        textTd.dir = "auto";
        row.appendChild(textTd);
        row.appendChild(el("td", "cr-small", flags.length ? flags.join("; ") : "—"));
        tbody.appendChild(row);
      });
      table.appendChild(tbody);
      wrap.appendChild(table);
      section.appendChild(wrap);
    }

    /* transcribe controls */
    var actions = el("div", "cr-actions");
    actions.style.marginTop = "14px";
    var forceLabel = el("label", "cr-check");
    var forceBox = el("input");
    forceBox.type = "checkbox";
    forceBox.id = "cr-asr-force";
    forceBox.checked = S._asrForce !== false;
    forceBox.disabled = locked();
    forceLabel.appendChild(forceBox);
    forceLabel.appendChild(document.createTextNode("Force fresh ASR (ignore cache)"));
    actions.appendChild(forceLabel);
    var hasVo = !!(S.meta && S.meta.assets && S.meta.assets.vo);
    var reBtn = barButton(isBusy("transcribe") ? "Transcribing…" : "Re-transcribe only", "", function () {
      runTranscribe(false, forceBox.checked);
    });
    var applyBtn = barButton("Transcribe + apply captions to saved plan", "cr-btn--teal", function () {
      runTranscribe(true, forceBox.checked);
    });
    var reasons = [];
    var baseReason = locked() ? lockReason()
      : !hasVo ? "No voiceover asset to transcribe."
      : isBusy("transcribe") ? "A transcription is already running."
      : "";
    actions.appendChild(gate(reBtn, baseReason, reasons, "Re-transcribe"));
    var applyReason = baseReason ||
      (!S.savedPlan ? "No saved edit plan — apply_captions writes into work/edit_plan.json, which does not exist yet."
      : planDirty() ? "Unsaved edit-plan candidate edits exist — save or discard them first, so applying captions cannot diverge from your candidate."
      : "");
    actions.appendChild(gate(applyBtn, applyReason, reasons, "Apply captions"));
    section.appendChild(actions);
    if (reasons.length) {
      var r = el("div", "cr-reasons");
      renderReasons(r, reasons);
      section.appendChild(r);
    }
    section.appendChild(resultBox("cr-asr-result"));
    return section;
  }

  function runTranscribe(apply, force) {
    var msg = apply
      ? "Transcribe the voiceover and write the aligned captions into the SAVED edit plan " +
        "(work/edit_plan.json captions[] will be overwritten)?\n\nforce=" + force + ", apply_captions=true."
      : "Re-transcribe the voiceover?\n\nforce=" + force + ", apply_captions=false. " +
        "This refreshes the ASR cache (work/asr.json) but does not touch plan captions.";
    confirmBox(msg, apply ? "Apply captions" : "Re-transcribe").then(function (ok) {
      if (!ok) return;
      setBusy("transcribe", true);
      setStatus("Transcribing voiceover (GPU whisper)… this can take a while.");
      api(apiId("/transcribe"), { method: "POST", body: { force: !!force, apply_captions: !!apply } })
        .then(function (data) {
          var lines = [{
            tone: "ok",
            text: "engine " + (data.engine || "?") + " · model " + (data.model || "?") +
              " · duration " + fmt(data.duration_sec) + "s · ASR words " + (data.asr_words_count != null ? data.asr_words_count : "—") +
              " · script words " + (data.script_words_count != null ? data.script_words_count : "—") +
              " · aligned captions " + ((data.aligned_captions || []).length) +
              " · applied_to_plan " + !!data.applied_to_plan
          }];
          (data.warnings || []).forEach(function (w) { lines.push({ tone: "warn", text: String(w) }); });
          if (apply && !data.applied_to_plan)
            lines.push({ tone: "warn", text: "Server did not apply captions to a plan (applied_to_plan=false) — check that a saved edit plan exists." });
          toast(apply ? "Captions applied to saved plan." : "Transcription finished.", "ok");
          setStatus("");
          return loadAll(false).then(function () {
            var box = $("cr-asr-result");
            if (box) box.replaceChildren(issueList(lines));
          });
        })
        .catch(function (err) {
          setStatus("");
          var box = $("cr-asr-result");
          if (box) showError(box, err);
          toast(err.message, "error");
        })
        .then(function () { setBusy("transcribe", false); renderAll(); });
    });
  }

  /* =========================================================== SCENES TAB */

  var CALLIGRAPHY_MODES = [
    ["fill", "Fill — connected Arabic (default)"],
    ["stroke-draw", "Stroke draw — outline tracing"],
    ["stroke-then-fill", "Stroke, then fill"],
    ["letter-reveal", "Letter reveal"]
  ];

  function snippetText(sn) {
    var p = isObj(sn.props) ? sn.props : {};
    return p.text || p.title || sn.title || p.subtitle || sn.subtitle || p.kicker || "";
  }
  function backdropOf(sn) {
    if (isObj(sn.backdrop)) return sn.backdrop;
    if (isObj(sn.props) && isObj(sn.props.backdrop)) return sn.props.backdrop;
    if (sn.backdrop === true || (isObj(sn.props) && sn.props.backdrop === true)) return {};
    return null;
  }
  function setBackdrop(sn, value) {
    // Renderer merges top-level backdrop into props only when props.backdrop
    // is unset, so write both (or delete both) to keep one source of truth.
    if (!isObj(sn.props)) sn.props = {};
    if (value == null) { delete sn.backdrop; delete sn.props.backdrop; }
    else { sn.backdrop = clone(value); sn.props.backdrop = clone(value); }
  }

  function renderScenes() {
    var panel = scenesDynamicEl || tabPanels.scenes;
    panel.replaceChildren();
    var head = el("div", "cr-panel-head");
    var titleWrap = el("div");
    titleWrap.appendChild(el("div", "cr-panel-title", "Scenes inspector — snippets & overlay shots"));
    titleWrap.appendChild(el("p", "cr-panel-sub",
      "Candidate edits to backdrop / calligraphy mode / overlay fades. Validate posts the candidate to " +
      "plan/validate (no save); Save plan (sticky bar) posts it to edit-plan only after validation passes " +
      "for the exact candidate and you confirm the diff."));
    head.appendChild(titleWrap);
    var headActions = el("div", "cr-actions");
    var vBtn = barButton(isBusy("validate") ? "Validating…" : "Validate candidate", "", function () { runValidate(true); });
    vBtn.disabled = !S.plan || isBusy("validate");
    vBtn.title = !S.plan ? "No edit plan loaded." : "";
    headActions.appendChild(vBtn);
    var pBtn = barButton(isBusy("preview") ? "Previewing…" : "Preview stills (candidate)", "", function () { runPreview(); });
    pBtn.disabled = !S.plan || isBusy("preview");
    pBtn.title = !S.plan ? "No edit plan loaded." : "Renders stills from the unsaved candidate; does not save the plan";
    headActions.appendChild(pBtn);
    head.appendChild(headActions);
    panel.appendChild(head);
    panel.appendChild(candidateBanner("scenes", planDirty(),
      S.plan ? diffLines(S.savedPlan, S.plan, "plan").length : null,
      function () { S.plan = clone(S.savedPlan); S.planValidation = null; renderAll(); }));

    if (!S.plan) {
      panel.appendChild(issueList([{ tone: "warn",
        text: "No work/edit_plan.json for this reel yet. Author one via the agent/MCP flow or upload a plan, then Refresh." }]));
      panel.appendChild(resultBox("cr-plan-result"));
      return;
    }

    var shots = el("div", "cr-shots");
    var snippets = S.plan.snippets || [];
    var brolls = S.plan.brolls || [];
    if (!snippets.length && !brolls.length)
      shots.appendChild(issueList([{ tone: "warn", text: "Plan has no snippets or b-rolls." }]));

    snippets.forEach(function (sn, i) { shots.appendChild(snippetCard(sn, i)); });
    brolls.forEach(function (br, i) { shots.appendChild(brollCard(br, i)); });
    panel.appendChild(shots);
    panel.appendChild(resultBox("cr-plan-result"));
    var stills = resultBox("cr-preview-result");
    panel.appendChild(stills);
    if (S._previewFrames) renderPreviewFrames(stills, S._previewFrames);
    if (S.planValidation && S.planValidation.hash === hashOf(S.plan))
      renderValidation($("cr-plan-result"), S.planValidation.result);
  }

  function shotHead(kindLabel, kindCls, idText, start, end, extra) {
    var head = el("div", "cr-shot-head");
    head.appendChild(el("span", "cr-kind " + kindCls, kindLabel));
    head.appendChild(el("span", "cr-shot-id", idText));
    head.appendChild(el("span", "cr-num cr-muted", fmt(start) + "–" + fmt(end) + "s"));
    if (extra) head.appendChild(el("span", "cr-small cr-muted", extra));
    return head;
  }

  function snippetCard(sn, i) {
    var card = el("div", "cr-shot");
    card.id = "cr-snippet-" + i;
    card.appendChild(shotHead("snippet", "cr-kind--snippet",
      "snippets[" + i + "] " + (sn.snippetId || "?"), sn.startSec, sn.endSec,
      [sn.layer, sn.placement].filter(Boolean).join(" · ")));
    var text = snippetText(sn);
    if (text) {
      var t = el("div", "cr-shot-text", String(text));
      t.dir = "auto";
      card.appendChild(t);
    }
    var controls = el("div", "cr-shot-controls");
    var bd = backdropOf(sn);

    var toggleLabel = el("label", "cr-check");
    var toggle = el("input");
    toggle.type = "checkbox";
    toggle.checked = !!bd;
    toggle.disabled = locked();
    toggle.addEventListener("change", function () {
      if (toggle.checked)
        setBackdrop(sn, { color: "rgba(11,30,58,0.72)", paddingPx: 28, radiusPx: 18 });
      else setBackdrop(sn, null);
      S.planValidation = null;
      renderAll();
    });
    toggleLabel.appendChild(toggle);
    toggleLabel.appendChild(document.createTextNode("Backdrop panel"));
    controls.appendChild(toggleLabel);

    function bdField(label, value, step, apply) {
      var f = el("div", "cr-field" + (label === "Backdrop color" ? " cr-grow" : ""));
      f.appendChild(el("label", "", label));
      var input = el("input", "cr-input");
      if (step) { input.type = "number"; input.step = step; input.min = "0"; }
      input.value = value == null ? "" : value;
      input.disabled = locked() || !bd;
      input.dir = "ltr";
      input.addEventListener("input", function () {
        var cur = backdropOf(sn) || {};
        apply(cur, step ? num(input.value, 0) : input.value);
        setBackdrop(sn, cur);
        S.planValidation = null;
        softEdit();
      });
      f.appendChild(input);
      controls.appendChild(f);
    }
    bdField("Backdrop color", bd ? (bd.color || "") : "", null, function (cur, v) { cur.color = v; });
    bdField("Padding px", bd ? bd.paddingPx : "", "1", function (cur, v) { cur.paddingPx = v; });
    bdField("Radius px", bd ? bd.radiusPx : "", "1", function (cur, v) { cur.radiusPx = v; });

    if (String(sn.snippetId || "").indexOf("calligraphy") >= 0) {
      var f = el("div", "cr-field cr-grow");
      f.appendChild(el("label", "", "Calligraphy mode (props.mode)"));
      var select = el("select", "cr-select");
      CALLIGRAPHY_MODES.forEach(function (m) {
        var opt = el("option", "", m[1]);
        opt.value = m[0];
        select.appendChild(opt);
      });
      var current = (isObj(sn.props) && sn.props.mode) || "fill";
      if (!CALLIGRAPHY_MODES.some(function (m) { return m[0] === current; })) {
        var extra = el("option", "", current + " (current)");
        extra.value = current;
        select.appendChild(extra);
      }
      select.value = current;
      select.disabled = locked();
      select.addEventListener("change", function () {
        if (!isObj(sn.props)) sn.props = {};
        sn.props.mode = select.value;
        S.planValidation = null;
        renderAll();
      });
      f.appendChild(select);
      controls.appendChild(f);
    }
    card.appendChild(controls);
    return card;
  }

  function brollCard(br, i) {
    var isOverlay = String(br.mode || "fullscreen") === "overlay";
    var card = el("div", "cr-shot");
    card.id = "cr-broll-" + i;
    card.appendChild(shotHead(isOverlay ? "overlay" : "b-roll",
      isOverlay ? "cr-kind--overlay" : "cr-kind--broll",
      "brolls[" + i + "] " + (br.asset || "?"), br.startSec, br.endSec,
      [br.mode || "fullscreen", br.layer, br.blendMode].filter(Boolean).join(" · ")));
    if (!isOverlay) {
      card.appendChild(el("p", "cr-panel-sub", "Fullscreen/pip plate — no fade fields (fades apply to mode=\"overlay\" b-rolls)."));
      return card;
    }
    var dur = num(br.endSec) - num(br.startSec);
    var fadeIn = num(br.fadeInSec, 0), fadeOut = num(br.fadeOutSec, 0);
    var controls = el("div", "cr-shot-controls");
    [["fadeInSec", "Fade in s"], ["fadeOutSec", "Fade out s"]].forEach(function (f) {
      var wrap = el("div", "cr-field");
      wrap.appendChild(el("label", "", f[1] + " (" + f[0] + ")"));
      var input = numInput(br[f[0]] == null ? 0 : br[f[0]], "0.1", function (val) {
        br[f[0]] = val;
        S.planValidation = null;
        softEdit();
      });
      wrap.appendChild(input);
      controls.appendChild(wrap);
    });
    card.appendChild(controls);
    if (fadeIn + fadeOut > dur + 1e-6) {
      card.appendChild(issueList([{ tone: "error", code: "OVERLAY_FADE_EXCEEDS_DURATION",
        text: "brolls[" + i + "] overlay fadeInSec=" + fmt(fadeIn) + "s + fadeOutSec=" + fmt(fadeOut) +
          "s exceeds duration " + fmt(dur) + "s" }]));
    }
    return card;
  }

  function renderValidation(box, result) {
    if (!box || !result) return;
    box.replaceChildren();
    var items = [{
      tone: result.ok ? "ok" : "error",
      text: "Validation " + (result.ok ? "passed" : "blocking") + " · verdict " + (result.verdict || "?") +
        (result.score != null ? " · score " + result.score : "") +
        (result.next ? " · " + result.next : "")
    }];
    if (result.schema_precheck)
      items.push({ tone: "error", code: result.schema_precheck.code || "SCHEMA_PRECHECK",
        text: result.schema_precheck.detail || result.schema_precheck.error || JSON.stringify(result.schema_precheck),
        hint: result.schema_precheck.hint });
    (result.failures || []).forEach(function (f) {
      items.push({ tone: "error", code: f.code, text: f.detail, hint: f.hint });
    });
    (result.pending_assets || []).forEach(function (f) {
      items.push({ tone: "warn", code: f.code, text: "Pending asset: " + f.detail, hint: f.hint });
    });
    (result.warnings || []).forEach(function (f) {
      items.push({ tone: "warn", code: f.code, text: f.detail, hint: f.hint });
    });
    box.appendChild(issueList(items));
  }

  function runValidate(announce) {
    if (!S.plan) { toast("No edit plan loaded to validate.", "error"); return Promise.resolve(null); }
    setBusy("validate", true);
    var candidate = clone(S.plan);
    return api(apiId("/plan/validate"), { method: "POST", body: { plan: candidate } })
      .then(function (result) {
        S.planValidation = { hash: hashOf(candidate), result: result };
        if (announce)
          toast(result.ok ? "Plan validation passed." :
            "Plan validation blocking: " + ((result.reason_codes || []).join(", ") || "see Scenes tab"),
            result.ok ? "ok" : "error");
        return result;
      })
      .catch(function (err) {
        S.planValidation = null;
        toast(err.message, "error");
        var box = $("cr-plan-result");
        if (box) showError(box, err);
        return null;
      })
      .then(function (result) { setBusy("validate", false); renderAll(); return result; });
  }

  function renderPreviewFrames(box, data) {
    if (!box || !data) return;
    box.replaceChildren();
    var items = [];
    if (data.validation)
      items.push({ tone: data.validation.ok ? "ok" : "warn",
        text: "Candidate validation: " + (data.validation.ok ? "ok" : "blocking (" +
          ((data.validation.reason_codes || []).join(", ") || "?") + ")") +
          " · plan_source " + (data.plan_source || "?") + " · duration " + fmt(data.duration_sec) + "s" });
    if (items.length) box.appendChild(issueList(items));
    var stills = el("div", "cr-stills");
    (data.frames || []).forEach(function (f) {
      var fig = el("figure", "cr-still");
      if (f.data_uri) {
        var img = el("img");
        img.src = f.data_uri;
        img.alt = "Preview still at " + fmt(f.atSec) + "s";
        fig.appendChild(img);
      }
      fig.appendChild(el("figcaption", "", fmt(f.atSec) + "s" +
        (f.width ? " · " + f.width + "×" + f.height : "")));
      stills.appendChild(fig);
    });
    box.appendChild(stills);
  }

  function runPreview() {
    // Motion-only reels preview through the motion candidate instead.
    if (!S.plan && S.motion) { selectTab("motion", false); return runMotionPreview(); }
    if (!S.plan) { toast("No edit plan or motion plan to preview.", "error"); return Promise.resolve(null); }
    setBusy("preview", true);
    setStatus("Rendering preview stills from the " + (planDirty() ? "unsaved candidate" : "saved") + " plan…");
    var body = planDirty() ? { plan: clone(S.plan) } : {};
    return api(apiId("/preview"), { method: "POST", body: body })
      .then(function (data) {
        S.previewedThisSession = true;
        S._previewFrames = data;
        if (data.validation) S.planValidation = { hash: hashOf(S.plan), result: data.validation };
        toast("Preview stills ready (" + ((data.frames || []).length) + " frames).", "ok");
        selectTab("scenes", false);
        return data;
      })
      .catch(function (err) {
        toast(err.message, "error");
        var box = $("cr-preview-result");
        if (box) showError(box, err);
        return null;
      })
      .then(function (data) { setBusy("preview", false); setStatus(""); renderAll(); return data; });
  }

  function savePlan() {
    if (!S.plan || !planDirty()) return;
    if (!S.planValidation || S.planValidation.hash !== hashOf(S.plan) || !S.planValidation.result.ok) {
      toast("Validate the current candidate and clear blocking failures before saving.", "error");
      return;
    }
    var lines = diffLines(S.savedPlan, S.plan, "plan");
    confirmBox("Save candidate edit plan via POST /reels/api/" + reelId + "/edit-plan?\n\n" +
      lines.join("\n") +
      "\n\nThe previous saved plan is archived server-side (edit_plan.prev.json + version archive).",
      "Save plan").then(function (ok) {
      if (!ok) return;
      setBusy("savePlan", true);
      // Raw plan JSON body (the endpoint also accepts multipart; JSON is ours).
      var fetcher = (window.App && App.apiFetch)
        ? App.apiFetch(apiId("/edit-plan"), {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(S.plan)
          })
        : fetch(apiId("/edit-plan"), {
            method: "POST", credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(S.plan)
          });
      Promise.resolve(fetcher).then(function (res) {
        return res.text().then(function (text) {
          var data = null;
          try { data = text ? JSON.parse(text) : null; } catch (e) { data = null; }
          if (!res.ok) {
            var err = new Error(readableError(res.status, data, text));
            err.status = res.status; err.payload = data;
            if (res.status === 423) refreshMetaOnly();
            throw err;
          }
          return data;
        });
      }).then(function () {
        S.savedPlan = clone(S.plan);
        toast("Edit plan saved.", "ok");
      }).catch(function (err) {
        toast(err.message, "error");
        var box = $("cr-plan-result");
        if (box) showError(box, err);
      }).then(function () { setBusy("savePlan", false); renderAll(); });
    });
  }

  /* =========================================================== MOTION TAB */

  // Mirrors motion_lane_renderer.MOTION_STYLES templates/defaults; the server
  // re-validates style+template on preview/save and names allowed values.
  var MOTION_STYLES = {
    "evidence-board": { templates: ["polaroid", "report", "sticky", "map", "lineup", "wide"], def: "polaroid" },
    "glass-ui": { templates: ["hero", "app-card", "step-card", "compare", "cta"], def: "app-card" },
    "neon-glow": { templates: ["statement", "mannequin", "counter", "graph", "crowd", "break-card"], def: "statement" },
    "editorial-cutout": { templates: ["halftone-hook", "curve-band", "taped-cutout", "diagonal-frame", "pushpin-card"], def: "taped-cutout" }
  };

  function validateMotion(plan) {
    var errors = [];
    if (!plan) return errors;
    var beats = plan.beats || [];
    if (!beats.length) errors.push("motion_plan.beats must be a non-empty list of beat objects.");
    beats.forEach(function (b, i) {
      if (!String(b.text || "").trim()) errors.push("beats[" + i + "].text is required.");
      if (num(b.start_sec) < 0) errors.push("beats[" + i + "].start_sec must be >= 0 (got " + fmt(b.start_sec) + ").");
      if (!(num(b.end_sec) > num(b.start_sec)))
        errors.push("beats[" + i + "] must satisfy start_sec < end_sec (got " + fmt(b.start_sec) + ".." + fmt(b.end_sec) + ").");
      var spec = MOTION_STYLES[plan.style];
      if (spec && b.template && spec.templates.indexOf(b.template) < 0)
        errors.push("beats[" + i + "].template '" + b.template + "' not valid for style '" + plan.style +
          "'. Allowed: " + spec.templates.join(", "));
    });
    var ordered = beats.map(function (b, i) { return { b: b, i: i }; })
      .sort(function (a, b) { return num(a.b.start_sec) - num(b.b.start_sec) || num(a.b.end_sec) - num(b.b.end_sec); });
    for (var j = 1; j < ordered.length; j++) {
      var prev = ordered[j - 1], cur = ordered[j];
      if (num(prev.b.end_sec) > num(cur.b.start_sec) + 1e-6)
        errors.push("Overlapping motion beats: '" + (prev.b.id || "beats[" + prev.i + "]") + "' (" +
          fmt(prev.b.start_sec) + ".." + fmt(prev.b.end_sec) + "s) overlaps '" +
          (cur.b.id || "beats[" + cur.i + "]") + "' (" + fmt(cur.b.start_sec) + ".." + fmt(cur.b.end_sec) + "s).");
    }
    return errors;
  }

  function renderMotion() {
    var panel = tabPanels.motion;
    panel.replaceChildren();
    var head = el("div", "cr-panel-head");
    var titleWrap = el("div");
    titleWrap.appendChild(el("div", "cr-panel-title", "Motion beats — motion_lane candidate"));
    titleWrap.appendChild(el("p", "cr-panel-sub",
      "Beat edits stay candidate until explicit save (POST motion-plan). Preview posts the unsaved candidate " +
      "to motion-preview {plan} — stills are written to motion_preview/ but the plan is not saved. " +
      "auto_sfx defaults off (silent cuts)."));
    head.appendChild(titleWrap);
    panel.appendChild(head);
    panel.appendChild(candidateBanner("motion", motionDirty(),
      S.motion ? diffLines(S.savedMotion, S.motion, "motion").length : null,
      function () { S.motion = clone(S.savedMotion); renderAll(); }));

    if (!S.motion) {
      panel.appendChild(issueList([{ tone: "warn",
        text: "No motion_plan.json for this reel. Starting a candidate does not save anything; " +
          "the reel switches to the motion render lane only when you explicitly save." }]));
      var start = barButton("Start motion candidate", "cr-btn--teal", function () {
        var long = S.meta && S.meta.format === "long";
        S.motion = {
          style: "evidence-board", lang: "ar", dir: "rtl",
          width: long ? 1920 : 1080, height: long ? 1080 : 1920, fps: 30,
          auto_sfx: false,
          beats: [{ id: "b1", start_sec: 0, end_sec: 4, template: "polaroid", text: "", accent_word: "", subtitle: "", tone: "" }]
        };
        renderAll();
      });
      start.disabled = locked();
      start.title = locked() ? lockReason() : "";
      panel.appendChild(start);
      panel.appendChild(resultBox("cr-motion-result"));
      return;
    }

    var plan = S.motion;
    var errors = validateMotion(plan);

    /* style + auto_sfx + align */
    var topRow = el("div", "cr-form-row");
    var styleField = el("div", "cr-field");
    styleField.appendChild(el("label", "", "Style"));
    var styleSelect = el("select", "cr-select");
    Object.keys(MOTION_STYLES).concat(plan.style === "custom" ? ["custom"] : []).forEach(function (s) {
      var opt = el("option", "", s);
      opt.value = s;
      styleSelect.appendChild(opt);
    });
    styleSelect.value = plan.style || "evidence-board";
    styleSelect.disabled = locked();
    styleSelect.addEventListener("change", function () {
      plan.style = styleSelect.value;
      var spec = MOTION_STYLES[plan.style];
      if (spec) (plan.beats || []).forEach(function (b) {
        if (spec.templates.indexOf(b.template) < 0) b.template = spec.def;
      });
      renderAll();
    });
    styleField.appendChild(styleSelect);
    topRow.appendChild(styleField);

    var sfxLabel = el("label", "cr-check");
    var sfxBox = el("input");
    sfxBox.type = "checkbox";
    sfxBox.checked = plan.auto_sfx === true; // default off
    sfxBox.disabled = locked();
    sfxBox.addEventListener("change", function () { plan.auto_sfx = sfxBox.checked; renderAll(); });
    sfxLabel.appendChild(sfxBox);
    sfxLabel.appendChild(document.createTextNode("auto_sfx (auto SFX per beat)"));
    topRow.appendChild(sfxLabel);

    var alignLabel = el("label", "cr-check");
    var alignBox = el("input");
    alignBox.type = "checkbox";
    alignBox.id = "cr-motion-align";
    alignBox.checked = !!S._motionAlign;
    alignBox.disabled = locked();
    alignLabel.appendChild(alignBox);
    alignLabel.appendChild(document.createTextNode("ASR auto-align beat starts on save"));
    topRow.appendChild(alignLabel);
    panel.appendChild(topRow);

    /* beats table */
    var wrap = el("div", "cr-table-wrap");
    wrap.style.marginTop = "12px";
    var table = el("table", "cr-table");
    var hr = el("tr");
    ["#", "Start s", "End s", "Template", "Text", "Accent word", "Subtitle", "Tone", ""]
      .forEach(function (h) { hr.appendChild(el("th", "", h)); });
    var thead = el("thead"); thead.appendChild(hr); table.appendChild(thead);
    var tbody = el("tbody");
    (plan.beats || []).forEach(function (beat, i) {
      var row = el("tr");
      row.id = "cr-beat-row-" + i;
      row.appendChild(el("td", "cr-num", String(beat.id || i + 1)));
      [["start_sec"], ["end_sec"]].forEach(function (f) {
        var td = el("td", "cr-w-num");
        td.appendChild(numInput(beat[f[0]], "0.1", function (val) { beat[f[0]] = val; softEdit(); }));
        row.appendChild(td);
      });
      var tplTd = el("td");
      var spec = MOTION_STYLES[plan.style];
      if (spec) {
        var tplSelect = el("select", "cr-select");
        spec.templates.forEach(function (t) {
          var opt = el("option", "", t);
          opt.value = t;
          tplSelect.appendChild(opt);
        });
        tplSelect.value = beat.template || spec.def;
        tplSelect.disabled = locked();
        tplSelect.addEventListener("change", function () { beat.template = tplSelect.value; renderAll(); });
        tplTd.appendChild(tplSelect);
      } else {
        tplTd.appendChild(el("span", "cr-num", beat.template || "—"));
      }
      row.appendChild(tplTd);
      [["text", true], ["accent_word", true], ["subtitle", true], ["tone", false]].forEach(function (f) {
        var td = el("td");
        var input = el("input", "cr-input");
        input.value = beat[f[0]] || "";
        input.dir = f[1] ? "auto" : "ltr";
        input.disabled = locked();
        input.setAttribute("aria-label", "Beat " + (i + 1) + " " + f[0]);
        input.addEventListener("input", function () { beat[f[0]] = input.value; softEdit(); });
        td.appendChild(input);
        row.appendChild(td);
      });
      var rmTd = el("td");
      var rm = barButton("Remove", "cr-btn--danger cr-btn--sm", function () {
        plan.beats.splice(i, 1);
        renderAll();
      });
      rm.disabled = locked();
      rm.title = locked() ? lockReason() : "Remove this candidate beat";
      rmTd.appendChild(rm);
      row.appendChild(rmTd);
      tbody.appendChild(row);
    });
    table.appendChild(tbody);
    wrap.appendChild(table);
    panel.appendChild(wrap);

    var actions = el("div", "cr-actions");
    actions.style.marginTop = "12px";
    var addBeat = barButton("+ Add beat", "cr-btn--sm", function () {
      var beats = plan.beats || (plan.beats = []);
      var lastEnd = beats.reduce(function (m, b) { return Math.max(m, num(b.end_sec, 0)); }, 0);
      var spec = MOTION_STYLES[plan.style];
      beats.push({
        id: "b" + (beats.length + 1), start_sec: lastEnd, end_sec: lastEnd + 4,
        template: spec ? spec.def : "", text: "", accent_word: "", subtitle: "", tone: ""
      });
      renderAll();
    });
    addBeat.disabled = locked();
    addBeat.title = locked() ? lockReason() : "";
    actions.appendChild(addBeat);

    var previewBtn = barButton(isBusy("motionPreview") ? "Previewing…" : "Preview unsaved candidate", "", function () {
      runMotionPreview();
    });
    var reasons = [];
    actions.appendChild(gate(previewBtn,
      isBusy("motionPreview") ? "A motion preview is already running."
      : errors.length ? errors.length + " beat validation error(s) below must be fixed first." : "",
      reasons, "Motion preview"));

    var saveBtn = barButton(isBusy("saveMotion") ? "Saving…" : "Save motion plan", "cr-btn--teal", function () {
      saveMotion(alignBox.checked);
    });
    actions.appendChild(gate(saveBtn,
      locked() ? lockReason()
      : isBusy("saveMotion") ? "A save is already running."
      : !motionDirty() ? "Candidate matches the saved motion plan — nothing to save."
      : errors.length ? errors.length + " beat validation error(s) below must be fixed first." : "",
      reasons, "Save motion plan"));
    panel.appendChild(actions);
    if (reasons.length) {
      var r = el("div", "cr-reasons");
      renderReasons(r, reasons);
      panel.appendChild(r);
    }
    if (errors.length)
      panel.appendChild(issueList(errors.map(function (t) { return { tone: "error", text: t }; })));
    if (motionDirty() && S.motionPreviewHash !== hashOf(plan))
      panel.appendChild(issueList([{ tone: "warn",
        text: "This candidate has not been previewed yet — Preview unsaved candidate renders stills without saving." }]));
    panel.appendChild(resultBox("cr-motion-result"));
    if (S._motionPreview) renderMotionPreview($("cr-motion-result"), S._motionPreview);
  }

  function renderMotionPreview(box, data) {
    if (!box || !data) return;
    box.replaceChildren();
    box.appendChild(issueList([{ tone: "ok",
      text: "Unsaved candidate preview · style " + (data.style || "?") + " · " +
        ((data.stills || []).length) + " stills. The motion plan was not saved." }]));
    var stills = el("div", "cr-stills");
    if (data.contact_sheet_url) {
      var sheet = el("figure", "cr-still cr-still--sheet");
      var img = el("img");
      img.src = escUrl(data.contact_sheet_url) + "?t=" + Date.now();
      img.alt = "Motion candidate contact sheet";
      sheet.appendChild(img);
      sheet.appendChild(el("figcaption", "", "contact sheet"));
      stills.appendChild(sheet);
    }
    (data.stills || []).forEach(function (s) {
      var fig = el("figure", "cr-still");
      var im = el("img");
      im.src = escUrl(s.url) + "?t=" + Date.now();
      im.alt = "Motion still at " + fmt(s.time_sec) + "s";
      fig.appendChild(im);
      fig.appendChild(el("figcaption", "", fmt(s.time_sec) + "s"));
      stills.appendChild(fig);
    });
    box.appendChild(stills);
  }

  function runMotionPreview() {
    if (!S.motion) { toast("No motion candidate to preview.", "error"); return Promise.resolve(null); }
    var errors = validateMotion(S.motion);
    if (errors.length) { toast("Fix beat validation errors first: " + errors[0], "error"); return Promise.resolve(null); }
    setBusy("motionPreview", true);
    setStatus("Rendering motion candidate stills (unsaved)…");
    var candidate = clone(S.motion);
    return api(apiId("/motion-preview"), { method: "POST", body: { plan: candidate, scale: 0.45 } })
      .then(function (data) {
        S.previewedThisSession = true;
        S.motionPreviewHash = hashOf(candidate);
        S._motionPreview = data;
        toast("Motion candidate stills ready — plan not saved.", "ok");
        return data;
      })
      .catch(function (err) {
        toast(err.message, "error");
        var box = $("cr-motion-result");
        if (box) showError(box, err);
        return null;
      })
      .then(function (data) { setBusy("motionPreview", false); setStatus(""); renderAll(); return data; });
  }

  function saveMotion(autoAlign) {
    var lines = diffLines(S.savedMotion, S.motion, "motion");
    confirmBox("Save motion plan via POST /reels/api/" + reelId + "/motion-plan?\n\n" +
      (lines.length ? lines.join("\n") : "(no diff)") +
      "\n\nauto_align=" + !!autoAlign + (autoAlign
        ? " — beat starts may shift to ASR word onsets on save."
        : " — beat timings are saved exactly as edited.") +
      "\nSaving switches this reel to the motion render lane.",
      "Save motion plan").then(function (ok) {
      if (!ok) return;
      setBusy("saveMotion", true);
      api(apiId("/motion-plan"), { method: "POST", body: { plan: clone(S.motion), auto_align: !!autoAlign } })
        .then(function (data) {
          S.savedMotion = clone((data && data.plan) || S.motion);
          S.motion = clone(S.savedMotion);
          toast("Motion plan saved (" + ((data && data.motion_style) || "") + ").", "ok");
          renderAll();
          var box = $("cr-motion-result");
          if (box && data && data.qa)
            box.replaceChildren(issueList([{ tone: "ok", text: "qa: " + JSON.stringify(data.qa) }]));
        })
        .catch(function (err) {
          renderAll();
          var box = $("cr-motion-result");
          if (box) showError(box, err);
          toast(err.message, "error");
        })
        .then(function () { setBusy("saveMotion", false); renderAll(); });
    });
  }

  /* ========================================================= ARTCRAFT TAB */

  var ARTCRAFT_FORMATS = ["prores", "webm", "lottie", "webp", "apng", "svg", "png", "sprite-sheet"];
  var ARTCRAFT_SPEC_KEYS = ["vectorcraft_steps", "parts", "vector_assets", "anicraft_steps",
    "effectcraft_steps", "jsx", "comp", "width", "height", "fps", "auto_import_svg"];

  function renderArtcraft() {
    var panel = tabPanels.artcraft;
    panel.replaceChildren();
    var head = el("div", "cr-panel-head");
    var titleWrap = el("div");
    titleWrap.appendChild(el("div", "cr-panel-title", "ArtCraft — animated elements, overlays, GPU preprocess"));
    titleWrap.appendChild(el("p", "cr-panel-sub",
      "Renders queue a job and write an asset for this reel (video formats land in overlays/, stills in assets/). " +
      "Nothing here edits the plan — reference the resulting asset in brolls[] with mode=\"overlay\" via the plan. " +
      "The spec is JSON merged into the request body; allowed keys: " + ARTCRAFT_SPEC_KEYS.join(", ") + ". " +
      "Step schema: GET /reels/api/artcraft/guide (command/params; shape.rectangle, not shape.rect)."));
    head.appendChild(titleWrap);
    panel.appendChild(head);
    if (locked()) panel.appendChild(candidateBanner("artcraft", false, null, null));

    var section = el("div", "cr-section");
    section.appendChild(el("div", "cr-section-title", "ArtCraft render (POST /reels/api/artcraft/render)"));
    var row = el("div", "cr-form-row");
    function field(label, control) {
      var f = el("div", "cr-field");
      f.appendChild(el("label", "", label));
      f.appendChild(control);
      row.appendChild(f);
      return control;
    }
    var format = el("select", "cr-select");
    format.id = "cr-ac-format";
    ARTCRAFT_FORMATS.forEach(function (f) {
      var opt = el("option", "", f + (f === "webm" ? " (VP9 alpha)" : f === "prores" ? " (.mov alpha)" : ""));
      opt.value = f;
      format.appendChild(opt);
    });
    format.value = (S._ac && S._ac.format) || "webm";
    field("Output format", format);
    var scene = el("input", "cr-input");
    scene.id = "cr-ac-scene";
    scene.placeholder = "e.g. sun-seal";
    scene.value = (S._ac && S._ac.scene) || "";
    field("Scene id (asset name)", scene);
    var duration = el("input", "cr-input");
    duration.type = "number"; duration.step = "0.1"; duration.min = "0.1";
    duration.id = "cr-ac-duration";
    duration.value = (S._ac && S._ac.duration) || 3;
    field("Duration s", duration);
    var qaLabel = el("label", "cr-check");
    var qa = el("input");
    qa.type = "checkbox";
    qa.id = "cr-ac-qa";
    qa.checked = !S._ac || S._ac.qa !== false;
    qaLabel.appendChild(qa);
    qaLabel.appendChild(document.createTextNode("qa_sheet"));
    row.appendChild(qaLabel);
    section.appendChild(row);

    var specField = el("div", "cr-field");
    specField.style.marginTop = "12px";
    specField.appendChild(el("label", "", "Prompt / spec JSON (merged into request body)"));
    var spec = el("textarea", "cr-textarea");
    spec.id = "cr-ac-spec";
    spec.dir = "ltr";
    spec.spellcheck = false;
    spec.value = (S._ac && S._ac.spec) || JSON.stringify({
      vectorcraft_steps: [
        { command: "shape.rectangle", params: { x: 390, y: 810, width: 300, height: 300, radius: 24 } },
        { command: "paint.setFill", params: { color: "#f5b301", opacity: 90 } }
      ]
    }, null, 2);
    specField.appendChild(spec);
    section.appendChild(specField);

    var actions = el("div", "cr-actions");
    actions.style.marginTop = "12px";
    var renderBtn = barButton(isBusy("artcraft") ? "Rendering…" : "Render ArtCraft element", "cr-btn--gold", function () {
      runArtcraft(format.value, scene.value.trim(), num(duration.value, 3), qa.checked, spec.value);
    });
    var reasons = [];
    actions.appendChild(gate(renderBtn,
      locked() ? lockReason() : isBusy("artcraft") ? "An ArtCraft job is already running." : "",
      reasons, "ArtCraft render"));
    var overlayBtn = barButton(isBusy("overlay") ? "Queueing…" : "Render as reel overlay (overlays/render)", "", function () {
      runOverlayRender(scene.value.trim(), num(duration.value, 3), spec.value);
    });
    actions.appendChild(gate(overlayBtn,
      locked() ? lockReason() : isBusy("overlay") ? "An overlay job is already running." : "",
      reasons, "Overlay render"));
    section.appendChild(actions);
    if (reasons.length) {
      var r = el("div", "cr-reasons");
      renderReasons(r, reasons);
      section.appendChild(r);
    }
    section.appendChild(resultBox("cr-ac-result"));
    panel.appendChild(section);

    /* GPU preprocess */
    var gpu = el("div", "cr-section");
    gpu.appendChild(el("div", "cr-section-title", "GPU preprocess (parallax · cutout · interpolate)"));
    gpu.appendChild(el("p", "cr-panel-sub",
      "Queues a GPU-lane job for one scene asset. Asset is a reel-relative path (e.g. scenes/scene_01.jpg); " +
      "defaults mirror the server (parallax 4s/30fps dolly-pan, cutout inpaint on, interpolate to 60fps)."));
    var grow = el("div", "cr-form-row");
    grow.style.marginTop = "10px";
    function gfield(label, control) {
      var f = el("div", "cr-field");
      f.appendChild(el("label", "", label));
      f.appendChild(control);
      grow.appendChild(f);
      return control;
    }
    var gScene = el("input", "cr-input");
    gScene.id = "cr-gpu-scene";
    gScene.value = (S._gpu && S._gpu.scene) || "scene_01";
    gfield("Scene id", gScene);
    var gAsset = el("input", "cr-input");
    gAsset.id = "cr-gpu-asset";
    gAsset.placeholder = "scenes/scene_01.jpg";
    gAsset.value = (S._gpu && S._gpu.asset) || "";
    gfield("Asset path", gAsset);
    gpu.appendChild(grow);
    var gActions = el("div", "cr-actions");
    gActions.style.marginTop = "12px";
    ["parallax", "cutout", "interpolate"].forEach(function (kind) {
      var b = barButton(isBusy("gpu-" + kind) ? "Queueing…" : kind, "", function () {
        runPreprocess(kind, gScene.value.trim() || "scene_01", gAsset.value.trim());
      });
      var gr = [];
      gActions.appendChild(gate(b,
        locked() ? lockReason() : isBusy("gpu-" + kind) ? "This preprocess job is already queueing." : "",
        gr, kind));
    });
    gpu.appendChild(gActions);
    gpu.appendChild(resultBox("cr-gpu-result"));
    panel.appendChild(gpu);
    if (S._acResult) renderJobResult($("cr-ac-result"), S._acResult);
  }

  function parseSpec(text, allowedKeys) {
    var trimmed = String(text || "").trim();
    if (!trimmed) return {};
    var parsed;
    try { parsed = JSON.parse(trimmed); }
    catch (e) { throw new Error("Spec is not valid JSON: " + e.message); }
    if (!isObj(parsed)) throw new Error("Spec must be a JSON object of request fields.");
    var unknown = Object.keys(parsed).filter(function (k) { return allowedKeys.indexOf(k) < 0; });
    if (unknown.length)
      throw new Error("Unknown spec key(s): " + unknown.join(", ") + ". Allowed: " + allowedKeys.join(", ") + ".");
    return parsed;
  }
  function hasStage(spec) {
    return ["vectorcraft_steps", "parts", "vector_assets", "anicraft_steps", "effectcraft_steps", "jsx"]
      .some(function (k) { return spec[k] && (!Array.isArray(spec[k]) || spec[k].length); });
  }

  function renderJobResult(box, data) {
    if (!box || !data) return;
    box.replaceChildren();
    var extra = (data.job && data.job.extra) || {};
    var url = data.url || extra.url;
    var qaUrl = data.qa_sheet_url || extra.qa_sheet_url;
    var lines = [{
      tone: data.status === "error" ? "error" : "ok",
      text: "status " + (data.status || "?") +
        (data.job_id ? " · job " + data.job_id : "") +
        (data.output_format || extra.output_format ? " · format " + (data.output_format || extra.output_format) : "") +
        (data.asset || extra.asset ? " · asset " + (data.asset || extra.asset) : "") +
        ((data.alpha_verified != null ? data.alpha_verified : extra.alpha_verified) != null
          ? " · alpha_verified " + (data.alpha_verified != null ? data.alpha_verified : extra.alpha_verified) : "") +
        (data.poll ? " · " + data.poll : "")
    }];
    box.appendChild(issueList(lines));
    if (url) {
      var p = el("p", "cr-small");
      p.style.marginTop = "8px";
      p.appendChild(document.createTextNode("Asset: "));
      var a = el("a", "cr-link cr-num", url);
      a.href = escUrl(url);
      a.target = "_blank";
      a.rel = "noopener";
      p.appendChild(a);
      box.appendChild(p);
    }
    if (qaUrl) {
      var qp = el("p", "cr-small");
      qp.style.marginTop = "6px";
      qp.appendChild(document.createTextNode("QA sheet: "));
      var qa = el("a", "cr-link cr-num", qaUrl);
      qa.href = escUrl(qaUrl);
      qa.target = "_blank";
      qa.rel = "noopener";
      qp.appendChild(qa);
      box.appendChild(qp);
      var img = el("img", "cr-qa-img");
      img.src = escUrl(qaUrl) + "?t=" + Date.now();
      img.alt = "ArtCraft QA sheet";
      img.loading = "lazy";
      box.appendChild(img);
    }
    var pre = el("pre", "cr-pre", JSON.stringify(data, null, 2));
    box.appendChild(pre);
  }

  function pollJob(jobId, boxId, tries) {
    if (!jobId || tries <= 0) return;
    setTimeout(function () {
      api("/reels/api/queue").then(function (q) {
        var all = [].concat(q.running || [], q.queued || [], q.recent || []);
        var job = all.filter(function (j) { return j.id === jobId; })[0];
        if (!job) { pollJob(jobId, boxId, tries - 1); return; }
        if (job.status === "done" || job.status === "error" || job.status === "cancelled") {
          var merged = Object.assign({}, S._acResult || {}, {
            status: job.status, job_id: jobId, job: job,
            url: (job.extra && job.extra.url) || (S._acResult && S._acResult.url),
            qa_sheet_url: (job.extra && job.extra.qa_sheet_url) || (S._acResult && S._acResult.qa_sheet_url)
          });
          S._acResult = merged;
          renderJobResult($(boxId), merged);
          toast("Job " + jobId + " " + job.status + ".", job.status === "done" ? "ok" : "error");
        } else {
          setStatus("Job " + jobId + " " + job.status +
            (typeof job.progress === "number" ? " · " + job.progress + "%" : "") + "…");
          pollJob(jobId, boxId, tries - 1);
        }
      }).catch(function () { pollJob(jobId, boxId, tries - 1); });
    }, 3000);
  }

  function runArtcraft(format, sceneId, durationSec, qaSheet, specText) {
    var spec;
    try { spec = parseSpec(specText, ARTCRAFT_SPEC_KEYS); }
    catch (e) { toast(e.message, "error"); showError($("cr-ac-result"), e); return; }
    if (!hasStage(spec)) {
      var err = new Error("Spec needs at least one stage: vectorcraft_steps, parts, anicraft_steps, effectcraft_steps or jsx.");
      toast(err.message, "error"); showError($("cr-ac-result"), err); return;
    }
    S._ac = { format: format, scene: sceneId, duration: durationSec, qa: qaSheet, spec: specText };
    confirmBox("Render ArtCraft element for this reel?\n\nformat=" + format +
      " · duration=" + durationSec + "s · qa_sheet=" + qaSheet +
      (sceneId ? " · scene_id=" + sceneId : "") +
      "\nThis queues a render job and writes the asset; it does not edit the plan.",
      "Render").then(function (ok) {
      if (!ok) return;
      setBusy("artcraft", true);
      var body = Object.assign({}, spec, {
        output_format: format, duration_sec: durationSec,
        reel_id: reelId, qa_sheet: !!qaSheet
      });
      if (sceneId) body.scene_id = sceneId;
      api("/reels/api/artcraft/render", { method: "POST", body: body })
        .then(function (data) {
          S._acResult = data;
          renderAll();
          if (data.job_id && data.status === "queued") pollJob(data.job_id, "cr-ac-result", 40);
          toast("ArtCraft " + (data.status || "done") + ".", "ok");
        })
        .catch(function (err) {
          renderAll();
          var box = $("cr-ac-result");
          if (box) showError(box, err);
          toast(err.message, "error");
        })
        .then(function () { setBusy("artcraft", false); renderAll(); });
    });
  }

  function runOverlayRender(sceneId, durationSec, specText) {
    var allowed = ARTCRAFT_SPEC_KEYS.concat(["template", "values", "commands", "engine"]);
    var spec;
    try { spec = parseSpec(specText, allowed); }
    catch (e) { toast(e.message, "error"); showError($("cr-ac-result"), e); return; }
    if (!hasStage(spec) && !spec.template && !spec.commands) {
      var err = new Error("Overlay spec needs a stage (vectorcraft_steps/parts/anicraft_steps/jsx), a template, or commands.");
      toast(err.message, "error"); showError($("cr-ac-result"), err); return;
    }
    confirmBox("Render a transparent overlay for this reel via POST /reels/api/" + reelId + "/overlays/render?\n\n" +
      "duration=" + durationSec + "s" + (sceneId ? " · scene_id=" + sceneId : "") +
      "\nThis queues a job and writes the overlay asset; it does not edit the plan.",
      "Render overlay").then(function (ok) {
      if (!ok) return;
      setBusy("overlay", true);
      var body = Object.assign({}, spec, { duration_sec: durationSec, engine: spec.engine || "artcraft" });
      if (sceneId) body.scene_id = sceneId;
      api(apiId("/overlays/render"), { method: "POST", body: body })
        .then(function (data) {
          S._acResult = data;
          renderAll();
          if (data.job_id) pollJob(data.job_id, "cr-ac-result", 40);
          toast("Overlay render " + (data.status || "queued") + ".", "ok");
        })
        .catch(function (err) {
          renderAll();
          var box = $("cr-ac-result");
          if (box) showError(box, err);
          toast(err.message, "error");
        })
        .then(function () { setBusy("overlay", false); renderAll(); });
    });
  }

  function runPreprocess(kind, sceneId, asset) {
    S._gpu = { scene: sceneId, asset: asset };
    confirmBox("Queue GPU " + kind + " preprocess for scene '" + sceneId + "'" +
      (asset ? " (asset " + asset + ")" : " (server default asset)") + "?\n\n" +
      "POST /reels/api/" + reelId + "/preprocess/" + kind + " — writes a processed clip; does not edit the plan.",
      "Queue " + kind).then(function (ok) {
      if (!ok) return;
      setBusy("gpu-" + kind, true);
      var body = { scene_id: sceneId, wait: false };
      if (asset) body.asset = asset;
      api(apiId("/preprocess/" + kind), { method: "POST", body: body })
        .then(function (data) {
          renderAll();
          var box = $("cr-gpu-result");
          if (box) renderJobResult(box, data);
          var jobId = data.job_id || (data.job && data.job.id);
          if (jobId) pollJob(jobId, "cr-gpu-result", 60);
          toast(kind + " preprocess queued.", "ok");
        })
        .catch(function (err) {
          renderAll();
          var box = $("cr-gpu-result");
          if (box) showError(box, err);
          toast(err.message, "error");
        })
        .then(function () { setBusy("gpu-" + kind, false); renderAll(); });
    });
  }

  /* =========================================================== REVIEW TAB */

  // Reason-code prefix -> where the fix lives. Tab targets switch + flash the
  // panel; existing-page targets flash the original panel in place.
  function reviewTarget(code) {
    code = String(code || "").toUpperCase();
    if (/^(ASR_|CAPTION_|AUDIO_|BGM_|VO_|MISSING_VO|PLAN_SHORTER_THAN_VO|PLAN_LONGER_THAN_VO|FINAL_SHORTER_THAN_VO|FINAL_LONGER_THAN_VO|NO_AUDIO_STREAM)/.test(code))
      return { tab: "audio", label: "Audio tab" };
    if (/^MOTION/.test(code)) return { tab: "motion", label: "Motion tab" };
    if (/^(TEXT_|SNIPPET|OVERLAY|BROLL|VISUAL|STILL_|PLATE_|WIDE_SNIPPET|VERTICAL_SNIPPET|UNUSED_SCENE|EMPTY_EDIT_PLAN|MISSING_EDIT_PLAN|EDIT_PLAN|INVALID_MOTION_OVERLAY|TITLE_|CARD_|ASPECT)/.test(code))
      return { tab: "scenes", label: "Scenes & Assets tab" };
    if (/^(COVER|MISSING_COVER)/.test(code)) return { tab: "scenes", nodeId: "assetsPanel", label: "Assets panel" };
    if (/^(METADATA|MISSING_METADATA|SCRIPT|EMPTY_SCRIPT)/.test(code))
      return { tab: "overview", nodeId: "reelForm", label: "Overview / Identity" };
    if (/^(FINAL_VIDEO|MISSING_FINAL_VIDEO|NO_FINAL_VIDEO|EMPTY_RENDERED|NEAR_EMPTY|VIDEO_|BAD_VIDEO|NO_AUDIO)/.test(code))
      return { tab: "overview", nodeId: "previewPanel", label: "Preview panel" };
    if (/^PUBLISH/.test(code)) return { tab: "publish", nodeId: "publishPanel", label: "Publish tab" };
    return { tab: "review", label: "Review tab" };
  }
  function goToReviewTarget(code) {
    var target = reviewTarget(code);
    if (target.tab) {
      selectTab(target.tab, false);
      var focusNode = (target.nodeId && $(target.nodeId)) || tabPanels[target.tab];
      flash(focusNode);
      if (target.tab === "audio" && /^(ASR_|CAPTION_)/.test(String(code || "")))
        setTimeout(function () { flash($("cr-captions")); }, 350);
    } else {
      selectTab("review", false);
      flash(tabPanels.review);
    }
  }

  function renderReview() {
    var panel = tabPanels.review;
    panel.replaceChildren();
    var head = el("div", "cr-panel-head");
    var titleWrap = el("div");
    titleWrap.appendChild(el("div", "cr-panel-title", "Review — checks with deep-links"));
    titleWrap.appendChild(el("p", "cr-panel-sub",
      "Measured detail and evidence are shown verbatim from the server. Clicking a check jumps to the " +
      "panel where it is fixed (TEXT_CONTRAST_LOW → Scenes, ASR_*/CAPTION_* → Audio, …). " +
      "Fetching is read-only; Run review persists a fresh review.json."));
    head.appendChild(titleWrap);
    var actions = el("div", "cr-actions");
    var fetchBtn = barButton(isBusy("reviewFetch") ? "Fetching…" : "Fetch latest", "cr-btn--sm", function () {
      setBusy("reviewFetch", true);
      api(apiId("/review")).then(function (data) {
        S.review = data; S.reviewLoaded = true;
        toast("Latest review loaded.", "ok");
      }).catch(function (err) {
        if (err.status === 404) { S.review = null; S.reviewLoaded = true; toast("No review on record yet.", "info"); }
        else toast(err.message, "error");
      }).then(function () { setBusy("reviewFetch", false); renderAll(); });
    });
    fetchBtn.disabled = isBusy("reviewFetch");
    actions.appendChild(fetchBtn);
    var runBtn = barButton(isBusy("reviewRun") ? "Running…" : "Run review", "cr-btn--teal cr-btn--sm", function () {
      confirmBox("Run the deterministic review now? It persists review.json for this reel.", "Run review")
        .then(function (ok) {
          if (!ok) return;
          setBusy("reviewRun", true);
          api(apiId("/review"), { method: "POST", body: {} }).then(function (data) {
            S.review = data; S.reviewLoaded = true;
            toast("Review " + (data.verdict || "done") +
              (data.score != null ? " · score " + data.score : "") + ".",
              data.verdict === "ok" ? "ok" : "error");
          }).catch(function (err) { toast(err.message, "error"); })
            .then(function () { setBusy("reviewRun", false); renderAll(); });
        });
    });
    var reasons = [];
    actions.appendChild(gate(runBtn,
      locked() ? lockReason() + " Fetch latest still works."
      : isBusy("reviewRun") ? "A review is already running." : "",
      reasons, "Run review"));
    head.appendChild(actions);
    panel.appendChild(head);
    if (reasons.length) {
      var r = el("div", "cr-reasons");
      renderReasons(r, reasons);
      panel.appendChild(r);
    }

    var review = S.review;
    if (!review) {
      panel.appendChild(issueList([{ tone: "warn",
        text: S.reviewLoaded ? "No review on record yet — Run review, or render (review runs automatically)."
          : "Review has not loaded yet." }]));
      return;
    }
    var summary = el("div", "cr-banner " + (review.verdict === "ok" ? "cr-banner--saved" : "cr-banner--error"));
    var sText = el("span", "",
      "Verdict " + (review.verdict || "?") +
      (review.score != null ? " · score " + review.score + "/100" : "") +
      (review.summary ? " · " + review.summary : "") +
      (review.generated_at ? " · " + review.generated_at : "") +
      (review.review_version != null ? " · review v" + review.review_version : ""));
    sText.dir = "auto";
    summary.appendChild(sText);
    panel.appendChild(summary);

    var checks = review.checks || [];
    [["fail", "Failures"], ["warn", "Warnings"], ["pass", "Passed"]].forEach(function (group) {
      var rows = checks.filter(function (c) { return c.status === group[0]; });
      if (!rows.length) return;
      var g = el("div", "cr-review-group");
      g.appendChild(el("div", "cr-section-title", group[1] + " (" + rows.length + ")"));
      rows.forEach(function (c) {
        var code = c.reason_code || String(c.id || "").toUpperCase();
        var target = reviewTarget(code);
        var row = el("button", "cr-check-row");
        row.type = "button";
        row.title = "Go to " + target.label;
        row.appendChild(el("span", "cr-status cr-status--" + c.status, String(c.status || "").toUpperCase()));
        var detail = el("span", "cr-check-detail");
        detail.appendChild(el("code", "cr-code", code));
        detail.appendChild(document.createTextNode(" — "));
        var dText = el("span", "", c.detail || c.id || "");
        dText.dir = "auto";
        detail.appendChild(dText);
        if (c.evidence && Object.keys(c.evidence).length)
          detail.appendChild(el("span", "cr-check-evidence", JSON.stringify(c.evidence)));
        row.appendChild(detail);
        row.appendChild(el("span", "cr-check-target", "→ " + target.label));
        row.addEventListener("click", function () { goToReviewTarget(code); });
        g.appendChild(row);
      });
      panel.appendChild(g);
    });
    if (!checks.length)
      panel.appendChild(issueList([{ tone: "warn", text: "Review payload carried no checks[] — summary above is all the server returned." }]));
  }

  /* --------------------------------------------------------------- render */

  function renderAll() {
    if (!root) return;
    captureTransient();
    renderGates();
    renderBar();
    renderAudio();
    renderScenes();
    renderMotion();
    renderArtcraft();
    renderReview();
    selectTab(activeTab, false);
  }

  /* ----------------------------------------------------------------- load */

  function refreshMetaOnly() {
    return api(apiId("")).then(function (meta) {
      S.meta = meta;
      if (!segmentsDirty()) {
        S.savedSegments = clone(meta.bgm_segments || []);
        S.segments = clone(S.savedSegments);
      }
      renderAll();
    }).catch(function () { /* keep last known state */ });
  }

  function loadAll(announce) {
    setBusy("load", true);
    S._loadWarnings = [];
    // Meta is load-bearing; secondary payloads degrade to null with a named
    // warning instead of taking the whole control room down (404 = absent).
    function soft(label, promise) {
      return promise.catch(function (e) {
        if (e.status !== 404) S._loadWarnings.push(label + ": " + e.message);
        return null;
      });
    }
    var jobs = {
      meta: api(apiId("")),
      plan: soft("edit-plan", api(apiId("/edit-plan"))),
      motion: soft("motion-plan", api(apiId("/motion-plan"))),
      review: soft("review", api(apiId("/review"))),
      bgm: soft("bgm catalog", api("/reels/api/bgm")),
      audioTiming: soft("audio-timing", api(apiId("/audio-timing")))
    };
    return Promise.all([jobs.meta, jobs.plan, jobs.motion, jobs.review, jobs.bgm, jobs.audioTiming])
      .then(function (res) {
        S.meta = res[0];
        S.savedPlan = res[1];
        S.plan = clone(res[1]);
        S.planValidation = null;
        S._previewFrames = null;
        S.savedMotion = res[2];
        S.motion = clone(res[2]);
        S._motionPreview = null;
        S.review = res[3];
        S.reviewLoaded = true;
        S.bgmTracks = (res[4] && res[4].tracks) || [];
        S.audioTiming = res[5];
        S.savedSegments = clone((S.meta && S.meta.bgm_segments) || []);
        S.segments = clone(S.savedSegments);
        S.stingResult = null;
        S.loaded = true;
        S.loadError = "";
        if (announce) toast("Control room refreshed from saved state.", "ok");
      })
      .catch(function (err) {
        S.loaded = false;
        S.loadError = err.message || "Could not load reel data.";
        if (err.status !== 401) toast(S.loadError, "error");
      })
      .then(function () {
        setBusy("load", false);
        renderAll();
        if (!S.loaded && S.loadError) setStatus(S.loadError);
        else if (S._loadWarnings && S._loadWarnings.length)
          setStatus("Partial load — " + S._loadWarnings.join(" · "));
      });
  }

  /* ----------------------------------------------------------------- init */

  function init() {
    if (!$("detailHead") && !$("detailLayout")) return; // not the detail page
    buildShell();
    selectTab("overview", false);
    renderAll();
    loadAll(false);
    if (window.App && App.onAuthChange) App.onAuthChange(function () { loadAll(false); });
    // The page's own lock toggle changes server state; re-sync chips/gating.
    var lockBtn = $("editLockBtn");
    if (lockBtn) lockBtn.addEventListener("click", function () {
      setTimeout(refreshMetaOnly, 700);
      setTimeout(refreshMetaOnly, 1800);
    });
  }

  if (document.readyState === "loading")
    document.addEventListener("DOMContentLoaded", init);
  else init();
})();
