const CACHE_NAME = "memoir-shell-v20";
const APP_ASSETS = [
  "/",
  "/index.html",
  "/signin.html",
  "/registration.html",
  "/dashboard.html",
  "/dashboard.js",
  "/editor.html",
  "/forgot-password.html",
  "/reset-password.html",
  "/terms.html",
  "/privacy.html",
  "/client.js",
  "/styles.css",
  "/manifest.webmanifest",
  "/memoir-icon.svg",
];

self.addEventListener("install", event => {
  event.waitUntil(caches.open(CACHE_NAME).then(cache => cache.addAll(APP_ASSETS)));
  self.skipWaiting();
});

self.addEventListener("activate", event => {
  event.waitUntil(
    caches.keys().then(keys => Promise.all(
      keys
        .filter(key => key.startsWith("memoir-shell-") && key !== CACHE_NAME)
        .map(key => caches.delete(key))
    ))
  );
  self.clients.claim();
});

self.addEventListener("fetch", event => {
  const url = new URL(event.request.url);
  if (event.request.method !== "GET" || url.origin !== self.location.origin || url.pathname.startsWith("/api/")) {
    return;
  }
  event.respondWith(caches.match(event.request).then(cached => cached || fetch(event.request)));
});
