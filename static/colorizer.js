(() => {
  const reader = document.querySelector('#reader'),
    pages = document.querySelector('#readerPages');
  const btn = document.createElement('button');
  btn.type = 'button';
  btn.id = 'aiColorizeBtn';
  btn.className = 'quiet';
  document.querySelector('#readerMode').before(btn);
  let enabled = false,
    rev = 0,
    notified = false;
  const visible = new Set(),
    cache = new Map(),
    pending = new Map();
  function reset(img) {
    if (img.dataset.colorized === '1' && img.dataset.origSrc) {
      img.dataset.colorized = '0';
      img.src = img.dataset.origSrc;
    }
  }
  function update() {
    btn.setAttribute('aria-pressed', String(enabled));
    btn.textContent = enabled ? '彩色版 · 开' : '彩色版 · 关';
    btn.title = '只显示已渲染的彩页。请到收藏页点击「渲染上色」。';
  }
  async function show(img) {
    if (!enabled || !reader.open || img.dataset.colorized === '1') return;
    const src = img.dataset.origSrc || img.getAttribute('src'),
      v = rev;
    const pair = typeof readerWork !== 'undefined' && readerWork?.renderPages?.[Number(img.dataset.page)];
    if (pair?.src === src && pair.color) cache.set(src, pair.color);
    if (!src?.startsWith('/api/') || src.startsWith('/api/colorized/')) return;
    try {
      if (!cache.has(src)) {
        if (!pending.has(src))
          pending.set(
            src,
            api('/api/colorize-page', {
              method: 'POST',
              body: JSON.stringify({ src, cache_only: true }),
            }).finally(() => pending.delete(src)),
          );
        const d = await pending.get(src);
        if (d.cached && d.url) cache.set(src, d.url);
      }
      if (
        v !== rev ||
        !enabled ||
        !pages.contains(img) ||
        !img.isConnected ||
        (img.dataset.origSrc || img.getAttribute('src')) !== src
      )
        return;
      if (!cache.has(src)) {
        if (!notified) notice('未渲染的页面显示原图。请在收藏中点击「渲染上色」。');
        notified = true;
        return;
      }
      img.dataset.origSrc = src;
      img.dataset.colorized = '1';
      img.src = cache.get(src);
    } catch {
      if (!notified && enabled) {
        notice('暂无可用彩页，保留原图');
        notified = true;
      }
    }
  }
  const observer = new IntersectionObserver(
    (entries) => {
      for (const e of entries)
        if (e.isIntersecting) {
          visible.add(e.target);
          show(e.target);
        } else visible.delete(e.target);
    },
    { root: reader, rootMargin: '200px' },
  );
  // The translator re-parents each image inside a wrapper, even with translation off.
  const tracked = new Set();
  function trackPages() {
    for (const img of tracked) {
      if (pages.contains(img)) continue;
      observer.unobserve(img);
      tracked.delete(img);
      visible.delete(img);
    }
    for (const img of pages.querySelectorAll('img.reader-image')) {
      if (tracked.has(img)) continue;
      tracked.add(img);
      observer.observe(img);
    }
  }
  new MutationObserver((changes) => {
    if (changes.some((c) => c.target === pages || c.target.classList?.contains('tr-page-wrap')))
      trackPages();
  }).observe(pages, { childList: true, subtree: true });
  trackPages();
  window.setCachedColor = (value) => {
    enabled = value;
    rev++;
    notified = false;
    update();
  };
  btn.onclick = () => {
    enabled = !enabled;
    rev++;
    notified = false;
    update();
    if (enabled) visible.forEach(show);
    else pages.querySelectorAll('img').forEach(reset);
  };
  reader.addEventListener('close', () => {
    enabled = false;
    rev++;
    cache.clear();
    update();
    pages.querySelectorAll('img').forEach(reset);
  });
  pages.addEventListener(
    'error',
    (e) => {
      if (e.target.dataset.colorized === '1') reset(e.target);
    },
    true,
  );
  update();
})();
