const CACHE = "ykt-shell-v10";
const PUSH_CACHE = "rainclass-push-v1";
const PUSH_SUBSCRIPTION_KEY = "/__rainclass_push_subscription__";
const APP_SHELL = ["/", "/manifest.webmanifest", "/icons/icon-192.png", "/icons/icon-512.png"];

self.addEventListener("install", (event) => {
  event.waitUntil(
    caches
      .open(CACHE)
      .then((cache) => cache.addAll(APP_SHELL))
      .then(() => self.skipWaiting()),
  );
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          keys
            .filter((key) => key !== CACHE && key !== PUSH_CACHE)
            .map((key) => caches.delete(key)),
        ),
      )
      .then(() => self.clients.claim()),
  );
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;

  if (request.mode === "navigate") {
    event.respondWith(
      fetch(request)
        .then((response) => {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put("/", copy));
          return response;
        })
        .catch(() => caches.match("/")),
    );
    return;
  }

  event.respondWith(
    caches.match(request).then((cached) => {
      if (cached) return cached;
      return fetch(request).then((response) => {
        if (response.ok) {
          const copy = response.clone();
          caches.open(CACHE).then((cache) => cache.put(request, copy));
        }
        return response;
      });
    }),
  );
});

self.addEventListener("push", (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch {
    payload = {};
  }
  if (!payload || typeof payload !== "object") payload = {};

  const title = payload.title || "RainClass";
  const options = {
    body: payload.body || "你有一条新通知",
    icon: "/icons/icon-192.png",
    badge: "/icons/icon-192.png",
    tag: payload.tag || "rainclass-notification",
    renotify: true,
    data: { url: payload.url || "/" },
  };

  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const targetUrl = new URL(
    event.notification.data?.url || "/",
    self.location.origin,
  ).href;

  event.waitUntil(
    self.clients
      .matchAll({ type: "window", includeUncontrolled: true })
      .then((clientList) => {
        for (const client of clientList) {
          if ("focus" in client) {
            client.navigate(targetUrl);
            return client.focus();
          }
        }
        return self.clients.openWindow(targetUrl);
      }),
  );
});

// 浏览器轮换推送订阅时，先暂存新订阅，再通知打开的页面重新上报。
// 应用关闭时页面收不到消息，下次启动会从 Cache Storage 补报。
self.addEventListener("pushsubscriptionchange", (event) => {
  const subscription = event.newSubscription;
  event.waitUntil(
    (async () => {
      if (subscription) {
        try {
          const cache = await caches.open(PUSH_CACHE);
          await cache.put(
            PUSH_SUBSCRIPTION_KEY,
            new Response(
              JSON.stringify({
                subscription: subscription.toJSON(),
                saved_at: Date.now(),
              }),
              { headers: { "Content-Type": "application/json" } },
            ),
          );
        } catch {
          // Cache Storage 不可用时只依赖打开页面后的重新订阅。
        }
      }
      const clientList = await self.clients.matchAll({
        type: "window",
        includeUncontrolled: true,
      });
      clientList.forEach((client) => {
        client.postMessage({
          type: "push-subscription-change",
          subscription: subscription ? subscription.toJSON() : null,
        });
      });
    })(),
  );
});
