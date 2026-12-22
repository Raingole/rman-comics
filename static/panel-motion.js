(() => {
  'use strict';
  if (!Element.prototype.animate) return;
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const ease = 'cubic-bezier(.22,1,.36,1)';
  const running = new Set(),
    seen = new WeakSet(),
    origins = new WeakMap();
  const effects = new WeakMap();
  let source = null,
    sourceTime = 0,
    tabIndex = -1;
  function motion(el, frames, duration, delay = 0) {
    if (!el || reduced.matches) return;
    effects.get(el)?.cancel();
    const a = el.animate(frames, { duration, delay, easing: ease, fill: 'backwards' });
    running.add(a);
    effects.set(el, a);
    a.oncancel = a.onfinish = () => {
      running.delete(a);
      if (effects.get(el) === a) effects.delete(el);
    };
  }
  reduced.addEventListener('change', () => {
    for (const a of running) a.cancel();
    running.clear();
  });
  function enter(el, x = 0, y = 9, ms = 320, wait = 0) {
    motion(
      el,
      [
        { opacity: 0, translate: x + 'px ' + y + 'px' },
        { opacity: 1, translate: '0px 0px' },
      ],
      ms,
      wait,
    );
  }
  document.addEventListener(
    'click',
    (e) => {
      const card = e.target.closest(
        '.home-card,.card,.rec-card,.rq-item,.rh-item,.wc-rel-row,.tree-branch button,.home-heading',
      );
      source = card?.querySelector('img:not(.shelfFog)') || null;
      sourceTime = performance.now();
    },
    true,
  );
  function travel(d, el) {
    if (!el?.isConnected) return '';
    const r = el.getBoundingClientRect();
    if (!r.width || !r.height || r.bottom < 0 || r.top > innerHeight || r.right < 0 || r.left > innerWidth)
      return '';
    const target = d.getBoundingClientRect();
    if (!target.width || !target.height) return '';
    const x = r.x + r.width / 2 - target.x - target.width / 2;
    const y = r.y + r.height / 2 - target.y - target.height / 2;
    return (
      'translate(' +
      x +
      'px,' +
      y +
      'px) scale(' +
      Math.max(0.16, Math.min(0.72, r.width / target.width)) +
      ')'
    );
  }
  function align() {
    const bar = document.querySelector('#wcDialog[open] .wc-tabs');
    if (!bar) return;
    const selected = bar.querySelector('[aria-selected=true]');
    if (!selected?.offsetWidth) return;
    bar.style.setProperty('--rm-x', selected.offsetLeft + 'px');
    bar.style.setProperty('--rm-w', selected.offsetWidth + 'px');
    bar.dataset.rail = '';
  }
  const resize = window.ResizeObserver ? new ResizeObserver(align) : null;
  function tabChange(d) {
    const index = [...d.querySelectorAll('.wc-tab')].findIndex((b) => b.matches('[aria-selected=true]'));
    if (index !== tabIndex && tabIndex >= 0)
      enter(d.querySelector('#wcBody'), index > tabIndex ? 22 : -22, 0, 350);
    tabIndex = index;
    align();
  }
  function show(d) {
    if (!d.open) return;
    const again = seen.has(d);
    seen.add(d);
    const reading = d.matches('#reader,#novelReader');
    const img = performance.now() - sourceTime < 1200 ? source : null;
    source = null;
    if (d.id === 'wcDialog') {
      tabIndex = -1;
      tabChange(d);
      resize?.disconnect();
      resize?.observe(d.querySelector('.wc-tabs'));
      for (const b of d.querySelectorAll('.wc-tab')) resize?.observe(b);
    }
    if (reduced.matches) return;
    if (reading) {
      d.style.setProperty('--rm-return', 'translateX(5vw)');
      enter(d, Math.min(86, innerWidth * 0.07), 0, 420);
      return;
    }
    if (img) origins.set(d, img);
    else origins.delete(d);
    const start = travel(d, img);
    d.style.setProperty('--rm-return', start || 'translateY(14px) scale(.96)');
    motion(
      d,
      [
        { opacity: 0.03, transform: start || 'translateY(20px) scale(.95)' },
        { opacity: 1, transform: 'none' },
      ],
      again ? 350 : 460,
    );
    if (d.id === 'wcDialog') {
      const cover = d.querySelector('#wcCover');
      cover?.style.removeProperty('--rm-cover-return');
      if (start && cover?.offsetWidth) {
        const a = img.getBoundingClientRect(),
          b = cover.getBoundingClientRect(),
          r = d.getBoundingClientRect();
        // Nested transform evaluated in the dialog's original coordinate space.
        const scale = Math.max(0.16, Math.min(0.72, a.width / d.offsetWidth));
        const x = (a.left + a.width / 2 - r.left) / scale - (b.left + b.width / 2 - r.left) / scale;
        const y = (a.top + a.height / 2 - r.top) / scale - (b.top + b.height / 2 - r.top) / scale;
        motion(
          cover,
          [
            { transform: 'translate(' + x + 'px,' + y + 'px) scale(' + a.width / b.width + ')' },
            { transform: 'none' },
          ],
          again ? 350 : 460,
        );
      }
      d.querySelectorAll('.wc-head-info,.wc-tabs,.wc-body,.wc-close').forEach((n, i) =>
        enter(n, 0, 10, 300, (again ? 60 : 120) + i * 30),
      );
    }
  }
  // Refresh the return target before the native action, without delaying it.
  function returnCover(d, src) {
    const cover = d.querySelector('#wcCover');
    if (!cover) return;
    cover.style.removeProperty('--rm-cover-return');
    if (!src?.isConnected || !d.scrollHeight || !cover.offsetWidth || d.scrollTop > 0) return;
    const a = src.getBoundingClientRect(),
      b = cover.getBoundingClientRect();
    if (!a.width || a.bottom < 0 || a.top > innerHeight) return;
    const r = d.getBoundingClientRect(),
      scale = Math.max(0.16, Math.min(0.72, a.width / r.width));
    const x = r.left + r.width / 2 - b.left - b.width / 2;
    const y = r.top + r.height / 2 - b.top - b.height / 2;
    cover.style.setProperty(
      '--rm-cover-return',
      'translate(' + x + 'px,' + y + 'px) scale(' + a.width / (b.width * scale) + ')',
    );
  }
  function prepare() {
    const d = document.querySelector('#wcDialog[open]');
    if (!d || reduced.matches || effects.has(d)) return;
    returnCover(d, origins.get(d));
    d.style.setProperty('--rm-return', travel(d, origins.get(d)) || 'translateY(14px) scale(.96)');
  }
  document.addEventListener(
    'keydown',
    (e) => {
      if (e.key === 'Escape') prepare();
    },
    true,
  );
  document.addEventListener(
    'click',
    (e) => {
      if (e.target.closest('#wcClose') || e.target.id === 'wcDialog') prepare();
    },
    true,
  );
  const lists =
    '.wc-chapters,.wc-rel-list,.tree-branch>div,.rq-chapters,#mdList,#baoList,#yyList,#dongList,#rankResults,#workFavoriteGrid,.rec-grid';
  function reveal(list, children) {
    if (reduced.matches || !list.isConnected || list.closest('[hidden],dialog:not([open])')) return;
    let i = 0;
    for (const el of children) {
      if (i >= 12) break;
      if (el.nodeType !== 1 || el.matches('.reveal-pending') || seen.has(el)) continue;
      seen.add(el);
      enter(el, 0, 8, 300, Math.min(i++, 6) * 32);
    }
  }
  const observer = new MutationObserver((records) => {
    const dialogs = new Set(),
      added = new Map();
    let tabs = null,
      refresh = false;
    for (const r of records) {
      const n = r.target;
      if (r.type === 'attributes') {
        if (n.tagName === 'DIALOG') dialogs.add(n);
        else if (n.classList.contains('wc-tab')) tabs = n.closest('dialog');
        continue;
      }
      if (
        !r.addedNodes.length ||
        n.tagName === 'BODY' ||
        n.id === 'readerPages' ||
        n.classList.contains('tr-layer')
      )
        continue;
      if (n.id === 'wcBody') refresh = true;
      if (n.matches(lists)) {
        if (!added.has(n)) added.set(n, []);
        for (const el of r.addedNodes) if (added.get(n).length < 12) added.get(n).push(el);
      }
      if (n.id === 'wcBody' || n.classList.contains('wc-section')) {
        for (const el of r.addedNodes)
          if (el.nodeType === 1 && el.matches(lists)) added.set(el, el.children);
      }
    }
    for (const d of dialogs) {
      if (d.open) {
        effects.get(d)?.cancel();
        effects.delete(d);
        const cover = d.querySelector('#wcCover');
        if (cover) effects.get(cover)?.cancel();
        show(d);
      } else if (d.id === 'wcDialog') resize?.disconnect();
    }
    if (tabs?.open) tabChange(tabs);
    const body = refresh && document.querySelector('#wcDialog[open] #wcBody');
    if (body && !effects.has(body) && !body.querySelector('input:focus')) enter(body, 0, 6, 260);
    for (const [list, items] of added) reveal(list, items);
  });
  observer.observe(document.body, {
    subtree: true,
    attributes: true,
    attributeFilter: ['open', 'aria-selected'],
    childList: true,
  });
})();
