(function () {
  const SITE_PREFIXES =
    /^(Pixiv|JMComic|MangaDex|Danbooru|Safebooru|Yande\.re|Komiic|Lezhin US|Lezhin|DM5|动漫啦|包子漫画|YY漫画)\s*[·•]\s*/i;
  const IGNORED_NAMES = new Set([
    '',
    '未知',
    '未知作者',
    'JMComic',
    'Pixiv',
    'MangaDex',
    'Komiic',
    'Danbooru',
    'Safebooru',
    'Yande.re',
    'Lezhin',
    'Lezhin US',
    'DM5',
    '动漫啦',
    '包子漫画',
    'YY漫画',
    '本地索引',
  ]);

  async function openUniversalAuthor(opts) {
    const name = String(opts?.name || '').trim();
    const source = String(opts?.source || '').toLowerCase();
    let authorId = String(opts?.authorId || '').trim();
    if (!name && !authorId) return;

    const dlg = document.getElementById('wcDialog');
    if (dlg && dlg.open) dlg.close();

    if ((source === 'pixiv' || /^\d+$/.test(authorId)) && typeof window.openAuthorPage === 'function') {
      if (/^\d+$/.test(authorId)) {
        window.openAuthorPage(authorId, 'home');
        return;
      }
      if (name) {
        try {
          if (typeof window.notice === 'function') window.notice('正在打开 Pixiv 作者主页: ' + name + ' …');
          const r = await fetch(
            '/api/search?' + new URLSearchParams({ tab: 'author', mode: 'author', q: name, page: '1' }),
          );
          const d = await r.json();
          const authors = d.authors || [];
          const exact =
            authors.find((a) => String(a.name || '').toLowerCase() === name.toLowerCase()) || authors[0];
          if (exact && exact.id) {
            window.openAuthorPage(String(exact.id), 'home');
            return;
          }
        } catch (e) {
          console.warn('[author_click] pixiv lookup failed', e);
        }
      }
    }

    const searchTab = document.getElementById('searchTab');
    if (searchTab) searchTab.click();
    setTimeout(() => {
      const inp = document.getElementById('globalQuery');
      const scope = document.getElementById('globalSearchScope');
      const modeSel = document.getElementById('gsModeSel');
      const form = document.getElementById('globalSearchForm');
      if (scope) scope.value = 'all';
      if (modeSel) modeSel.value = 'author';
      if (inp) inp.value = name;
      if (form) form.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    }, 60);
  }
  window.openUniversalAuthor = openUniversalAuthor;

  function enhanceAuthorEl(el) {
    if (!el || el.dataset.acDone === '1') return;
    if (el.querySelector('button.author-link')) return;
    const rawText = (el.textContent || '').trim();
    if (!rawText) return;

    let source = (el.dataset.source || '').toLowerCase();
    let authorId = (el.dataset.authorId || '').trim();

    const uidMatch = rawText.match(/UID\s*(\d+)/i);
    if (uidMatch && !authorId) {
      authorId = uidMatch[1];
      source = 'pixiv';
    }
    if (/^Pixiv\s*[·•]/i.test(rawText) && !source) source = 'pixiv';

    const prefixMatch = rawText.match(SITE_PREFIXES);
    const prefix = prefixMatch ? prefixMatch[0] : '';
    let body = rawText
      .replace(SITE_PREFIXES, '')
      .replace(/\s*[·•]\s*UID\s*\d+.*$/i, '')
      .trim();
    if (!body || IGNORED_NAMES.has(body)) return;

    const names = body
      .split(/\s*[,，、\/]\s*/)
      .map((s) => s.trim())
      .filter((s) => s && !IGNORED_NAMES.has(s));
    if (!names.length) return;

    el.dataset.acDone = '1';
    el.textContent = '';
    if (prefix) {
      const sp = document.createElement('span');
      sp.className = 'ac-author-sep';
      sp.textContent = prefix;
      el.append(sp);
    }
    names.forEach((nm, idx) => {
      if (idx > 0) {
        const sep = document.createElement('span');
        sep.className = 'ac-author-sep';
        sep.textContent = ', ';
        el.append(sep);
      }
      const span = document.createElement('span');
      span.className = 'ac-author-chip';
      span.textContent = nm;
      span.title =
        source === 'pixiv'
          ? '查看 Pixiv 作者主页（主页/插画/小说/收藏）: ' + nm
          : '查看作者「' + nm + '」的全部作品';
      span.onclick = (e) => {
        e.preventDefault();
        e.stopPropagation();
        openUniversalAuthor({ name: nm, source, authorId: names.length === 1 ? authorId : '' });
      };
      el.append(span);
    });
  }

  function scan() {
    document.querySelectorAll('.author, .wc-author').forEach(enhanceAuthorEl);
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', scan);
  else scan();
  let acTimer = 0;
  const obs = new MutationObserver(() => {
    clearTimeout(acTimer);
    acTimer = setTimeout(scan, 120);
  });
  obs.observe(document.body || document.documentElement, { childList: true, subtree: true });
})();
