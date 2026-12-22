'use strict';

const SHELL_CACHE = 'rman-offline-shell-v1';
const SHELL = '/rman-offline/';
const COMMON = ['/static/rman_reading_tools.css?v=1', '/static/rman_reading_tools.js?v=1'];
const ALLOWED = new Set([SHELL, ...COMMON]);

self.addEventListener('install', (event) => {
  event.waitUntil(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      await cache.addAll(
        [...ALLOWED].map(
          (url) =>
            new Request(url, {
              credentials: 'omit',
              redirect: 'error',
              cache: 'reload',
            }),
        ),
      );
      await self.skipWaiting();
    })(),
  );
});
self.addEventListener('activate', (event) => {
  event.waitUntil(
    (async () => {
      for (const key of await caches.keys()) {
        if (key.startsWith('rman-offline-shell-') && key !== SHELL_CACHE) await caches.delete(key);
      }
      await self.clients.claim();
    })(),
  );
});
self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);
  if (event.request.method !== 'GET' || url.origin !== self.location.origin) return;
  if (!ALLOWED.has(url.pathname + url.search)) return;
  // This cache contains only the unauthenticated shell and static assets.
  // API, auth, and chapter image requests are never intercepted.
  event.respondWith(
    (async () => {
      const cache = await caches.open(SHELL_CACHE);
      return (await cache.match(url.pathname + url.search)) || (await fetch(event.request));
    })(),
  );
});
