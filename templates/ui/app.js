/* Reels Studio — shared shell, auth, formatting, dialogs, toasts */
(function () {
  "use strict";

  var KEY_STORAGE = "vram_gateway_api_key";
  var App = (window.App = {});
  var authListeners = [];
  var confirmResolve = null;
  var sessionState = { key: null, promise: null };

  /* ---------------------------------------------------------------- storage */

  App.getKey = function () {
    try { return localStorage.getItem(KEY_STORAGE) || ""; } catch (e) { return ""; }
  };

  // Exchange the API key for an HttpOnly media-session cookie. Media tags
  // (<img>/<video>/<audio>) cannot send headers, and the key must not travel
  // in a URL. The cookie is created once per key per page and reused.
  function ensureSession(key) {
    key = key || App.getKey();
    if (!key) return Promise.resolve(false);
    if (sessionState.key === key && sessionState.promise) return sessionState.promise;
    sessionState.key = key;
    sessionState.promise = fetch("/reels/api/session", {
      method: "POST",
      headers: { "X-Api-Key": key },
      credentials: "same-origin",
      cache: "no-store"
    }).then(function (res) {
      if (!res.ok) {
        sessionState.key = null;
        sessionState.promise = null;
      }
      return res.ok;
    }).catch(function () {
      sessionState.key = null;
      sessionState.promise = null;
      return false;
    });
    return sessionState.promise;
  }

  App.ensureSession = ensureSession;

  App.setKey = function (value) {
    try { localStorage.setItem(KEY_STORAGE, String(value || "")); } catch (e) {}
    sessionState.key = null;
    sessionState.promise = null;
    ensureSession();
    updateAuthUI();
    emitAuth();
  };

  App.clearKey = function () {
    var key = App.getKey();
    try { localStorage.removeItem(KEY_STORAGE); } catch (e) {}
    sessionState.key = null;
    sessionState.promise = null;
    if (key) {
      fetch("/reels/api/session", {
        method: "DELETE",
        headers: { "X-Api-Key": key },
        credentials: "same-origin",
        cache: "no-store"
      }).catch(function () {});
    }
    updateAuthUI();
    emitAuth();
  };

  App.onAuthChange = function (fn) {
    if (typeof fn === "function") authListeners.push(fn);
  };

  function emitAuth() {
    authListeners.forEach(function (fn) {
      try { fn(App.getKey()); } catch (e) { console.error(e); }
    });
  }

  function updateAuthUI() {
    var has = !!App.getKey();
    document.querySelectorAll("[data-auth-label]").forEach(function (el) {
      el.textContent = has ? "API key set" : "Connect";
    });
    document.querySelectorAll("[data-auth-state]").forEach(function (el) {
      el.classList.toggle("is-connected", has);
    });
    document.querySelectorAll("[data-auth-signout]").forEach(function (el) {
      el.hidden = !has;
    });
    document.querySelectorAll("[data-auth-button]").forEach(function (el) {
      el.setAttribute("aria-label", has ? "API key set. Change key." : "Connect with an API key.");
    });
  }

  /* ---------------------------------------------------------------- fetch */

  App.apiFetch = async function (url, opts) {
    opts = opts || {};
    var key = App.getKey();
    // Make sure protected media loaded from this page's data has a session
    // cookie before the page renders <img>/<video> URLs.
    if (key) await ensureSession(key);
    var headers = new Headers(opts.headers || {});
    if (key) headers.set("X-Api-Key", key);
    var res = await fetch(url, Object.assign({}, opts, { credentials: "same-origin", headers: headers }));
    if (res.status === 401) {
      openLogin("That key was rejected. Check it and try again.");
      var err = new Error("Unauthorized");
      err.status = 401;
      throw err;
    }
    return res;
  };

  // Media URLs no longer carry the API key; the signed session cookie
  // authorizes GET /reels/files/*. The function stays so pages keep working.
  App.mediaUrl = function (url) {
    if (!url) return "";
    if (url.indexOf("/reels/files/") === 0 && App.getKey()) ensureSession();
    return url;
  };

  App.thumbUrl = function (reel, width) {
    var asset = reel && reel.assets && (reel.assets.cover || reel.assets.thumb);
    var url = asset && asset.url
      ? asset.url
      : "/reels/files/" + encodeURIComponent(reel.reel_id) + "/cover.jpg";
    var w = width || 480;
    var sep = url.indexOf("?") >= 0 ? "&" : "?";
    return App.mediaUrl(url + sep + "w=" + encodeURIComponent(String(w)));
  };

  /* ---------------------------------------------------------------- format */

  App.esc = function (value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  };

  App.fmtInt = function (value) {
    return new Intl.NumberFormat("en-US").format(Number(value) || 0);
  };

  App.fmtNum = function (value) {
    var n = Number(value) || 0;
    if (n < 1000) return String(n);
    return new Intl.NumberFormat("en-US", { notation: "compact", maximumFractionDigits: 1 }).format(n);
  };

  App.fmtBytes = function (value) {
    var n = Number(value) || 0;
    if (n < 1024) return n + " B";
    if (n < 1048576) return (n / 1024).toFixed(1) + " KB";
    return (n / 1048576).toFixed(1) + " MB";
  };

  App.fmtDate = function (iso) {
    if (!iso) return "";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    return d.toLocaleString("en-GB", {
      year: "numeric", month: "short", day: "numeric",
      hour: "2-digit", minute: "2-digit", hour12: false
    });
  };

  App.relTime = function (iso) {
    if (!iso) return "";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return String(iso);
    var seconds = Math.round((Date.now() - d.getTime()) / 1000);
    if (seconds < 60) return "just now";
    if (seconds < 3600) return Math.round(seconds / 60) + "m ago";
    if (seconds < 86400) return Math.round(seconds / 3600) + "h ago";
    if (seconds < 604800) return Math.round(seconds / 86400) + "d ago";
    return App.fmtDate(iso);
  };

  App.statusLabel = function (status) {
    var labels = {
      draft: "Draft",
      ready: "Ready",
      rendered: "Rendered",
      scheduled: "Scheduled",
      published: "Published"
    };
    return labels[status] || (status ? status.charAt(0).toUpperCase() + status.slice(1) : "Draft");
  };

  App.statusClass = function (status) {
    return "status--" + (status || "draft");
  };

  /* ---------------------------------------------------------------- icons / toast / copy */

  App.icon = function (name, className) {
    var svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", "icon " + (className || ""));
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    var use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "/reels/ui/icons.svg#i-" + name);
    svg.appendChild(use);
    return svg;
  };

  App.toast = function (message, tone) {
    var stack = document.getElementById("toastStack");
    if (!stack) return;
    var el = document.createElement("div");
    el.className = "toast" + (tone === "error" ? " toast--error" : tone === "info" ? " toast--info" : "");
    el.textContent = message;
    stack.appendChild(el);
    setTimeout(function () {
      el.classList.add("is-out");
      setTimeout(function () { el.remove(); }, 200);
    }, 3800);
  };

  App.copy = async function (text, button) {
    var value = String(text || "");
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(value);
      } else {
        var ta = document.createElement("textarea");
        ta.value = value;
        ta.setAttribute("readonly", "");
        ta.style.position = "fixed";
        ta.style.opacity = "0";
        document.body.appendChild(ta);
        ta.select();
        document.execCommand("copy");
        ta.remove();
      }
      App.toast("Copied", "ok");
      if (button) button.setAttribute("data-copied", "true");
    } catch (e) {
      App.toast("Could not copy to the clipboard", "error");
    }
  };

  /* ---------------------------------------------------------------- dialogs */

  function openLogin(message) {
    var dialog = document.getElementById("loginDialog");
    var status = document.getElementById("authStatus");
    var input = document.getElementById("apiKeyInput");
    if (!dialog || !status || !input) return;
    status.classList.remove("is-error");
    status.textContent = message || (App.getKey()
      ? "A key is already set. Enter a new one to replace it."
      : "Enter the studio API key. It stays in this browser.");
    input.value = "";
    if (!dialog.open) dialog.showModal();
    setTimeout(function () { input.focus(); }, 30);
  }

  App.openLogin = openLogin;

  App.confirm = function (message, label) {
    var dialog = document.getElementById("confirmDialog");
    if (!dialog) return Promise.resolve(window.confirm(message));
    var text = document.getElementById("confirmText");
    var ok = document.getElementById("confirmOk");
    if (text) text.textContent = message;
    if (ok) ok.textContent = label || "Delete";
    return new Promise(function (resolve) {
      confirmResolve = resolve;
      dialog.showModal();
    });
  };

  function finishConfirm(value) {
    var dialog = document.getElementById("confirmDialog");
    var resolve = confirmResolve;
    confirmResolve = null;
    if (dialog && dialog.open) dialog.close();
    if (resolve) resolve(value);
  }

  /* ---------------------------------------------------------------- nav */

  App.setActiveNav = function (name) {
    document.querySelectorAll("[data-nav]").forEach(function (link) {
      var active = link.getAttribute("data-nav") === name;
      link.classList.toggle("is-active", active);
      if (active) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    });
  };

  function initNav() {
    var path = (location.pathname || "/").replace(/\/+$/, "") || "/";
    var params = new URLSearchParams(location.search);
    var fmt = (params.get("format") || "").toLowerCase();
    var active = "dashboard";
    if (path === "/videos") active = "videos";
    else if (path === "/reels" || path === "/reels/dashboard") active = "dashboard";
    else if (path === "/reels/list") active = fmt === "long" ? "videos" : "reels";
    else if (path === "/reels/queue") active = "queue";
    else if (path === "/reels/agents") active = "agents";
    else if (path === "/reels/libraries" || path === "/reels/catalog") active = "libraries";
    else if (path === "/reels/docs") active = "docs";
    else if (path === "/reels/settings") active = "settings";
    else if (path.indexOf("/reels/") === 0) active = "reels";
    App.setActiveNav(active);
  }

  /* ---------------------------------------------------------------- init */

  function init() {
    updateAuthUI();
    initNav();
    initChannels();
    initQueue();
    initPush();

    var loginDialog = document.getElementById("loginDialog");
    var loginForm = document.getElementById("loginForm");
    var authInput = document.getElementById("apiKeyInput");
    var authStatus = document.getElementById("authStatus");

    if (loginForm && loginDialog && authInput) {
      loginForm.addEventListener("submit", function (event) {
        event.preventDefault();
        var key = authInput.value.trim();
        if (!key) {
          authStatus.textContent = "Enter an API key first.";
          authStatus.classList.add("is-error");
          authInput.focus();
          return;
        }
        App.setKey(key);
        loginDialog.close();
        App.toast("Key saved", "ok");
      });
      loginDialog.addEventListener("close", function () {
        authInput.value = "";
        if (authStatus) {
          authStatus.textContent = "";
          authStatus.classList.remove("is-error");
        }
      });
    }

    var confirmDialog = document.getElementById("confirmDialog");
    if (confirmDialog) {
      confirmDialog.addEventListener("close", function () {
        if (confirmResolve) {
          var resolve = confirmResolve;
          confirmResolve = null;
          resolve(false);
        }
      });
      confirmDialog.addEventListener("click", function (event) {
        if (event.target === confirmDialog) finishConfirm(false);
      });
    }

    document.querySelectorAll("dialog").forEach(function (dialog) {
      dialog.addEventListener("click", function (event) {
        if (event.target === dialog) dialog.close();
      });
    });

    document.addEventListener("click", function (event) {
      var actionEl = event.target.closest("[data-action]");
      if (actionEl) {
        var action = actionEl.getAttribute("data-action");
        if (action === "open-login") { openLogin(""); return; }
        if (action === "close-login") { loginDialog && loginDialog.close(); return; }
        if (action === "sign-out") {
          App.clearKey();
          if (loginDialog) loginDialog.close();
          App.toast("Signed out", "info");
          return;
        }
        if (action === "confirm-cancel") { finishConfirm(false); return; }
        if (action === "confirm-ok") { finishConfirm(true); return; }
        if (action === "toggle-push") { App.push && App.push.toggle(); return; }
      }

      var copyEl = event.target.closest("[data-copy], [data-copy-target]");
      if (copyEl) {
        var target = copyEl.getAttribute("data-copy-target");
        var text = target
          ? (document.querySelector(target) || {}).textContent || ""
          : copyEl.getAttribute("data-copy") || "";
        App.copy(text, copyEl);
      }
    });
  }

  var queueTimer = null;
  var lastQueue = null;

  function renderQueueUI(q) {
    lastQueue = q || { active_count: 0, running: [], queued: [], recent: [] };
    var running = lastQueue.running || [];
    var queued = lastQueue.queued || [];
    var active = lastQueue.active_count || (running.length + queued.length);

    document.querySelectorAll("[data-queue-dot]").forEach(function (dot) {
      dot.classList.toggle("is-active", active > 0);
    });
    document.querySelectorAll("[data-queue-label]").forEach(function (lbl) {
      lbl.textContent = active > 0 ? ("Queue (" + active + ")") : "Queue";
    });
  }

  async function refreshQueue() {
    if (!App.getKey()) return null;
    try {
      var res = await App.apiFetch("/reels/api/queue");
      if (!res.ok) return null;
      var q = await res.json();
      renderQueueUI(q);
      window.dispatchEvent(new CustomEvent("studio:queue-update", { detail: q }));
      scheduleQueuePoll(q);
      return q;
    } catch (e) {
      return null;
    }
  }

  function scheduleQueuePoll(q) {
    if (queueTimer) { clearTimeout(queueTimer); queueTimer = null; }
    if (!App.getKey()) return;
    var active = q ? (q.active_count || 0) : 0;
    var delay = active > 0 ? 3000 : 15000;
    queueTimer = setTimeout(refreshQueue, delay);
  }

  function initQueue() {
    App.refreshQueue = refreshQueue;
    App.onAuthChange(function (key) {
      if (key) refreshQueue();
      else {
        if (queueTimer) { clearTimeout(queueTimer); queueTimer = null; }
        renderQueueUI({ active_count: 0, running: [], queued: [], recent: [] });
      }
    });
    if (App.getKey()) refreshQueue();
  }

  /* ---------------------------------------------------------------- web push */

  var pushState = {
    supported: false,
    permission: "default",
    subscribed: false,
    endpoint: "",
    busy: false
  };

  function urlBase64ToUint8Array(base64String) {
    var padding = "=".repeat((4 - (base64String.length % 4)) % 4);
    var base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
    var raw = window.atob(base64);
    var out = new Uint8Array(raw.length);
    for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
    return out;
  }

  function updatePushUI() {
    var active = !!pushState.subscribed;
    var denied = pushState.permission === "denied";
    document.querySelectorAll("[data-push-dot]").forEach(function (dot) {
      dot.classList.toggle("is-active", active);
      dot.classList.toggle("is-denied", !active && denied);
    });
    document.querySelectorAll("[data-push-label]").forEach(function (lbl) {
      lbl.textContent = active ? "Alerts on" : "Alerts";
    });
    document.querySelectorAll("[data-push-button]").forEach(function (btn) {
      btn.disabled = !!pushState.busy;
      var title = !pushState.supported
        ? "Push notifications not supported in this browser"
        : (active ? "Push notifications enabled — click to disable" : (denied ? "Notifications blocked in browser settings" : "Enable push notifications"));
      btn.title = title;
      btn.setAttribute("aria-label", title);
      btn.setAttribute("aria-pressed", active ? "true" : "false");
    });
    window.dispatchEvent(new CustomEvent("studio:push-update", { detail: Object.assign({}, pushState) }));
  }

  async function getServiceWorkerReg() {
    if (!("serviceWorker" in navigator)) return null;
    var reg = await navigator.serviceWorker.getRegistration("/");
    if (!reg) reg = await navigator.serviceWorker.register("/reels/sw.js", { scope: "/" });
    await navigator.serviceWorker.ready;
    return reg;
  }

  async function refreshPushState() {
    pushState.supported = Boolean(
      window.isSecureContext &&
      "serviceWorker" in navigator &&
      "PushManager" in window &&
      "Notification" in window
    );
    pushState.permission = ("Notification" in window) ? Notification.permission : "denied";
    if (!pushState.supported) {
      pushState.subscribed = false;
      pushState.endpoint = "";
      updatePushUI();
      return pushState;
    }
    try {
      var reg = await navigator.serviceWorker.getRegistration("/");
      if (reg && reg.pushManager) {
        var sub = await reg.pushManager.getSubscription();
        pushState.subscribed = !!sub;
        pushState.endpoint = sub ? sub.endpoint : "";
      } else {
        pushState.subscribed = false;
        pushState.endpoint = "";
      }
    } catch (e) {
      pushState.subscribed = false;
      pushState.endpoint = "";
    }
    updatePushUI();
    return pushState;
  }

  async function enablePush() {
    if (!App.getKey()) { openLogin("Connect with your API key to enable push notifications."); return false; }
    if (!pushState.supported) {
      App.toast("Push notifications require HTTPS and a supported browser (on iOS, Add to Home Screen first).", "error");
      return false;
    }
    if (Notification.permission === "denied") {
      App.toast("Notifications are blocked in your browser site settings.", "error");
      updatePushUI();
      return false;
    }
    pushState.busy = true;
    updatePushUI();
    try {
      var perm = Notification.permission === "granted"
        ? "granted"
        : await Notification.requestPermission();
      pushState.permission = perm;
      if (perm !== "granted") {
        App.toast("Notification permission was not granted.", "info");
        return false;
      }
      var statusRes = await App.apiFetch("/reels/api/push/status");
      var statusData = await statusRes.json();
      if (!statusRes.ok || !statusData.enabled || !statusData.vapid_public_key) {
        App.toast((statusData && statusData.error) || "Push service is not available on the server.", "error");
        return false;
      }
      var reg = await getServiceWorkerReg();
      var sub = await reg.pushManager.getSubscription();
      if (!sub) {
        sub = await reg.pushManager.subscribe({
          userVisibleOnly: true,
          applicationServerKey: urlBase64ToUint8Array(statusData.vapid_public_key)
        });
      }
      var saveRes = await App.apiFetch("/reels/api/push/subscribe", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ subscription: sub.toJSON() })
      });
      if (!saveRes.ok) {
        var errData = await saveRes.json().catch(function () { return {}; });
        App.toast(errData.error || "Could not save push subscription.", "error");
        return false;
      }
      pushState.subscribed = true;
      pushState.endpoint = sub.endpoint;
      App.toast("Push notifications enabled on this device.", "ok");
      return true;
    } catch (e) {
      if (e && e.status !== 401) App.toast("Could not enable push notifications: " + (e.message || e), "error");
      return false;
    } finally {
      pushState.busy = false;
      updatePushUI();
    }
  }

  async function disablePush() {
    pushState.busy = true;
    updatePushUI();
    try {
      var reg = await navigator.serviceWorker.getRegistration("/");
      var sub = reg && reg.pushManager ? await reg.pushManager.getSubscription() : null;
      var endpoint = sub ? sub.endpoint : pushState.endpoint;
      if (sub) {
        try { await sub.unsubscribe(); } catch (e) {}
      }
      if (endpoint && App.getKey()) {
        await App.apiFetch("/reels/api/push/unsubscribe", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ endpoint: endpoint })
        }).catch(function () {});
      }
      pushState.subscribed = false;
      pushState.endpoint = "";
      App.toast("Push notifications disabled on this device.", "info");
      return true;
    } catch (e) {
      if (e && e.status !== 401) App.toast("Could not disable push notifications.", "error");
      return false;
    } finally {
      pushState.busy = false;
      updatePushUI();
    }
  }

  async function togglePush() {
    if (pushState.busy) return;
    await refreshPushState();
    if (pushState.subscribed) return disablePush();
    return enablePush();
  }

  async function sendTestPush() {
    if (!App.getKey()) { openLogin(""); return null; }
    var res = await App.apiFetch("/reels/api/push/test", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(pushState.endpoint ? { endpoint: pushState.endpoint } : {})
    });
    var data = await res.json();
    if (!res.ok) {
      App.toast((data && data.error) || "Test push failed", "error");
      return null;
    }
    if (data.sent > 0) App.toast("Test notification sent (" + data.sent + " device" + (data.sent === 1 ? "" : "s") + ")", "ok");
    else App.toast("No subscribed devices reached (total: " + (data.total || 0) + ")", "info");
    return data;
  }

  /* ---------------------------------------------------------------- channels */

  var CHANNEL_STORAGE = "studio_active_channel";
  var channelState = {
    list: [],
    active: (function () {
      try {
        var urlCh = new URLSearchParams(location.search).get("channel");
        if (urlCh && urlCh.trim()) return urlCh.trim().toLowerCase();
      } catch (e) {}
      try { return localStorage.getItem(CHANNEL_STORAGE) || "taaraf"; } catch (e) { return "taaraf"; }
    })(),
    loaded: false
  };

  function getActiveChannelObj() {
    if (channelState.active === "all") return null;
    return channelState.list.find(function (c) { return c.channel_id === channelState.active; }) || null;
  }

  function renderChannelSwitcher() {
    var sel = document.getElementById("activeChannelSelect");
    var dot = document.getElementById("activeChannelDot");
    var brandText = document.getElementById("brandText");
    if (!sel) return;
    sel.replaceChildren();
    var allOpt = document.createElement("option");
    allOpt.value = "all";
    allOpt.textContent = "All Channels";
    sel.appendChild(allOpt);
    var items = channelState.list.length
      ? channelState.list
      : [{ channel_id: "taaraf", display_name: "Taaraf", short_label: "TAARAF", language: "ar", accent_color: "#F59E0B" }];
    items.forEach(function (ch) {
      var opt = document.createElement("option");
      opt.value = ch.channel_id;
      opt.textContent = ch.display_name + " (" + String(ch.language || "").toUpperCase() + ")";
      sel.appendChild(opt);
    });
    var valid = channelState.active === "all" || items.some(function (c) { return c.channel_id === channelState.active; });
    if (!valid) channelState.active = items[0].channel_id;
    sel.value = channelState.active;
    var activeObj = getActiveChannelObj();
    if (dot) dot.style.background = activeObj ? (activeObj.accent_color || "#F59E0B") : "#94a3b8";
    if (brandText) brandText.textContent = activeObj ? (activeObj.short_label || activeObj.display_name.toUpperCase()) : "STUDIO";
  }

  function setActiveChannel(cid, silent) {
    var next = String(cid || "taaraf").trim().toLowerCase() || "taaraf";
    channelState.active = next;
    try { localStorage.setItem(CHANNEL_STORAGE, next); } catch (e) {}
    try {
      var u = new URL(location.href);
      if (next === "all") u.searchParams.set("channel", "all");
      else u.searchParams.set("channel", next);
      history.replaceState(null, "", u.pathname + u.search + u.hash);
    } catch (e) {}
    renderChannelSwitcher();
    if (!silent) {
      window.dispatchEvent(new CustomEvent("studio:channel-change", {
        detail: { channel_id: next, channel: getActiveChannelObj() }
      }));
    }
  }

  function renderChannelBar(container, countsMap, onSelect) {
    if (!container) return;
    var active = channelState.active || "taaraf";
    var counts = countsMap || {};
    var total = 0;
    Object.keys(counts).forEach(function (k) { total += Number(counts[k] || 0); });
    var items = channelState.list.length
      ? channelState.list
      : [{ channel_id: "taaraf", display_name: "Taaraf", language: "ar", accent_color: "#F59E0B" }];

    container.replaceChildren();
    function addPill(id, label, color, lang, count) {
      var btn = document.createElement("button");
      btn.type = "button";
      btn.className = "ch-pill" + (active === id ? " is-active" : "");
      btn.setAttribute("data-channel", id);
      btn.setAttribute("aria-pressed", active === id ? "true" : "false");
      if (color) {
        btn.style.setProperty("--ch-accent", color);
        var dot = document.createElement("span");
        dot.className = "ch-pill__dot";
        dot.style.background = color;
        btn.appendChild(dot);
      }
      var nameEl = document.createElement("span");
      nameEl.textContent = label;
      btn.appendChild(nameEl);
      if (lang) {
        var langEl = document.createElement("span");
        langEl.className = "ch-pill__lang";
        langEl.textContent = String(lang).toUpperCase();
        btn.appendChild(langEl);
      }
      if (typeof count === "number" && Number.isFinite(count)) {
        var cEl = document.createElement("span");
        cEl.className = "ch-pill__count";
        cEl.textContent = String(count);
        btn.appendChild(cEl);
      }
      btn.addEventListener("click", function () {
        if (id === active) return;
        setActiveChannel(id, false);
        if (typeof onSelect === "function") onSelect(id);
      });
      container.appendChild(btn);
    }

    if (items.length > 1 || active === "all") {
      addPill("all", "All channels", "#94a3b8", "", Object.keys(counts).length ? total : undefined);
    }
    items.forEach(function (ch) {
      var cnt = Object.prototype.hasOwnProperty.call(counts, ch.channel_id) ? Number(counts[ch.channel_id] || 0) : undefined;
      addPill(ch.channel_id, ch.display_name || ch.channel_id, ch.accent_color || "#F59E0B", ch.language || "", cnt);
    });
  }

  async function loadChannels() {
    if (!App.getKey()) {
      renderChannelSwitcher();
      return [];
    }
    try {
      var res = await App.apiFetch("/reels/api/channels");
      if (!res.ok) return channelState.list;
      var data = await res.json();
      channelState.list = Array.isArray(data.channels) ? data.channels : [];
      channelState.loaded = true;
      // If authenticated with a channel-scoped key, lock the switcher to that single channel.
      if (channelState.list.length === 1 && channelState.active !== channelState.list[0].channel_id && channelState.active !== "all") {
        setActiveChannel(channelState.list[0].channel_id, true);
      } else {
        renderChannelSwitcher();
      }
      window.dispatchEvent(new CustomEvent("studio:channels-loaded", { detail: { channels: channelState.list.slice() } }));
      return channelState.list;
    } catch (e) {
      return channelState.list;
    }
  }

  function initChannels() {
    App.channels = {
      getList: function () { return channelState.list.slice(); },
      getActiveId: function () { return channelState.active || "taaraf"; },
      getActive: getActiveChannelObj,
      setActive: setActiveChannel,
      renderBar: renderChannelBar,
      refresh: loadChannels
    };
    App.getActiveChannel = function () { return channelState.active || "taaraf"; };
    App.setActiveChannel = setActiveChannel;
    App.renderChannelBar = renderChannelBar;
    renderChannelSwitcher();
    var sel = document.getElementById("activeChannelSelect");
    if (sel) {
      sel.addEventListener("change", function () {
        setActiveChannel(sel.value, false);
      });
    }
    App.onAuthChange(function (key) {
      if (key) loadChannels();
    });
    if (App.getKey()) loadChannels();
  }

  function initPush() {
    App.push = {
      getState: function () { return Object.assign({}, pushState); },
      refresh: refreshPushState,
      enable: enablePush,
      disable: disablePush,
      toggle: togglePush,
      sendTest: sendTestPush
    };
    refreshPushState();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
