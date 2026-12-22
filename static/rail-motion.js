(() => {
  const header = document.querySelector('#app .rman-header');
  const nav = header?.querySelector('.sidebar-nav'),
    toggle = header?.querySelector('#foldNav');
  if (!nav || !toggle) return;
  const desktop = matchMedia('(min-width:901px)'),
    still = matchMedia('(prefers-reduced-motion:reduce)');
  const tools = header.querySelector('.header-tools>summary');
  const compact = () => document.body.classList.contains('compact');
  const ease = 'cubic-bezier(.22,1,.36,1)';
  const animations = new Set();
  function stop() {
    for (const a of animations) a.cancel();
    animations.clear();
    header.querySelectorAll('.rail-pulse').forEach((p) => p.remove());
  }
  function animate(el, frames, duration, delay = 0) {
    if (!el?.animate || still.matches || !desktop.matches) return;
    const a = el.animate(frames, { duration, easing: ease, delay, fill: 'backwards' });
    animations.add(a);
    a.oncancel = a.onfinish = () => animations.delete(a);
  }
  function align() {
    if (!desktop.matches || !nav.getClientRects().length) {
      nav.removeAttribute('data-animate');
      nav.removeAttribute('data-current');
      return;
    }
    const current = [...nav.querySelectorAll('button.active')].find((b) => b.offsetHeight > 0);
    if (!current) {
      nav.removeAttribute('data-current');
      return;
    }
    nav.style.setProperty('--slider-y', current.offsetTop + 'px');
    nav.style.setProperty('--slider-h', current.offsetHeight + 'px');
    nav.setAttribute('data-current', '');
    if (!nav.hasAttribute('data-animate')) {
      void nav.offsetWidth;
      nav.setAttribute('data-animate', '');
    }
  }
  function sync() {
    const name = compact() ? '展开侧栏' : '收起侧栏';
    toggle.setAttribute('aria-expanded', String(!compact()));
    toggle.setAttribute('aria-label', name);
    toggle.title = name;
    align();
  }
  // Snapshot only sidebar geometry, leaving the application's click handler intact.
  let before;
  toggle.addEventListener(
    'click',
    () => {
      if (!desktop.matches || still.matches) return;
      const elements = [header.querySelector('.brand'), nav, toggle, tools].filter(Boolean);
      before = elements.map((el) => [el, el.getBoundingClientRect()]);
      stop();
    },
    true,
  );
  toggle.addEventListener('click', () => {
    sync();
    if (!before) return;
    const after = before.map(([el, r]) => [el, r, el.getBoundingClientRect()]);
    before = null;
    for (const [el, a, b] of after) {
      const x = a.left - b.left,
        y = a.top - b.top;
      if (x || y) animate(el, [{ translate: x + 'px ' + y + 'px' }, { translate: '0px 0px' }], 420);
    }
    if (!compact()) {
      animate(header, [{ clipPath: 'inset(0 104px 0 0)' }, { clipPath: 'inset(0 0 0 0)' }], 420);
      [...nav.querySelectorAll('button:not(#extraNav) span')].forEach((el, i) =>
        animate(
          el,
          [
            { opacity: 0, transform: 'translateX(-12px)' },
            { opacity: 1, transform: 'none' },
          ],
          320,
          45 + i * 22,
        ),
      );
    } else {
      animate(header, [{ boxShadow: '104px 0 #131313' }, { boxShadow: '0px 0 #131313' }], 320);
    }
  });
  header.addEventListener('pointerdown', (e) => {
    if (!desktop.matches || still.matches || e.button !== 0) return;
    const b = e.target.closest('.sidebar-nav button,#foldNav,.header-tools>summary');
    if (!b) return;
    const r = b.getBoundingClientRect(),
      size = Math.max(r.width, r.height);
    const p = document.createElement('i');
    p.className = 'rail-pulse';
    p.setAttribute('aria-hidden', 'true');
    Object.assign(p.style, {
      width: size + 'px',
      height: size + 'px',
      left: e.clientX - r.left - size / 2 + 'px',
      top: e.clientY - r.top - size / 2 + 'px',
    });
    b.append(p);
    p.onanimationend = p.onanimationcancel = () => p.remove();
  });
  header.addEventListener('keydown', (e) => {
    if (!desktop.matches || e.key !== 'Escape' || e.defaultPrevented) return;
    if (tools?.parentElement.open) {
      tools.parentElement.open = false;
      tools.focus();
      return;
    }
    if (!compact()) toggle.click();
    toggle.focus({ preventScroll: true });
  });
  toggle.innerHTML =
    '<span aria-hidden="true" class="rail-label">收起</span><svg class="rail-symbol" viewBox="0 0 24 24" aria-hidden="true"><path d="M4 12H20M12 4V20"/></svg>';
  header.classList.add('rail-ready');
  const watch = new MutationObserver(align);
  watch.observe(nav, {
    attributes: true,
    attributeFilter: ['class', 'hidden'],
    subtree: true,
    childList: true,
  });
  watch.observe(document.getElementById('app'), { attributes: true, attributeFilter: ['hidden'] });
  if (window.ResizeObserver) new ResizeObserver(align).observe(nav);
  desktop.addEventListener('change', () => {
    stop();
    sync();
  });
  still.addEventListener('change', stop);
  sync();
})();
