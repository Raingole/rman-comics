(() => {
  const MAX_AUTO_RETRY = 1;

  function makeFail(img, msg, canRetry) {
    const box = document.createElement('div');
    box.className = 'rg-fail';
    box.dataset.page = img.dataset.page || '';
    const t = document.createElement('strong');
    t.textContent = (img.alt || '本页') + ' 加载失败';
    const m = document.createElement('span');
    m.textContent = msg || '图片暂时无法获取';
    box.append(t, m);
    if (canRetry) {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'quiet';
      b.textContent = '重试本页';
      b.onclick = () => {
        box.replaceWith(img);
        img.dataset.rgTries = '0';
        const s = img.dataset.rgSrc || img.getAttribute('src') || '';
        img.removeAttribute('src');
        img.src = s;
      };
      box.append(b);
    }
    return box;
  }

  async function explain(src) {
    try {
      const r = await fetch(src, { credentials: 'same-origin' });
      if (r.ok) return { ok: true };
      const d = await r.json().catch(() => ({}));
      return { ok: false, msg: d.error || '服务器返回 ' + r.status, quota: /额度/.test(d.error || '') };
    } catch (e) {
      return { ok: false, msg: '网络异常，请检查连接' };
    }
  }

  async function onError(img) {
    if (!img.isConnected || img.dataset.colorized === '1') return;
    const src = img.dataset.rgSrc || img.getAttribute('src') || '';
    if (!src.startsWith('/api/')) return;
    img.dataset.rgSrc = src;
    const tries = Number(img.dataset.rgTries || 0);
    const info = await explain(src);
    if (info.ok && tries < MAX_AUTO_RETRY) {
      img.dataset.rgTries = String(tries + 1);
      img.removeAttribute('src');
      img.src = src;
      return;
    }
    if (!img.isConnected) return;
    const box = makeFail(img, info.msg || '图片暂时无法获取', !info.quota);
    const host =
      img.parentElement && img.parentElement.classList.contains('tr-page-wrap') ? img.parentElement : img;
    host.replaceWith(box);
  }

  function bind(img) {
    if (img.dataset.rgBound) return;
    img.dataset.rgBound = '1';
    img.addEventListener('error', () => onError(img));
    if (img.complete && img.naturalWidth === 0 && img.getAttribute('src')) onError(img);
  }

  function scan() {
    const rp = document.getElementById('readerPages');
    if (!rp) return;
    rp.querySelectorAll('img').forEach(bind);
  }

  const rp = document.getElementById('readerPages');
  if (rp) {
    new MutationObserver(scan).observe(rp, { childList: true, subtree: true });
    scan();
  }

  // ---- Rank page: semantic search over the rank vector library ----
  function mountRankSemantic() {
    const view = document.getElementById('rankView');
    if (!view || document.getElementById('rvBox')) return;
    const box = document.createElement('div');
    box.id = 'rvBox';
    box.className = 'rv-box';
    box.innerHTML =
      '<input id="rvInput" placeholder="语义搜索全站榜单库：例如 主角很弱但靠智谋变强"><button type="button" id="rvGo">智能搜索</button>';
    const res = document.createElement('div');
    res.id = 'rvResults';
    res.className = 'rv-results';
    const sub = view.querySelector('.subnav') || view.firstElementChild;
    if (sub) sub.before(box, res);
    else view.prepend(box, res);
    const run = async () => {
      const q = document.getElementById('rvInput').value.trim();
      if (!q) {
        res.replaceChildren();
        return;
      }
      res.innerHTML = '<p class="muted">检索中…</p>';
      try {
        const r18 = typeof r18Mode !== 'undefined' && r18Mode && window.__canR18 !== false;
        const d = await api('/api/vector/search', {
          method: 'POST',
          body: JSON.stringify({ query: q, kind: 'plot', r18 }),
        });
        res.replaceChildren();
        if (!(d.items || []).length) {
          res.innerHTML = '<p class="muted">榜单库暂无匹配，等待下一轮收录或换个说法。</p>';
          return;
        }
        for (const it of d.items) {
          const c = document.createElement('div');
          c.className = 'rv-item';
          if (it.cover) {
            const im = document.createElement('img');
            im.loading = 'lazy';
            im.src = it.cover;
            im.alt = '';
            im.onclick = () => {
              if (typeof window.openWorkDetail === 'function')
                window.openWorkDetail({ title: it.canonical_title, author: it.author, cover: it.cover });
            };
            c.append(im);
          }
          const b = document.createElement('b');
          b.textContent = it.canonical_title;
          const s = document.createElement('small');
          s.textContent = '相似度 ' + it.similarity + '%' + (it.author ? ' · ' + it.author : '');
          c.append(b, s);
          res.append(c);
        }
      } catch (e) {
        res.innerHTML = '<p class="muted">' + (e.message || '检索失败') + '</p>';
      }
    };
    box.querySelector('#rvGo').onclick = run;
    box.querySelector('#rvInput').addEventListener('keydown', (e) => {
      if (e.key === 'Enter') run();
    });
  }
  const rt = document.getElementById('rankTab');
  if (rt) rt.addEventListener('click', () => setTimeout(mountRankSemantic, 150));
  setTimeout(mountRankSemantic, 800);
})();
