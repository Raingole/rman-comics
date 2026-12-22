(() => {
  'use strict';
  const doc = document;
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  const easing = 'cubic-bezier(.22,1,.36,1)';
  let state = null,
    serial = 0;
  const eligible = (e) =>
    e.target instanceof HTMLSelectElement &&
    !e.target.disabled &&
    !e.target.multiple &&
    e.target.size <= 1 &&
    !e.target.classList.contains('chip-select');
  const disabled = (o) => o.disabled || o.parentElement?.matches('optgroup:disabled');
  function animate(el, frames, ms, delay = 0) {
    if (reduced.matches || !el.animate) return null;
    return el.animate(frames, { duration: ms, delay, fill: 'backwards', easing });
  }
  function close(focus = false, instant = false) {
    const s = state;
    if (!s) return;
    state = null;
    const { box, select } = s;
    s.events.abort();
    s.observer.disconnect();
    select.removeAttribute('data-rm-open');
    for (const [name, value] of s.attrs)
      value == null ? select.removeAttribute(name) : select.setAttribute(name, value);
    if (focus && select.isConnected) select.focus({ preventScroll: true });
    box.inert = true;
    box.style.pointerEvents = 'none';
    const from = getComputedStyle(box);
    const start = { opacity: from.opacity, transform: from.transform };
    box.getAnimations().forEach((a) => a.cancel());
    const a = instant
      ? null
      : animate(box, [start, { opacity: 0, transform: 'translateY(' + s.offset + 'px) scale(.96)' }], 195);
    if (a)
      a.finished.then(
        () => box.remove(),
        () => box.remove(),
      );
    else box.remove();
  }
  function place(s) {
    const { select, box } = s,
      r = select.getBoundingClientRect();
    if (!r.width || r.bottom < 0 || r.top > innerHeight) {
      close(false, true);
      return;
    }
    const below = innerHeight - r.bottom - 14,
      above = r.top - 14;
    const up = below < Math.min(285, box.scrollHeight + 2) && above > below;
    s.offset = up ? 10 : -10;
    const css = box.style;
    css.minWidth = Math.min(innerWidth - 16, Math.max(164, r.width)) + 'px';
    css.maxHeight = Math.max(60, Math.min(380, up ? above : below)) + 'px';
    css.left = Math.max(8, Math.min(innerWidth - box.offsetWidth - 8, r.left)) + 'px';
    css.top = Math.max(8, up ? r.top - box.offsetHeight - 6 : r.bottom + 6) + 'px';
    css.transformOrigin = up ? 'center bottom' : 'center top';
  }
  function highlight(s, index, scroll = true) {
    const row = s.rows[index];
    if (!row) return;
    s.rows[s.hot]?.removeAttribute('data-hot');
    row.setAttribute('data-hot', '');
    s.hot = index;
    s.box.setAttribute('aria-activedescendant', row.id);
    if (!scroll) return;
    const y = row.offsetTop,
      b = s.box;
    if (y < b.scrollTop + 4) b.scrollTop = y - 4;
    else if (y + row.offsetHeight > b.scrollTop + b.clientHeight - 4)
      b.scrollTop = y + row.offsetHeight - b.clientHeight + 4;
  }
  function choose(s, i) {
    if (state !== s) return;
    const el = s.select,
      opt = el.options[i];
    if (!opt || disabled(opt)) return;
    const changed = el.selectedIndex !== i;
    close(true);
    if (!changed) return;
    el.selectedIndex = i;
    for (const name of ['input', 'change']) el.dispatchEvent(new Event(name, { bubbles: true }));
  }
  function key(s, e) {
    const ids = s.ids;
    const idx = ids.indexOf(s.hot);
    let k = idx;
    switch (e.key) {
      case 'Escape':
        close(true);
        break;
      case 'Tab':
        close(true);
        return;
      case 'Enter':
      case ' ':
        choose(s, s.hot);
        break;
      case 'Home':
        k = 0;
        break;
      case 'End':
        k = ids.length - 1;
        break;
      case 'ArrowDown':
        k++;
        break;
      case 'ArrowUp':
        k--;
        break;
      case 'PageDown':
        k += 7;
        break;
      case 'PageUp':
        k -= 7;
        break;
      default:
        if (e.key.length !== 1 || e.metaKey || e.altKey || e.ctrlKey) return;
        const now = performance.now();
        s.search = (now - s.last < 700 ? s.search : '') + e.key.toLowerCase();
        s.last = now;
        k = ids.findIndex((i) => s.select.options[i].label.toLowerCase().startsWith(s.search));
        if (k < 0) k = idx;
    }
    e.preventDefault();
    e.stopPropagation();
    if (s === state && ids.length) highlight(s, ids[Math.max(0, Math.min(ids.length - 1, k))]);
  }
  function open(select) {
    if (state?.select === select) {
      close(true);
      return;
    }
    close(false, true);
    const box = doc.createElement('div');
    box.className = 'rm-listbox';
    box.id = 'rm-pick-' + ++serial;
    box.tabIndex = -1;
    box.setAttribute('role', 'listbox');
    box.setAttribute('aria-label', select.getAttribute('aria-label') || select.title || '选择选项');
    const rows = [],
      ids = [];
    let group;
    for (const o of select.options) {
      if (o.hidden || o.parentElement.hidden) continue;
      if (o.parentElement.tagName === 'OPTGROUP' && group !== o.parentElement) {
        group = o.parentElement;
        const h = doc.createElement('div');
        h.textContent = group.label;
        h.className = 'rm-optgroup';
        box.append(h);
      }
      const row = doc.createElement('div'),
        i = o.index;
      row.className = 'rm-choice';
      row.dataset.index = i;
      row.id = box.id + '-' + i;
      row.textContent = o.label;
      row.setAttribute('role', 'option');
      row.setAttribute('aria-selected', String(o.selected));
      if (disabled(o)) row.setAttribute('aria-disabled', 'true');
      else ids.push(i);
      rows[i] = row;
      box.append(row);
    }
    if (!box.childElementCount) return;
    const parent = select.closest('dialog[open]') || doc.body;
    if (box.showPopover) box.popover = 'manual';
    parent.append(box);
    if (box.showPopover)
      try {
        box.showPopover();
      } catch {
        box.removeAttribute('popover');
      }
    const events = new AbortController();
    const observer = new MutationObserver(() => {
      if (state?.box === box) close(false, true);
    });
    const attrs = ['aria-expanded', 'aria-controls'].map((n) => [n, select.getAttribute(n)]);
    const s = (state = { select, box, rows, ids, hot: -1, events, observer, attrs, search: '', last: 0 });
    select.setAttribute('data-rm-open', '');
    select.setAttribute('aria-expanded', 'true');
    select.setAttribute('aria-controls', box.id);
    place(s);
    if (s !== state) return;
    highlight(s, ids.includes(select.selectedIndex) ? select.selectedIndex : ids[0]);
    box.focus({ preventScroll: true });
    animate(
      box,
      [
        {
          opacity: 0,
          transform: 'translateY(' + s.offset + 'px) scale(.94)',
          clipPath: s.offset < 0 ? 'inset(0 0 68% 0 round 12px)' : 'inset(68% 0 0 0 round 12px)',
        },
        { opacity: 1, transform: 'none', clipPath: 'inset(0 round 12px)' },
      ],
      365,
    );
    const near = rows.filter(
      (r) =>
        r.offsetTop + r.offsetHeight >= box.scrollTop && r.offsetTop < box.scrollTop + box.clientHeight,
    );
    if (s.offset > 0) near.reverse();
    near.forEach((r, i) =>
      animate(
        r,
        [
          { opacity: 0, transform: 'translateY(' + s.offset * 0.7 + 'px)' },
          { opacity: 1, transform: 'none' },
        ],
        260,
        35 + i * 16,
      ),
    );
    const on = (target, name, fn, capture = false) =>
      target.addEventListener(name, fn, { capture, signal: events.signal });
    on(box, 'keydown', (e) => {
      e.stopPropagation();
      key(s, e);
    });
    on(box, 'pointermove', (e) => {
      if (e.pointerType === 'touch') return;
      const r = e.target.closest('.rm-choice:not([aria-disabled])');
      if (r && +r.dataset.index !== s.hot) highlight(s, +r.dataset.index, false);
    });
    on(box, 'click', (e) => {
      e.stopPropagation();
      const r = e.target.closest('.rm-choice');
      if (r) choose(s, +r.dataset.index);
    });
    on(
      doc,
      'pointerdown',
      (e) => {
        if (!box.contains(e.target) && e.target !== select) close();
      },
      true,
    );
    on(
      doc,
      'focusin',
      (e) => {
        if (!box.contains(e.target) && e.target !== select) close();
      },
      true,
    );
    on(win, 'resize', () => place(s));
    on(
      doc,
      'scroll',
      (e) => {
        if (e.target !== box && !box.contains(e.target)) place(s);
      },
      true,
    );
    if (parent !== doc.body) on(parent, 'close', () => close(false, true));
    observer.observe(select, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['disabled', 'hidden'],
    });
  }
  const win = window;
  doc.addEventListener(
    'mousedown',
    (e) => {
      if (e.button === 0 && eligible(e)) e.preventDefault();
    },
    true,
  );
  doc.addEventListener(
    'click',
    (e) => {
      if (!eligible(e) || e.button !== 0) return;
      e.preventDefault();
      open(e.target);
    },
    true,
  );
  doc.addEventListener(
    'keydown',
    (e) => {
      if (!eligible(e) || !['Enter', ' ', 'ArrowDown', 'ArrowUp', 'F4'].includes(e.key)) return;
      e.preventDefault();
      open(e.target);
    },
    true,
  );
  doc.documentElement.classList.add('rm-pickers');
})();
