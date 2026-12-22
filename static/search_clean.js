(() => {
  let lastQuery = '';
  let lastItems = [];
  let lastSites = [];
  let selectedSite = document.getElementById('globalSearchScope')?.value || 'all';
  let sortBy = 'grok';
  let multiOnly = false;

  function openInReader(it) {
    try {
      if (typeof homeAdapters === 'undefined') return false;
      const cands = [{ id: it.source, work_id: it.work_id || it.id }, ...(it.sources || [])];
      for (const c of cands) {
        if (c.id && c.id !== 'vector' && homeAdapters[c.id] && c.work_id) {
          const dlg = document.getElementById('wcDialog');
          if (dlg && dlg.open) dlg.close();
          homeAdapters[c.id].preview({
            id: c.work_id,
            slug: c.slug || it.slug || '',
            url: c.url || it.url || '',
            authorId: it.authorId || '',
            title: it.title,
            author: it.author || '',
            thumb: it.thumb || it.cover || '',
            source: c.id,
            tags: it.tags || [],
          });
          return true;
        }
      }
    } catch (e) {
      console.warn('[read]', e);
    }
    return false;
  }

  let searchGen = 0,
    sitePageNum = 1,
    sitePageMore = false,
    sitePageItems = null,
    sitePageSite = '';

  function renderPager() {
    const g = document.getElementById('results');
    if (!g) return;
    let pager = document.getElementById('gsPager');
    if (!pager) {
      pager = document.createElement('div');
      pager.id = 'gsPager';
      pager.style.cssText =
        'display:flex;align-items:center;justify-content:center;gap:12px;margin:22px auto 8px;padding:10px';
      g.after(pager);
    }
    if (selectedSite === 'all' || !sitePageItems) {
      pager.hidden = true;
      return;
    }
    pager.hidden = false;
    pager.replaceChildren();
    const prev = document.createElement('button');
    prev.type = 'button';
    prev.className = 'quiet';
    prev.textContent = '← 上一页';
    prev.disabled = sitePageNum <= 1;
    prev.onclick = () => loadSitePage(selectedSite, sitePageNum - 1);
    const info = document.createElement('span');
    info.className = 'muted';
    info.style.fontSize = '13px';
    info.textContent = '第 ' + sitePageNum + ' 页 · 本页 ' + sitePageItems.length + ' 条';
    const next = document.createElement('button');
    next.type = 'button';
    next.textContent = '下一页 →';
    next.disabled = !sitePageMore;
    next.onclick = () => loadSitePage(selectedSite, sitePageNum + 1);
    pager.append(prev, info, next);
  }

  async function loadSitePage(sid, page) {
    const g = document.getElementById('results');
    if (!g || !lastQuery) return;
    const gen = ++searchGen;
    selectedSite = sid;
    sitePageSite = sid;
    sitePageNum = Math.max(1, page || 1);
    sitePageItems = [];
    renderGrokResults(true);
    g.innerHTML = '<div class="empty">正在加载第 ' + sitePageNum + ' 页…</div>';
    try {
      const r18 = typeof r18Mode !== 'undefined' && r18Mode && window.__canR18 !== false ? '1' : '0';
      const mode = document.getElementById('gsModeSel')?.value || 'all';
      const d = await api(
        '/api/search/site-page?' +
          new URLSearchParams({ site: sid, q: lastQuery, mode, page: String(sitePageNum), r18 }),
      );
      if (gen !== searchGen) return;
      sitePageItems = d.items || [];
      sitePageMore = !!d.more;
      renderGrokResults(true);
      window.scrollTo({ top: 0, behavior: 'smooth' });
    } catch (e) {
      g.innerHTML = '<div class="empty">加载失败：' + (e.message || '请重试') + '</div>';
    }
  }

  function renderGrokResults(useSitePage) {
    const g = document.getElementById('results');
    const bar = document.getElementById('gsFilterBar');
    if (!g || !bar) return;

    // Render site filter pills
    const pills = bar.querySelector('.gs-pills');
    pills.replaceChildren();
    const addPill = (id, label) => {
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'gs-pill';
      b.setAttribute('aria-pressed', String(selectedSite === id));
      b.textContent = label;
      b.onclick = () => {
        if (id === 'all') {
          selectedSite = 'all';
          sitePageItems = null;
          renderGrokResults(false);
        } else {
          loadSitePage(id, 1);
        }
      };
      pills.append(b);
    };
    addPill('all', '全部站点 (' + lastItems.length + ')');
    for (const s of lastSites) {
      addPill(s.id, s.name + ' (' + s.count + ')');
    }

    let shown;
    if (selectedSite !== 'all' && Array.isArray(sitePageItems)) {
      shown = sitePageItems;
    } else {
      shown = lastItems.filter((it) => {
        if (selectedSite !== 'all' && !(it.sources || []).some((s) => s.id === selectedSite)) return false;
        if (multiOnly && (it.source_count || 1) < 2) return false;
        return true;
      });
    }

    // Client-side re-sort if user changed sort
    if (sortBy === 'relevance') shown = [...shown].sort((a, b) => b.rel_score - a.rel_score);
    else if (sortBy === 'personal') shown = [...shown].sort((a, b) => b.personal_score - a.personal_score);
    else if (sortBy === 'consensus')
      shown = [...shown].sort((a, b) => b.source_count - a.source_count || b.grok_score - a.grok_score);

    g.replaceChildren();
    if (!shown.length) {
      g.innerHTML = '<div class="empty">当前筛选条件下暂无匹配结果，试试切换「全部站点」。</div>';
      return;
    }

    for (const it of shown) {
      const card = document.createElement('article');
      card.className = 'card';
      if (it.thumb) {
        const im = document.createElement('img');
        im.className = 'cover';
        im.loading = 'lazy';
        im.src = it.thumb;
        im.alt = it.title;
        im.onclick = () => {
          if (!openInReader(it) && typeof notice === 'function')
            notice('该条目来自本地索引，请筛选具体站点阅读');
        };
        card.append(im);
      }
      const body = document.createElement('div');
      body.className = 'card-body';
      const t = document.createElement('div');
      t.className = 'title';
      t.textContent = it.title;
      const a = document.createElement('div');
      a.className = 'author';
      a.textContent = it.author || it.source_name;
      if (it.author) {
        a.dataset.author = it.author;
        a.dataset.source = it.source || '';
        if (it.authorId) a.dataset.authorId = it.authorId;
      }
      const badges = document.createElement('div');
      badges.className = 'gs-badges';
      const bScore = document.createElement('span');
      bScore.className = 'gs-badge score';
      bScore.textContent = '匹配 ' + it.grok_score + '%';
      const srcText = it.source_count > 1 ? it.source_name + ' +' + (it.source_count - 1) : it.source_name;
      const bSrc = document.createElement('span');
      bSrc.className = 'gs-badge';
      bSrc.textContent = srcText;
      if (it.chapters_count > 0) {
        const bCh = document.createElement('span');
        bCh.className = 'gs-badge';
        bCh.textContent = it.chapters_count + ' 话';
        badges.append(bCh);
      }
      if (it.bgm_rating > 0) {
        const bBgm = document.createElement('span');
        bBgm.className = 'gs-badge score';
        bBgm.textContent = 'BGM ' + it.bgm_rating.toFixed(1);
        badges.append(bBgm);
      }
      badges.append(bScore, bSrc);

      const acts = document.createElement('div');
      acts.className = 'gs-acts';
      const readBtn = document.createElement('button');
      readBtn.type = 'button';
      readBtn.textContent = '立即阅读';
      readBtn.onclick = () => {
        if (!openInReader(it) && typeof notice === 'function')
          notice('该条目来自本地索引，请筛选具体站点阅读');
      };
      const favBtn = document.createElement('button');
      favBtn.type = 'button';
      favBtn.className = 'home-favorite quiet';
      if (typeof bindWorkFavorite === 'function') {
        bindWorkFavorite(favBtn, {
          id: it.id,
          source: it.source,
          title: it.title,
          author: it.author || '',
          thumb: it.thumb || '',
          tags: it.tags || [],
        });
      } else {
        favBtn.textContent = '收藏';
      }
      const detBtn = document.createElement('button');
      detBtn.type = 'button';
      detBtn.className = 'quiet';
      detBtn.textContent = '详情';
      detBtn.onclick = () => {
        if (typeof window.openWorkDetail === 'function')
          window.openWorkDetail({
            title: it.title,
            author: it.author,
            cover: it.thumb,
            source: it.source,
            work_id: it.id,
            tags: it.tags,
          });
      };
      const favRow = document.createElement('div');
      favRow.className = 'ai-fav-row';
      favRow.append(favBtn);
      acts.append(readBtn, detBtn);
      body.append(t, a, badges, acts, favRow);
      card.append(body);
      g.append(card);
    }
    renderPager();
  }

  async function runGrokSearch(q) {
    const query = String(q || '').trim();
    const g = document.getElementById('results');
    const bar = document.getElementById('gsFilterBar');
    if (!query || !g) return;
    const gen = ++searchGen;
    lastQuery = query;
    sitePageItems = null;
    sitePageNum = 1;
    selectedSite = document.getElementById('globalSearchScope')?.value || 'all';
    if (selectedSite !== 'all') {
      if (bar) bar.hidden = false;
      loadSitePage(selectedSite, 1);
      return;
    }
    g.innerHTML = '<div class="empty">正在搜索全站…</div>';
    if (bar) bar.hidden = true;
    try {
      const r18 = typeof r18Mode !== 'undefined' && r18Mode && window.__canR18 !== false;
      const d = await api('/api/search/grok', {
        method: 'POST',
        body: JSON.stringify({
          q: query,
          mode: document.getElementById('gsModeSel')?.value || 'all',
          r18,
          sort: sortBy,
        }),
      });
      if (gen !== searchGen) return;
      lastItems = d.items || [];
      lastSites = d.sites || [];
      if (bar) {
        bar.hidden = false;
        let ib = document.getElementById('gsIntentBar');
        if (!ib) {
          ib = document.createElement('div');
          ib.id = 'gsIntentBar';
          ib.style.cssText =
            'font-size:12px;color:#93c5fd;margin:4px 0 8px;display:flex;gap:6px;flex-wrap:wrap;align-items:center';
          bar.after(ib);
        }
        const lbls = d.intent?.labels || [];
        ib.innerHTML = lbls.length
          ? '<span style="opacity:.7">意图识别：</span>' +
            lbls.map((l) => '<span class="gs-badge">' + l + '</span>').join('')
          : '';
      }
      renderGrokResults();
    } catch (e) {
      g.innerHTML = '<div class="empty">搜索失败：' + (e.message || '请重试') + '</div>';
    }
  }

  function setupStandaloneGlobalSearch() {
    const tab = document.getElementById('searchTab');
    if (tab) tab.hidden = false;

    const view = document.getElementById('searchView');
    const gForm = document.getElementById('globalSearchForm');
    const irBtn = document.getElementById('irOpenBtn');
    const hist = document.getElementById('historyPanel');
    if (!view || !gForm || view.dataset.scMoved) return;
    view.dataset.scMoved = '1';

    const heading = view.querySelector(':scope > .heading');
    if (heading) heading.after(gForm);
    else view.prepend(gForm);
    if (!document.getElementById('gsModeSel')) {
      const ms = document.createElement('select');
      ms.id = 'gsModeSel';
      ms.setAttribute('aria-label', '搜索条件');
      ms.style.cssText =
        'padding:10px 12px;border-radius:10px;border:1px solid rgba(255,255,255,.14);background:rgba(0,0,0,.32);color:var(--text,#fff);font-size:13.5px';
      ms.innerHTML =
        '<option value="all">全部分类</option><option value="title">作品名</option><option value="author">作者 / 画师</option><option value="tag">标签</option><option value="id">ID / 车号 / 番号</option>';
      const scope = document.getElementById('globalSearchScope');
      if (scope) scope.after(ms);
      else gForm.prepend(ms);
    }
    if (irBtn) gForm.append(irBtn);

    // Create user Filter & Sort Bar
    const bar = document.createElement('div');
    bar.id = 'gsFilterBar';
    bar.className = 'gs-filter-bar';
    bar.hidden = true;
    bar.innerHTML = `
   <div class="gs-pills"></div>
   <div class="gs-controls">
    <select id="gsSortSel" aria-label="排序方式">
     <option value="grok">综合排序</option>
     <option value="relevance">标题相关度</option>
     <option value="personal">个人兴趣优先</option>
     <option value="consensus">跨站热度优先</option>
    </select>
    <label><input type="checkbox" id="gsMultiOnly"> 只看多源作品</label>
   </div>`;
    if (hist) hist.after(bar);
    else gForm.after(bar);

    bar.querySelector('#gsSortSel').addEventListener('change', (e) => {
      sortBy = e.target.value;
      renderGrokResults();
    });
    bar.querySelector('#gsMultiOnly').addEventListener('change', (e) => {
      multiOnly = e.target.checked;
      renderGrokResults();
    });

    // Clear legacy app.js onsubmit handler and replace with unified Grok search
    gForm.onsubmit = null;
    gForm.addEventListener(
      'submit',
      (e) => {
        e.preventDefault();
        e.stopImmediatePropagation();
        const home = document.getElementById('homeView');
        if (home) home.hidden = true;
        view.hidden = false;
        const q = (document.getElementById('globalQuery')?.value || '').trim();
        if (q) runGrokSearch(q);
      },
      true,
    );

    if (hist) {
      hist.addEventListener(
        'click',
        (e) => {
          const row = e.target.closest('.history-row');
          if (!row) return;
          const btn = e.target.closest('button');
          if (!btn || btn.textContent.trim() === '删除') return;
          e.preventDefault();
          e.stopImmediatePropagation();
          const q = btn.textContent.trim();
          const gq = document.getElementById('globalQuery');
          if (gq) gq.value = q;
          runGrokSearch(q);
        },
        true,
      );
    }
  }

  setTimeout(setupStandaloneGlobalSearch, 50);
})();

// Keep .brand (R漫 site icon + 5-click R18 toggle) visible on the left of the nav row
(function keepBrandVisible() {
  const brand = document.querySelector('.rman-search-row .brand');
  const navRow = document.querySelector('.rman-nav-row');
  if (brand && navRow && !navRow.contains(brand)) {
    brand.style.marginRight = '14px';
    brand.style.flexShrink = '0';
    navRow.prepend(brand);
  }
})();
