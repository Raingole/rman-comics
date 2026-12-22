(() => {
  const reader = document.querySelector('#reader'),
    pages = document.querySelector('#readerPages'),
    button = document.querySelector('#aiTranslateBtn');
  const cache = new Map(),
    pending = new Set(),
    failed = new Set();
  let warmRun = 0;
  let mode = '',
    timer,
    epoch = 0,
    last = 0,
    dir = 1,
    quiet = 0;
  const el = (tag, cls, text = '') => {
    const n = document.createElement(tag);
    n.className = cls;
    n.textContent = text;
    return n;
  };
  const srcOf = (img) => img.dataset.origSrc || img.getAttribute('src');
  // Work on a bounded copy of the text crop. Infer stroke polarity from local contrast.
  function replaceInk(img, it) {
    const [a, b, c, d] = it.box,
      w = img.naturalWidth,
      h = img.naturalHeight;
    const sw = (w * (d - b)) / 1000,
      sh = (h * (c - a)) / 1000,
      scale = Math.min(1, 640 / Math.max(sw, sh));
    const canvas = el('canvas', ''),
      W = (canvas.width = Math.max(1, Math.round(sw * scale))),
      H = (canvas.height = Math.max(1, Math.round(sh * scale)));
    const ctx = canvas.getContext('2d', { willReadFrequently: true });
    ctx.drawImage(img, (w * b) / 1000, (h * a) / 1000, sw, sh, 0, 0, W, H);
    const pixels = ctx.getImageData(0, 0, W, H),
      p = pixels.data,
      N = W * H;
    const stride = W + 1,
      sum = new Uint32Array(stride * (H + 1)),
      lum = new Uint8Array(N);
    for (let y = 0; y < H; y++) {
      let row = 0;
      for (let x = 0; x < W; x++) {
        const i = y * W + x,
          j = i * 4;
        lum[i] = (p[j] * 3 + p[j + 1] * 6 + p[j + 2]) / 10;
        row += lum[i];
        sum[(y + 1) * stride + x + 1] = sum[y * stride + x + 1] + row;
      }
    }
    const light = sum[sum.length - 1] / N > 126;
    const radius = Math.max(4, Math.min(24, Math.round(Math.min(W, H) / 5)));
    const mask = new Uint8Array(N);
    for (let y = 0; y < H; y++)
      for (let x = 0; x < W; x++) {
        const l = Math.max(0, x - radius),
          r = Math.min(W, x + radius + 1),
          t = Math.max(0, y - radius) * stride,
          u = Math.min(H, y + radius + 1) * stride;
        const mean = ((sum[u + r] - sum[u + l] - sum[t + r] + sum[t + l]) * stride) / ((u - t) * (r - l));
        const i = y * W + x;
        if (
          (mean - lum[i]) * (light ? 1 : -1) > 28 ||
          (light && mean > 210 && lum[i] < 188) ||
          (!light && mean < 45 && lum[i] > 67)
        ) {
          mask[i] = 1;
          if (x) mask[i - 1] = 1;
          if (x < W - 1) mask[i + 1] = 1;
          if (y) mask[i - W] = 1;
          if (y < H - 1) mask[i + W] = 1;
        }
      }
    // Fill inward from adjacent unmasked pixels, without painting the whole rectangle.
    const queue = new Int32Array(N);
    let end = 0;
    function neighbors(i, fn) {
      if (i % W) fn(i - 1);
      if (i % W < W - 1) fn(i + 1);
      if (i >= W) fn(i - W);
      if (i < N - W) fn(i + W);
    }
    function enqueue(i) {
      if (mask[i] === 1) {
        mask[i] = 2;
        queue[end++] = i;
      }
    }
    for (let i = 0; i < N; i++) if (!mask[i]) neighbors(i, enqueue);
    for (let k = 0; k < end; k++) {
      const i = queue[k];
      let r = 0,
        g = 0,
        b = 0,
        n = 0;
      neighbors((i2) => {
        if (mask[i2]) {
          enqueue(i2);
          return;
        }
        const j = i2 * 4;
        r += p[j];
        g += p[j + 1];
        b += p[j + 2];
        n++;
      });
      const j = i * 4;
      if (n) {
        p[j] = r / n;
        p[j + 1] = g / n;
        p[j + 2] = b / n;
      }
      mask[i] = 0;
    }
    ctx.putImageData(pixels, 0, 0);
    return { canvas, light };
  }
  function draw(img, data) {
    const layer = img.nextElementSibling;
    if (!layer || !img.complete || !img.naturalWidth || !img.clientWidth) return;
    const key = [img.src, img.clientWidth, img.clientHeight].join('|');
    if (layer.dataset.key === key) return;
    layer.replaceChildren();
    layer.dataset.key = key;
    Object.assign(layer.style, {
      left: img.offsetLeft + 'px',
      top: img.offsetTop + 'px',
      width: img.clientWidth + 'px',
      height: img.clientHeight + 'px',
    });

    for (const it of data.items || []) {
      const [a, b, c, d] = it.box,
        W = ((d - b) * img.clientWidth) / 1000,
        H = ((c - a) * img.clientHeight) / 1000;
      const box = el('div', 'tr-box'),
        line = el('span', '', it.zh);
      Object.assign(box.style, {
        left: b / 10 + '%',
        top: a / 10 + '%',
        width: W + 'px',
        height: H + 'px',
      });
      let light = true;
      try {
        const patch = replaceInk(img, it);
        light = patch.light;
        box.append(patch.canvas);
      } catch {}
      line.style.color = light ? '#141414' : 'white';
      line.style.setProperty('--edge', light ? 'white' : '#161616');
      if (H > 1.45 * W) line.style.writingMode = 'vertical-rl';
      box.append(line);
      layer.append(box);
      const size = Math.min(26, Math.max(11, Math.floor(Math.sqrt((W * H) / Math.max(1, it.zh.length)))));
      let f = size;
      do {
        line.style.fontSize = f + 'px';
        if (line.scrollWidth <= line.clientWidth + 1 && line.scrollHeight <= line.clientHeight + 1) break;
      } while (--f >= 11);
      // Expand only the lettering of unusually small or long captions.
      if (f < 11) {
        const width = Math.min(img.clientWidth, Math.max(W, line.scrollWidth));
        const height = Math.min(img.clientHeight, Math.max(H, line.scrollHeight));
        line.style.width = width + 'px';
        line.style.height = height + 'px';
        line.style.left =
          Math.max(
            (-img.clientWidth * b) / 1000,
            Math.min((W - width) / 2, img.clientWidth * (1 - b / 1000) - width),
          ) + 'px';
        line.style.top =
          Math.max(
            (-img.clientHeight * a) / 1000,
            Math.min((H - height) / 2, img.clientHeight * (1 - a / 1000) - height),
          ) + 'px';
      }
    }
  }
  function chapterIndex() {
    const work = typeof readerWork === 'undefined' ? null : readerWork;
    if (!work) return 0;
    if (work.renderBook) return work.renderIndex || 0;
    const choices =
      work.mdChapterChoices || work.yyChoices || work.baoManga?.chapters || work.dongManga?.chapters;
    if (choices) {
      const current = choices.findIndex((chapter) => String(chapter.id) === String(work.chapterId));
      return Math.max(0, current);
    }
    return Number(work.chapter || 0);
  }
  async function chapterTranslationPages(index) {
    const work = typeof readerWork === 'undefined' ? null : readerWork;
    if (!work) return [];
    if (work.renderBook) {
      const chapter = work.renderBook.chapters[index];
      if (!chapter) return [];
      const count = chapter.pages?.length || chapter.page_count || 0;
      const data = await api(
        '/api/render-queue/' +
          work.renderBook.id +
          '/book/' +
          index +
          '?' +
          new URLSearchParams({ id: chapter.id, count }),
      );
      return data.pages.map((page) => page.src).filter(Boolean);
    }
    const current = index === chapterIndex();
    const choices =
      work.mdChapterChoices || work.yyChoices || work.baoManga?.chapters || work.dongManga?.chapters;
    const chapter = choices?.[index];
    if (choices && !chapter) return [];
    let id = chapter?.id ?? work.chapterId;
    let pageCount = current ? work.pages : Number(chapter?.pages || 0);
    if (work.baoPreview) {
      const slug = chapter?.slug || work.baoChapterSlug;
      if (!pageCount) pageCount = (await api('/api/bao/chapter/' + slug + '/' + id)).pages;
      return Array.from(
        { length: pageCount },
        (_, page) => '/api/bao/page/' + slug + '/' + id + '/' + page,
      );
    }
    if (work.dongPreview) {
      if (!pageCount) pageCount = (await api('/api/dong/chapter/' + work.dongManga.id + '/' + id)).pages;
      return Array.from(
        { length: pageCount },
        (_, page) => '/api/dong/page/' + work.dongManga.id + '/' + id + '/' + page,
      );
    }
    if (work.yyPreview) {
      if (!pageCount) pageCount = (await api('/api/yy/chapter/' + id)).pages;
      return Array.from({ length: pageCount }, (_, page) => '/api/yy/chapter/' + id + '/page/' + page);
    }
    if (work.mdPreview) {
      if (!pageCount) pageCount = (await api('/api/mangadex/chapter/' + id)).pages;
      return Array.from(
        { length: pageCount },
        (_, page) => '/api/mangadex/chapter/' + id + '/page/' + page,
      );
    }
    if (work.jmPreview) {
      if (!pageCount) pageCount = (await api('/api/jm-preview/' + work.id + '/chapter/' + index)).pages;
      return Array.from(
        { length: pageCount },
        (_, page) => '/api/jm-preview/' + work.id + '/' + index + '/' + page,
      );
    }
    return [];
  }
  async function warmChapter(index, run) {
    const sources = await chapterTranslationPages(index).catch(() => []);
    for (const src of sources) {
      if (run !== warmRun || !mode || !reader.open) return;
      if (cache.has(src) || failed.has(src)) continue;
      if (pending.has(src)) continue;
      await requestPage(src, epoch);
    }
  }
  function warmReadingChapters() {
    const run = ++warmRun,
      current = chapterIndex();
    warmChapter(current, run).then(() => {
      if (run === warmRun && current + 1 < (window.readerChapters?.().length || current + 1))
        warmChapter(current + 1, run);
    });
  }
  function sync() {
    button.textContent = !mode ? 'AI 翻译' : pending.size ? '翻译中…' : '即时翻译';
    button.setAttribute('aria-pressed', String(!!mode));
  }
  function schedule(ms = 100) {
    clearTimeout(timer);
    if (mode) timer = setTimeout(run, ms);
  }
  function run() {
    if (!mode || !reader.open || document.hidden) return;
    const imgs = [...pages.querySelectorAll('.tr-page-wrap>img')],
      center = innerHeight / 2;
    const visible = imgs.filter((img) => {
      const r = img.getBoundingClientRect();
      return r.bottom > 0 && r.top < innerHeight && r.height > 0;
    });
    visible.sort(
      (a, b) =>
        Math.abs(a.getBoundingClientRect().y + a.height / 2 - center) -
        Math.abs(b.getBoundingClientRect().y + b.height / 2 - center),
    );
    if (!visible.length) return;
    for (const img of imgs) {
      const layer = img.nextElementSibling;
      if (
        layer?.dataset.key &&
        !visible.includes(img) &&
        Math.abs(img.getBoundingClientRect().top) > 3 * innerHeight
      ) {
        layer.replaceChildren();
        delete layer.dataset.key;
      }
    }
    const targets = [...visible],
      n = imgs.indexOf(visible[0]);
    if (performance.now() - quiet > 600)
      for (let i = 1; i <= 2; i++) {
        const img = imgs[n + dir * i];
        if (img && !targets.includes(img)) targets.push(img);
      }
    for (const img of targets) {
      const src = srcOf(img);
      if (!src?.startsWith('/api/') || !img.complete || !img.naturalWidth) continue;
      if (cache.has(src)) {
        draw(img, cache.get(src));
        continue;
      }
      if (failed.has(src) || pending.has(src) || pending.size >= 2) continue;
      if (!visible.includes(img) && pending.size) continue;
      requestPage(src, epoch);
    }
    if (
      reader.classList.contains('paged') &&
      mode === 'live' &&
      performance.now() - quiet > 600 &&
      !pending.size
    ) {
      const img = visible[0],
        i = Number(img.dataset.page),
        base = srcOf(img);
      if (img.complete && cache.has(base) && base?.endsWith('/' + i)) {
        for (let j = i + 1; j <= i + 2 && j < readerWork.pages; j++) {
          const src = readerWork.renderPages?.[j]?.src || base.replace(/\/\d+$/, '/' + j);
          if (!cache.has(src) && !failed.has(src)) {
            requestPage(src, epoch);
            break;
          }
        }
      }
    }
    if (performance.now() - quiet <= 600) schedule(620);
  }
  async function requestPage(src, rev) {
    pending.add(src);
    sync();
    try {
      const d = await api('/api/translate-page', {
        method: 'POST',
        body: JSON.stringify({ src, live: mode === 'live' }),
      });
      if (epoch === rev) {
        cache.set(src, d);
        if (cache.size > 60) cache.delete(cache.keys().next().value);
      }
    } catch (e) {
      if (epoch === rev) {
        failed.add(src);
        notice(e.message);
      }
    } finally {
      pending.delete(src);
      sync();
      schedule(Math.max(0, 180 - (performance.now() - quiet)));
    }
  }
  function set(value, immediate = false) {
    epoch++;
    mode = value;
    cache.clear();
    failed.clear();
    pages.querySelectorAll('.tr-layer').forEach((l) => {
      l.replaceChildren();
      delete l.dataset.key;
    });
    sync();
    if (immediate) {
      run();
      warmReadingChapters();
    } else schedule(100);
  }
  button.onclick = () => {
    if (mode) {
      set('');
      return;
    }
    set('live', true);
  };
  reader.addEventListener('close', () => {
    warmRun++;
    set('');
  });
  reader.addEventListener('chapterchange', () => {
    if (mode) warmReadingChapters();
  });
  reader.addEventListener(
    'scroll',
    () => {
      dir = reader.scrollTop < last ? -1 : 1;
      last = reader.scrollTop;
      quiet = performance.now();
      schedule(180);
    },
    { passive: true },
  );
  window.addEventListener('resize', () => schedule());
  document.addEventListener('visibilitychange', () => schedule());
  new MutationObserver(() => {
    for (const img of pages.querySelectorAll(':scope > img')) {
      const wrap = el('div', 'tr-page-wrap');
      wrap.dataset.page = img.dataset.page;
      img.replaceWith(wrap);
      wrap.append(img, el('div', 'tr-layer'));
      img.addEventListener('load', () => schedule());
    }
    quiet = performance.now();
    schedule(150);
  }).observe(pages, { childList: true });
  sync();
})();
