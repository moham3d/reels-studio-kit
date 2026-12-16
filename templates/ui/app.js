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
    else if (path === "/reels/libraries") active = "libraries";
    else if (path === "/reels/catalog") active = "catalog";
    else if (path === "/reels/docs") active = "docs";
    else if (path === "/reels/settings") active = "settings";
    else if (path.indexOf("/reels/") === 0) active = "reels";
    App.setActiveNav(active);
  }

  /* ---------------------------------------------------------------- init */

  function init() {
    updateAuthUI();
    initNav();
    initQueue();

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
        if (action === "open-queue") { openQueue(); return; }
        if (action === "close-queue") { var qd = document.getElementById("queueDialog"); qd && qd.close(); return; }
        if (action === "clear-queue") { clearQueueHistory(); return; }
        if (action === "cancel-queue-job") { cancelQueueJob(actionEl.getAttribute("data-job-id"), actionEl); return; }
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
    var recent = lastQueue.recent || [];
    var active = lastQueue.active_count || (running.length + queued.length);

    document.querySelectorAll("[data-queue-dot]").forEach(function (dot) {
      dot.classList.toggle("is-active", active > 0);
    });
    document.querySelectorAll("[data-queue-label]").forEach(function (lbl) {
      lbl.textContent = active > 0 ? ("Queue (" + active + ")") : "Queue";
    });

    var pill = document.getElementById("queueLivePill");
    var pillText = document.getElementById("queueLiveText");
    if (pill && pillText) {
      if (active > 0) {
        var head = running[0] || queued[0];
        var jtype = String(head.type || "");
        var actionWord = jtype === "render"
          ? "Rendering"
          : (jtype.indexOf("publish") === 0 ? "Publishing" : (jtype === "cover" ? "Flow Cover" : "Flow Post"));
        var pctSuffix = (head.status === "running" && typeof head.progress === "number")
          ? (" · " + head.progress + "%")
          : "";
        var extra = active > 1 ? (" (+" + (active - 1) + " queued)") : "";
        pillText.textContent = actionWord + ": " + head.reel_id + pctSuffix + extra;
        pill.hidden = false;
      } else {
        pill.hidden = true;
      }
    }

    var summary = document.getElementById("queueSummary");
    if (summary) {
      summary.textContent = running.length + " running · " + queued.length + " queued · " + recent.length + " recent";
    }

    var list = document.getElementById("queueList");
    if (!list) return;
    list.replaceChildren();

    function addGroup(title, items, cancellable) {
      if (!items.length) return;
      var hdr = document.createElement("div");
      hdr.className = "queue-section-label";
      hdr.textContent = title;
      list.appendChild(hdr);
      items.forEach(function (job) {
        var row = document.createElement("div");
        row.className = "queue-item";
        var left = document.createElement("div");
        var tline = document.createElement("div");
        tline.className = "queue-item__title";
        if (job.status === "running") {
          var sp = document.createElement("span");
          sp.className = "spin";
          sp.setAttribute("aria-hidden", "true");
          tline.appendChild(sp);
        }
        var badge = document.createElement("span");
        badge.className = "queue-badge queue-badge--" + (job.status || "queued");
        badge.textContent = (job.type || "job").toUpperCase() + (job.position ? (" #" + job.position) : (" · " + job.status));
        tline.appendChild(badge);
        var link = document.createElement("a");
        link.href = "/reels/" + encodeURIComponent(job.reel_id);
        link.textContent = job.title || job.reel_id;
        tline.appendChild(link);
        left.appendChild(tline);

        var meta = document.createElement("div");
        meta.className = "queue-item__meta";
        meta.textContent = job.message || job.status;
        left.appendChild(meta);

        if (job.status === "running" || typeof job.progress === "number") {
          var prow = document.createElement("div");
          prow.className = "queue-progress-row";
          var track = document.createElement("div");
          track.className = "progress-track progress-track--thin";
          var fill = document.createElement("div");
          var hasPct = typeof job.progress === "number";
          fill.className = "progress-fill" +
            (job.status === "running" ? (hasPct ? " is-active" : " is-indeterminate") : "") +
            (job.status === "done" ? " is-done" : "") +
            (job.status === "error" || job.status === "cancelled" ? " is-error" : "");
          if (hasPct) fill.style.width = Math.max(0, Math.min(100, job.progress)) + "%";
          track.appendChild(fill);
          prow.appendChild(track);
          var pctEl = document.createElement("span");
          pctEl.className = "render-pct render-pct--sm" + (job.status === "done" ? " is-done" : "");
          pctEl.textContent = hasPct ? (job.progress + "%") : "…";
          prow.appendChild(pctEl);
          left.appendChild(prow);
        }

        row.appendChild(left);

        if (cancellable) {
          var btn = document.createElement("button");
          btn.type = "button";
          btn.className = "btn btn--danger btn--sm";
          btn.setAttribute("data-action", "cancel-queue-job");
          btn.setAttribute("data-job-id", job.id);
          btn.textContent = "Cancel";
          row.appendChild(btn);
        }
        list.appendChild(row);
      });
    }

    addGroup("Running now", running, true);
    addGroup("Queued", queued, true);
    addGroup("Recent", recent, false);
    if (!running.length && !queued.length && !recent.length) {
      var empty = document.createElement("div");
      empty.className = "muted";
      empty.textContent = "No active or recent jobs.";
      list.appendChild(empty);
    }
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
    var qd = document.getElementById("queueDialog");
    var isOpen = !!(qd && qd.open);
    var active = q ? (q.active_count || 0) : 0;
    var delay = (active > 0 || isOpen) ? 3000 : 15000;
    queueTimer = setTimeout(refreshQueue, delay);
  }

  function openQueue() {
    if (!App.getKey()) { openLogin(""); return; }
    var qd = document.getElementById("queueDialog");
    if (qd) {
      if (lastQueue) renderQueueUI(lastQueue);
      qd.showModal();
      refreshQueue();
    }
  }

  async function cancelQueueJob(jobId, btn) {
    if (!jobId) return;
    if (btn) btn.disabled = true;
    try {
      var res = await App.apiFetch("/reels/api/queue/" + encodeURIComponent(jobId) + "/cancel", { method: "POST" });
      var data = await res.json();
      if (res.ok && data.queue) {
        renderQueueUI(data.queue);
        window.dispatchEvent(new CustomEvent("studio:queue-update", { detail: data.queue }));
        App.toast("Job cancelled", "info");
      } else {
        App.toast((data && data.error) || "Could not cancel job", "error");
      }
    } catch (e) {
      if (e.status !== 401) App.toast("Could not cancel job", "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function clearQueueHistory() {
    try {
      var res = await App.apiFetch("/reels/api/queue/clear", { method: "POST" });
      var data = await res.json();
      if (res.ok && data.queue) {
        renderQueueUI(data.queue);
        App.toast("Queue history cleared", "ok");
      }
    } catch (e) { /* ignore */ }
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

  document.addEventListener("DOMContentLoaded", init);
})();
