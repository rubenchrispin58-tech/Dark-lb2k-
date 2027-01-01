// Service worker de Dark B2K : le site s'ouvre et montre les anciennes discussions même sans Internet.
const VERSION = "b2k-v1";
const COQUE = "/";  // la page elle-même ; les discussions sont déjà dans le navigateur (localStorage)

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(VERSION).then((c) => c.add(COQUE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((cles) => Promise.all(cles.filter((k) => k !== VERSION).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (e) => {
  const req = e.request;
  if (req.method !== "GET") return;  // jamais les envois de messages
  const url = new URL(req.url);
  if (url.origin !== location.origin) return;
  // L'IA, le compte et les réglages doivent toujours venir du serveur : jamais de cache
  if (url.pathname.startsWith("/api/") || url.pathname.startsWith("/telegram/")) return;

  // La page : on prend le réseau d'abord, et on garde une copie pour l'ouverture hors ligne
  if (req.mode === "navigate" || url.pathname === "/") {
    e.respondWith(
      fetch(req).then((res) => {
        const copie = res.clone();
        caches.open(VERSION).then((c) => c.put(COQUE, copie));
        return res;
      }).catch(() => caches.match(COQUE))
    );
    return;
  }
  // Icônes et fichiers fixes : cache d'abord
  e.respondWith(caches.match(req).then((trouve) => trouve || fetch(req).then((res) => {
    const copie = res.clone();
    caches.open(VERSION).then((c) => c.put(req, copie));
    return res;
  }).catch(() => trouve)));
});
