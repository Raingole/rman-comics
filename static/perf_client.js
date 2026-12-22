(() => {
  // 7-day persistent localStorage + memory cache for comic work details & chapter metadata
  const TTL_MS = 60 * 60 * 1000; // 1h for work lists, 7d for chapter pages
  const CH_TTL_MS = 7 * 24 * 60 * 60 * 1000;
  const MAX_ENTRIES = 150;
  const LS_KEY = 'rman_comic_cache_v1';
  const cache = new Map();

  const CACHEABLE_RE =
    /^\/api\/(?:mangadex\/(?:manga\/[^/]+\/chapters|chapter\/[^/]+$)|(?:copy|komiic|dong|dm5|bao|yy|lezhin)\/(?:work|chapter)\/|jm-preview\/\d+(?:\/chapter\/\d+)?$|pixiv-art-pages\/\d+$)/;

  // Hydrate from localStorage on startup
  try {
    const raw = JSON.parse(localStorage.getItem(LS_KEY) || '[]');
    const now = Date.now();
    for (const [k, v] of raw) {
      if (v && now - v.ts < TTL_MS) cache.set(k, v);
    }
  } catch {}

  function persistLS() {
    try {
      const entries = Array.from(cache.entries()).slice(-MAX_ENTRIES);
      localStorage.setItem(LS_KEY, JSON.stringify(entries));
    } catch {
      // Trim half if localStorage quota exceeded
      try {
        const entries = Array.from(cache.entries()).slice(-50);
        localStorage.setItem(LS_KEY, JSON.stringify(entries));
      } catch {}
    }
  }

  const origFetch = window.fetch;
  window.fetch = async function (input, init) {
    const method = (init && init.method ? init.method : 'GET').toUpperCase();
    const url = typeof input === 'string' ? input : (input && input.url) || '';
    if (method === 'GET' && CACHEABLE_RE.test(url.split('?')[0])) {
      const r18Tag = typeof r18Mode !== 'undefined' && r18Mode ? 'r18:' : 'sfw:';
      const cKey = r18Tag + url;
      const hit = cache.get(cKey);
      const ttl = url.includes('/chapter/') || url.includes('/pixiv-art-pages/') ? CH_TTL_MS : TTL_MS;
      if (hit && Date.now() - hit.ts < ttl) {
        return new Response(hit.body, {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }
      const resp = await origFetch.call(this, input, init);
      if (resp.ok) {
        try {
          const clone = resp.clone();
          const text = await clone.text();
          if (text && text.length < 200000) {
            if (cache.size >= MAX_ENTRIES) {
              cache.delete(cache.keys().next().value);
            }
            cache.set(cKey, { ts: Date.now(), body: text });
            persistLS();
          }
        } catch {}
      }
      return resp;
    }
    return origFetch.call(this, input, init);
  };

  // Reader silent preloader: preload next 4 pages ahead of current page for 0ms flipping
  const preloaded = new Set();
  function preloadAhead() {
    const imgs = Array.from(document.querySelectorAll('#readerPages img.reader-image'));
    if (imgs.length < 2) return;
    const prog = document.getElementById('readerProgress');
    const cur = prog ? Math.max(0, parseInt(prog.value || '1', 10) - 1) : 0;
    for (let i = cur + 1; i <= Math.min(imgs.length - 1, cur + 4); i++) {
      const src = imgs[i].getAttribute('src') || '';
      if (src && !src.includes('/api/komiic/') && !preloaded.has(src)) {
        preloaded.add(src);
        if (preloaded.size > 300) preloaded.clear();
        const im = new Image();
        im.decoding = 'async';
        im.src = src;
      }
    }
  }
  const rp = document.getElementById('readerPages');
  if (rp) new MutationObserver(() => setTimeout(preloadAhead, 150)).observe(rp, { childList: true });
  const rd = document.getElementById('reader');
  if (rd) {
    let pt = 0;
    rd.addEventListener(
      'scroll',
      () => {
        clearTimeout(pt);
        pt = setTimeout(preloadAhead, 200);
      },
      { passive: true },
    );
  }
})();
