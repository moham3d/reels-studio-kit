/* Taaraf Studio — Service Worker for Web Push Notifications */
"use strict";

self.addEventListener("install", function () {
  self.skipWaiting();
});

self.addEventListener("activate", function (event) {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("push", function (event) {
  var payload = {};
  if (event.data) {
    try {
      payload = event.data.json();
    } catch (e) {
      payload = { title: "Taaraf Studio", body: event.data.text() };
    }
  }
  var title = payload.title || "Taaraf Studio";
  var options = {
    body: payload.body || "",
    icon: payload.icon || "/reels/ui/favicon.svg",
    badge: payload.icon || "/reels/ui/favicon.svg",
    tag: payload.tag || "taaraf-studio",
    renotify: true,
    data: {
      url: payload.url || "/reels",
      event: payload.event || ""
    }
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", function (event) {
  event.notification.close();
  var targetUrl = (event.notification && event.notification.data && event.notification.data.url) || "/reels";
  var resolved = new URL(targetUrl, self.location.origin).href;

  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then(function (clientList) {
      for (var i = 0; i < clientList.length; i++) {
        var client = clientList[i];
        if (client.url === resolved && "focus" in client) {
          return client.focus();
        }
      }
      for (var j = 0; j < clientList.length; j++) {
        var anyClient = clientList[j];
        if (anyClient.url.indexOf(self.location.origin + "/reels") === 0 && "focus" in anyClient) {
          if ("navigate" in anyClient) {
            return anyClient.navigate(resolved).then(function (c) { return c ? c.focus() : undefined; });
          }
          return anyClient.focus();
        }
      }
      if (self.clients.openWindow) {
        return self.clients.openWindow(resolved);
      }
    })
  );
});
