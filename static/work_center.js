(() => {
  let currentWork = null;
  let currentData = null;
  let relationRequest = 0;

  function ensureDialog() {
    let dlg = document.getElementById('wcDialog');
    if (dlg) return dlg;
    dlg = document.createElement('dialog');
    dlg.id = 'wcDialog';
    dlg.setAttribute('aria-label', '统一漫画详情');
    dlg.innerHTML = `
   <div class="wc-top">
    <button type="button" class="quiet wc-close" id="wcClose">关闭</button>
    <img class="wc-cover" id="wcCover" alt="">
    <div class="wc-head-info">
     <h2 class="wc-title" id="wcTitle"></h2>
     <div class="wc-subtitle" id="wcSubtitle"></div>
     <div class="wc-meta-row" id="wcMetaRow"></div>
     <div class="wc-actions" id="wcActions"></div>
    </div>
   </div>
   <div class="wc-tabs" role="tablist">
    <button type="button" class="wc-tab" data-tab="overview" aria-selected="true">概览</button>
    <button type="button" class="wc-tab" data-tab="chapters" aria-selected="false">章节</button>
    <button type="button" class="wc-tab" data-tab="relations" aria-selected="false">关联作品</button>
    <button type="button" class="wc-tab" data-tab="meta" aria-selected="false">资料</button>
   </div>
   <div class="wc-body" id="wcBody"></div>`;
    document.body.append(dlg);
    dlg.querySelector('#wcClose').addEventListener('click', () => dlg.close());
    dlg.addEventListener('click', (e) => {
      if (e.target === dlg) dlg.close();
    });
    dlg.querySelectorAll('.wc-tab').forEach((btn) => {
      btn.addEventListener('click', () => {
        dlg.querySelectorAll('.wc-tab').forEach((b) => b.setAttribute('aria-selected', String(b === btn)));
        if (dlg.scrollTop > dlg.querySelector('.wc-top').offsetHeight)
          dlg.scrollTop = dlg.querySelector('.wc-top').offsetHeight;
        renderTab(btn.dataset.tab);
      });
    });
    return dlg;
  }

  function quickSiteSearch(title) {
    const dlg = document.getElementById('wcDialog');
    if (dlg && dlg.open) dlg.close();
    const tab = document.getElementById('searchTab');
    if (tab) tab.click();
    const gq = document.getElementById('globalQuery');
    const gf = document.getElementById('globalSearchForm');
    if (gq) gq.value = title;
    if (gf) gf.dispatchEvent(new Event('submit', { cancelable: true }));
  }

  const sources = {
    komiic: 'komiic',
    dongman: 'dong',
    dm5: 'dm5',
    baozimh: 'bao',
    yymanhua: 'yy',
    mangadex: 'mangadex',
  };
  const node = (tag, cls, text = '') => {
    const n = document.createElement(tag);
    n.className = cls;
    n.textContent = text;
    return n;
  };
  const workItem = (w) => ({
    ...currentWork,
    id: w.work_id,
    title: w.title,
    author: w.author || '',
    thumb: w.cover || '',
    source: w.source,
    tags: w.tags || [],
  });
  const chapterName = (c) =>
    [c.number ? '第 ' + c.number + ' 话' : '', c.title, c.lang].filter(Boolean).join(' · ') ||
    '章节 ' + c.id;
  let shelf;
  async function openChapter(w, c, page = 1) {
    const x = workItem(w),
      work = shelf.work;
    ensureDialog().close();
    if (w.source === 'mangadex') {
      await loadPreview(
        w.title,
        async () => {
          const d = await api('/api/mangadex/chapter/' + encodeURIComponent(c.id));
          if (!d.pages) throw Error('暂无可读页面');
          return {
            title: w.title + ' · ' + chapterName(c),
            pages: d.pages,
            mdPreview: true,
            chapterId: c.id,
            groups: c.groups,
            mdManga: x,
            mdChapterChoices: work.chapters,
            mdTotalPages: work.estimatedPages,
          };
        },
        () => openChapter(w, c, page),
      );
    } else {
      const preview =
        w.source === 'baozimh' ? previewBao : w.source === 'yymanhua' ? previewYy : previewDong;
      await preview(x, c.id, work);
    }
    if (
      page > 1 &&
      readerWork &&
      String(readerWork.chapterId) === String(c.id) &&
      document.getElementById('reader').open
    )
      goReaderPage(page - 1, false);
  }
  async function loadShelf(w, state, more = false) {
    if (!sources[w.source] || !w.work_id || state.busy) return;
    state.busy = true;
    state.error = false;
    const id = encodeURIComponent(w.work_id),
      md = w.source === 'mangadex';
    const path = md
      ? '/api/mangadex/manga/' + id + '/chapters?lang=all&page=' + state.page
      : '/api/' + sources[w.source] + '/work/' + id;
    try {
      const d = await api(path);
      if (state !== shelf) return;
      state.work = md
        ? {
            ...workItem(w),
            estimatedPages: d.estimatedPages,
            chapters: [...(state.work?.chapters || []), ...(d.items || [])],
          }
        : { ...d, source: w.source, id: w.work_id };
      state.more = md && d.more;
      state.page++;
    } catch {
      state.error = true;
    } finally {
      state.busy = false;
      if (state === shelf && currentData) {
        renderHeader(currentData.work, currentData.status);
        const tab = ensureDialog().querySelector('.wc-tab[aria-selected=true]')?.dataset.tab;
        if (tab === 'chapters' || tab === 'overview') renderTab(tab);
      }
    }
  }
  function renderChapters(body, w) {
    body.replaceChildren();
    const state = shelf,
      rows = state.work?.chapters || [];
    const bar = node('div', 'wc-filter'),
      q = node('input', ''),
      sort = node('button', 'quiet', state.reverse ? '倒序' : '正序');
    q.type = 'search';
    q.placeholder = '搜索章节名或话数';
    q.value = state.query;
    q.setAttribute('aria-label', '搜索章节');
    const count = node('small', '', rows.length + ' 章');
    bar.append(count, q, sort);
    const grid = node('div', 'wc-chapters');
    if (rows.length) body.append(bar, grid);
    function paint() {
      grid.replaceChildren();
      const found = rows.filter((c) =>
        chapterName(c).toLowerCase().includes(state.query.trim().toLowerCase()),
      );
      if (state.reverse) found.reverse();
      for (const c of found) {
        const active = String(c.id) === String(state.last?.chapter_id);
        const b = node('button', 'quiet', chapterName(c));
        if (active) {
          b.setAttribute('aria-current', 'true');
          b.append(node('small', '', '上次读到第 ' + state.last.page + ' 页'));
        }
        b.onclick = () => openChapter(w, c, active ? state.last.page : 1);
        grid.append(b);
      }
      if (!found.length) grid.append(node('p', 'wc-text', '已加载的章节中没有匹配结果'));
    }
    q.oninput = () => {
      state.query = q.value;
      paint();
    };
    sort.onclick = () => {
      state.reverse = !state.reverse;
      sort.textContent = state.reverse ? '倒序' : '正序';
      paint();
    };
    if (rows.length) paint();
    if (state.busy) body.append(node('p', 'wc-text', '正在读取章节…'));
    else if (state.error || state.more) {
      const next = node('button', 'quiet wc-next', state.error ? '重新加载章节' : '加载更多章节');
      next.onclick = () => {
        next.disabled = true;
        loadShelf(w, state, true);
      };
      body.append(next);
    } else if (!rows.length) body.append(node('p', 'wc-text', '当前来源暂无公开章节'));
  }
  function renderHeader(w, st) {
    const dlg = ensureDialog();
    const cover = dlg.querySelector('#wcCover');
    if (shelf.work) {
      if (!w.author || w.author === '未知作者') w.author = shelf.work.author || w.author;
      w.cover = w.cover || shelf.work.thumb;
      w.tags = [...new Set([...(w.tags || []), ...(shelf.work.tags || [])])].slice(0, 16);
    }
    cover.hidden = !w.cover;
    cover.onerror = () => (cover.hidden = true);
    if (w.cover) cover.src = w.cover;
    else cover.removeAttribute('src');
    const chapters = dlg.querySelector('[data-tab="chapters"]');
    chapters.hidden = !(sources[w.source] && w.work_id);
    chapters.textContent = shelf.work?.chapters?.length ? '章节 ' + shelf.work.chapters.length : '章节';
    cover.style.visibility = w.cover ? 'visible' : 'hidden';
    dlg.querySelector('#wcTitle').textContent = w.title;
    const sub = [w.orig_title && w.orig_title !== w.title ? w.orig_title : '', w.author]
      .filter(Boolean)
      .join(' · ');
    dlg.querySelector('#wcSubtitle').textContent = sub;

    const meta = dlg.querySelector('#wcMetaRow');
    meta.replaceChildren();
    const addBadge = (txt, cls = '') => {
      const s = document.createElement('span');
      s.className = 'wc-badge ' + cls;
      s.textContent = txt;
      meta.append(s);
    };
    if (st?.original_label) addBadge(st.original_label, st.original_status || '');
    if (st?.source_status && st.source_status !== st.original_label) addBadge(st.source_status);
    if (w.start_date) addBadge(String(w.start_date).slice(0, 4) + ' 年');
    if (w.bgm_score > 0) addBadge('BGM ' + Number(w.bgm_score).toFixed(1), 'score');
    if (w.volumes > 0) addBadge(w.volumes + ' 卷');
    if (w.eps > 0) addBadge(w.eps + ' 话');
    if (w.source_name) addBadge(w.source_name);

    const acts = dlg.querySelector('#wcActions');
    acts.replaceChildren();
    if (w.source && w.work_id && typeof homeAdapters !== 'undefined' && homeAdapters[w.source]) {
      const readBtn = document.createElement('button');
      const rows = shelf.work?.chapters || [],
        last = shelf.last;
      const resume = last && rows.find((c) => String(c.id) === String(last.chapter_id));
      readBtn.type = 'button';
      readBtn.className = 'wc-read';
      readBtn.textContent = resume ? '继续阅读' : rows.length ? '开始阅读' : '立即阅读';
      readBtn.onclick = () => {
        if (resume || rows.length) return openChapter(w, resume || rows[0], resume ? last.page : 1);
        dlg.close();
        homeAdapters[w.source].preview(workItem(w));
      };
      if (sources[w.source]) {
        const fav = node('button', 'quiet');
        fav.type = 'button';
        bindWorkFavorite(fav, workItem(w));
        acts.append(fav);
      }
      acts.prepend(readBtn);
    }
    const searchBtn = document.createElement('button');
    searchBtn.type = 'button';
    searchBtn.className = 'quiet';
    searchBtn.textContent = '换源搜索';
    searchBtn.onclick = () => quickSiteSearch(w.cn_title || w.title);
    acts.append(searchBtn);

    if (w.bgm_url) {
      const a = document.createElement('a');
      a.className = 'quiet';
      a.href = w.bgm_url;
      a.target = '_blank';
      a.rel = 'noopener noreferrer';
      a.textContent = 'Bangumi';
      acts.append(a);
    }
    window.RmanCatalogExtras?.attach(acts, w);
  }

  function renderOverview(body, w, st) {
    body.replaceChildren();
    const last = shelf.last;
    if (last) {
      const recent = node('div', 'wc-last');
      recent.append(
        node(
          'span',
          '',
          ['上次读到', last.chapter_title, '第 ' + last.page + ' / ' + last.total_pages + ' 页']
            .filter(Boolean)
            .join(' · '),
        ),
      );
      const meter = node('progress', '');
      meter.max = last.total_pages || 1;
      meter.value = last.page;
      recent.append(meter);
      body.append(recent);
    }
    const summary =
      w.summary ||
      shelf.work?.description ||
      shelf.work?.intro ||
      currentWork.description ||
      currentWork.summary;
    if (summary) {
      const section = node('section', 'wc-section'),
        text = node('p', 'wc-text', summary);
      section.append(node('h3', '', '作品简介'), text);
      body.append(section);
      if (summary.length > 210) {
        text.classList.add('wc-clamp');
        const toggle = node('button', 'quiet wc-expand', '展开简介');
        toggle.onclick = () =>
          (toggle.textContent = text.classList.toggle('wc-clamp') ? '展开简介' : '收起简介');
        section.append(toggle);
      }
    }
    if (w.ai_summary) {
      const extra = node('details', 'wc-abstract');
      extra.append(node('summary', '', 'AI 摘要'), node('p', 'wc-text', w.ai_summary));
      body.append(extra);
    }
    if (shelf.work?.chapters?.length) {
      const section = node('section', 'wc-section'),
        all = node('button', 'quiet wc-all', '全部 ' + shelf.work.chapters.length + ' 章 ›');
      all.onclick = () => ensureDialog().querySelector('[data-tab=chapters]').click();
      section.append(all, node('h3', '', '章节速览'));
      const grid = node('div', 'wc-chapters');
      for (const c of shelf.work.chapters.slice(0, 4)) {
        const b = node('button', 'quiet', chapterName(c));
        b.onclick = () => openChapter(w, c);
        grid.append(b);
      }
      section.append(grid);
      body.append(section);
    }
    const health = document.createElement('div');
    health.className = 'wc-section';
    health.innerHTML = '<h3>作品状态与连载健康度</h3>';
    const hc = document.createElement('div');
    hc.className = 'wc-health-card';
    const parts = [
      '原作：' + (st.original_label || '未知'),
      '来源更新：' + (st.source_status || '数据不足'),
      st.total_eps ? '原作共 ' + st.total_eps + ' 话' : '',
      st.local_chapters ? '当前收录 ' + st.local_chapters + ' 话' : '',
    ]
      .filter(Boolean)
      .join(' · ');
    const p1 = document.createElement('div');
    p1.className = 'wc-text';
    p1.textContent = parts;
    hc.append(p1);
    if (st.health_score !== null && st.health_score !== undefined) {
      const bar = document.createElement('div');
      bar.className = 'wc-health-bar';
      const fill = document.createElement('i');
      fill.style.width = st.health_score + '%';
      bar.append(fill);
      hc.append(bar);
      const p2 = document.createElement('div');
      p2.style.fontSize = '12px';
      p2.style.color = '#9aa0ab';
      p2.textContent = [
        '健康度 ' + st.health_score + '/100',
        st.median_days ? '中位周期 ' + st.median_days + ' 天' : '',
        st.next_est ? '预计下次 ' + st.next_est : '',
        st.recent_90d ? '近90天 ' + st.recent_90d + ' 话' : '',
      ]
        .filter(Boolean)
        .join(' · ');
      hc.append(p2);
    }
    if (st.total_eps || st.local_chapters || st.health_score != null || st.median_days) {
      health.append(hc);
      body.append(health);
    }
    if (!body.children.length && !w.tags?.length)
      body.append(
        node(
          'p',
          'wc-text',
          shelf.busy ? '正在读取作品资料…' : '当前来源未提供作品简介，可通过换源搜索查看其他版本。',
        ),
      );
    if (w.tags?.length) {
      const s = document.createElement('div');
      s.className = 'wc-section';
      s.innerHTML = '<h3>标签</h3>';
      const wrap = document.createElement('div');
      wrap.className = 'wc-tags';
      for (const t of w.tags) {
        const sp = document.createElement('span');
        sp.className = 'wc-tag';
        sp.textContent = t;
        wrap.append(sp);
      }
      s.append(wrap);
      body.append(s);
    }
  }

  function visit(n) {
    if (n.category === 'current' || n.relation === '当前作品') return;
    openDetail({
      title: n.title,
      cover: n.cover || '',
      source: n.source || '',
      work_id: n.work_id || '',
      bgm_id: n.subject_id || Number(String(n.id).split(':')[1]) || null,
    });
  }
  function renderTree(container, data) {
    const root = document.createElement('div');
    root.className = 'tree-root';
    root.textContent = data.nodes[0].title;
    container.replaceChildren(root);
    const groups = new Map();
    for (const n of data.nodes.slice(1)) {
      const name = n.relation || '其他';
      if (!groups.has(name)) groups.set(name, []);
      groups.get(name).push(n);
    }
    const priority = ['前传', '本篇', '续集', '外传', '番外篇', '原作', '动画'];
    const order = (k) => (priority.includes(k) ? priority.indexOf(k) : 100);
    for (const [name, items] of [...groups].sort((a, b) => order(a[0]) - order(b[0]))) {
      const branch = document.createElement('section');
      branch.className = 'tree-branch';
      const label = document.createElement('strong');
      label.textContent = name + ' · ' + items.length;
      const grid = document.createElement('div');
      branch.append(label, grid);
      for (const n of items) {
        const b = document.createElement('button');
        b.type = 'button';
        b.className = 'quiet';
        b.onclick = () => visit(n);
        if (n.cover) {
          const im = new Image();
          im.alt = '';
          im.loading = 'lazy';
          im.src = n.cover;
          im.onerror = () => im.remove();
          b.append(im);
        }
        const t = document.createElement('span');
        t.textContent = n.title;
        b.append(t);
        grid.append(b);
      }
      container.append(branch);
    }
  }
  function picker(body, w) {
    const box = document.createElement('details');
    box.className = 'tree-picker';
    const title = document.createElement('summary');
    title.textContent = '查找或更换 Bangumi 条目';
    const form = document.createElement('form'),
      q = document.createElement('input'),
      b = document.createElement('button'),
      list = document.createElement('div');
    q.value = w.cn_title || w.title;
    q.placeholder = '输入作品原名或译名';
    q.setAttribute('aria-label', '查找漫画条目');
    b.textContent = '查找';
    form.append(q, b);
    box.append(title, form, list);
    body.append(box);
    form.onsubmit = async (e) => {
      e.preventDefault();
      b.disabled = true;
      list.textContent = '正在查询…';
      try {
        const d = await api('/api/work/subject-search', {
          method: 'POST',
          body: JSON.stringify({ query: q.value }),
        });
        list.textContent = d.items.length
          ? '请选择对应的漫画版本'
          : '未找到漫画条目，可以换用原名或其他译名。';
        for (const item of d.items) {
          const pick = document.createElement('button');
          pick.type = 'button';
          pick.className = 'quiet';
          pick.textContent = [item.name_cn, item.name, item.date, '#' + item.id]
            .filter(Boolean)
            .join(' · ');
          pick.onclick = () => openDetail({ ...currentWork, bgm_id: item.id, showTree: true });
          list.append(pick);
        }
      } catch (e) {
        list.textContent = e.message;
      } finally {
        b.disabled = false;
      }
    };
    return box;
  }
  function renderRelList(container, items) {
    container.replaceChildren();
    if (!items.length) {
      container.innerHTML = '<p class="wc-text" style="color:#9aa0ab">暂无关联条目</p>';
      return;
    }
    const list = document.createElement('div');
    list.className = 'wc-rel-list';
    for (const n of items) {
      const row = document.createElement('div');
      row.className = 'wc-rel-row';
      if (n.cover) {
        const im = document.createElement('img');
        im.src = n.cover;
        im.alt = '';
        row.append(im);
      }
      const info = document.createElement('div');
      info.className = 'info';
      const name = document.createElement('div');
      name.className = 'name';
      name.textContent = n.title;
      const sub = document.createElement('div');
      sub.className = 'sub';
      sub.textContent = [n.relation, n.type].filter(Boolean).join(' · ');
      info.append(name, sub);
      row.append(info);
      const go = document.createElement('button');
      go.type = 'button';
      go.className = 'quiet';
      go.textContent = '查看';
      go.onclick = () => visit(n);
      if (n.category === 'current' || n.relation === '当前作品') go.hidden = true;
      row.append(go);
      list.append(row);
    }
    container.append(list);
  }

  async function renderRelations(body, w, force = false) {
    const requestId = ++relationRequest;
    body.innerHTML = '<p class="wc-text" style="color:#9aa0ab" role="status">正在加载关联作品关系树…</p>';

    const showNotice = (message, retry = false) => {
      const text = document.createElement('p');
      text.className = 'wc-text';
      text.setAttribute('role', 'status');
      text.textContent = message;
      body.append(text);
      if (retry) {
        const button = document.createElement('button');
        button.className = 'quiet';
        button.type = 'button';
        button.textContent = '重试';
        button.onclick = () => renderRelations(body, w, true);
        body.append(button);
      }
    };
    let data;
    try {
      data = await api('/api/work/relations', {
        method: 'POST',
        signal: AbortSignal.timeout?.(45000),
        body: JSON.stringify({
          subject_id: w.bgm_id || null,
          author: w.author,
          source: w.source,
          work_id: w.work_id,
          match_state: w.match_state,
          title: w.title,
          cover: w.cover || '',
          force,
        }),
      });
    } catch (e) {
      if (requestId !== relationRequest) return;
      body.replaceChildren();
      picker(body, w);
      showNotice('暂时无法加载关系树，请稍后重试。', true);
      return;
    }
    if (requestId !== relationRequest) return;
    body.replaceChildren();
    const choose = picker(body, w);
    if (['subject_unresolved', 'search_unavailable', 'ambiguous'].includes(data.status)) {
      choose.open = true;
      showNotice(
        {
          search_unavailable: 'Bangumi 搜索暂时不可用，请稍后重试。',
          ambiguous: '找到同名漫画，请选择对应版本。',
          subject_unresolved: '没有找到可核实的漫画条目，请尝试原名或译名。',
        }[data.status],
        true,
      );
      return;
    }
    if (data.status === 'upstream_unavailable') {
      showNotice('暂时无法从 Bangumi 获取关联作品，当前没有可用缓存。', true);
      return;
    }
    if (data.cache === 'stale') {
      const lastUpdated = data.updated_at ? new Date(data.updated_at * 1000).toLocaleString() : '';
      showNotice(
        'Bangumi 暂时不可用，正在显示上次成功获取的记录' +
          (lastUpdated ? '（' + lastUpdated + '）' : '') +
          '。',
        true,
      );
    }
    if (data.status === 'no_relations') {
      showNotice(
        data.cache === 'stale' ? '上次成功查询时，Bangumi 未收录关联作品。' : 'Bangumi 未收录关联作品。',
      );
      return;
    }
    if (data.status !== 'ok') {
      showNotice('关系树暂时无法加载，请稍后重试。', true);
      return;
    }
    showNotice((data.provider || 'Bangumi') + ' · ' + data.edges.length + ' 条关联');
    const modes = document.createElement('div');
    modes.className = 'wc-rel-modes';
    modes.innerHTML =
      '<button type="button" class="quiet" data-m="graph" aria-pressed="true">关系树</button><button type="button" class="quiet" data-m="order" aria-pressed="false">阅读顺序</button><button type="button" class="quiet" data-m="list" aria-pressed="false">列表视图</button>';
    const viewWrap = document.createElement('div');
    viewWrap.className = 'wc-graph-wrap';
    body.append(modes, viewWrap);

    const showMode = (m) => {
      modes
        .querySelectorAll('button')
        .forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.m === m)));
      if (m === 'graph') {
        viewWrap.className = 'wc-graph-wrap';
        renderTree(viewWrap, data);
      } else if (m === 'order') {
        viewWrap.className = '';
        renderRelList(viewWrap, data.reading_order || []);
      } else {
        viewWrap.className = '';
        renderRelList(viewWrap, data.nodes || []);
      }
    };
    modes.addEventListener('click', (e) => {
      const b = e.target.closest('button[data-m]');
      if (b) showMode(b.dataset.m);
    });
    showMode('graph');
  }

  function renderMeta(body, w, st) {
    body.replaceChildren();
    const dl = document.createElement('dl');
    dl.className = 'wc-kv';
    const rows = [
      ['作品标题', w.title],
      ['原名', w.orig_title || '—'],
      ['中文译名', w.cn_title || '—'],
      ['作者', w.author || '未知'],
      ['当前来源', w.source_name || w.source || '—'],
      ['来源能力', (w.source_caps || []).join(' / ') || '—'],
      ['支持语言', (w.source_langs || []).join(' / ') || '—'],
      ['开始发行', w.start_date || st.start_date || '—'],
      ['完结日期', st.end_date || '—'],
      ['卷数 / 话数', (w.volumes ? w.volumes + ' 卷' : '—') + ' / ' + (w.eps ? w.eps + ' 话' : '—')],
      ['Bangumi 评分', w.bgm_score ? w.bgm_score + '（排名 ' + (w.bgm_rank || '—') + '）' : '—'],
    ];
    for (const [k, v] of rows) {
      if (!v || v === '—' || v === '— / —') continue;
      const dt = document.createElement('dt');
      dt.textContent = k;
      const dd = document.createElement('dd');
      dd.textContent = String(v);
      dl.append(dt, dd);
    }
    body.append(dl);
  }

  function renderTab(tab) {
    relationRequest++;
    const body = document.getElementById('wcBody');
    const editing = tab === 'chapters' && document.activeElement?.matches('#wcBody input[type=search]');
    const caret = editing ? document.activeElement.selectionStart : 0;
    if (!body || !currentData) return;
    if (tab === 'overview') renderOverview(body, currentData.work, currentData.status);
    else if (tab === 'chapters') renderChapters(body, currentData.work);
    else if (tab === 'relations') renderRelations(body, currentData.work);
    else renderMeta(body, currentData.work, currentData.status);
    if (editing) {
      const q = body.querySelector('input[type=search]');
      q?.focus({ preventScroll: true });
      q?.setSelectionRange(caret, caret);
    }
  }

  async function openDetail(info) {
    relationRequest++;
    currentWork = info;
    const state = (shelf = { page: 1, query: '', reverse: false });
    const dlg = showPendingDetail(info);
    loadShelf(currentData.work, state);
    restoreDetailProgress(state, dlg);
    try {
      const detail = await api('/api/work/detail', {
        method: 'POST',
        signal: AbortSignal.timeout?.(45000),
        body: JSON.stringify(info),
      });
      if (shelf !== state) return;
      currentData = detail;
      if (!state.work && !state.busy && !state.error) loadShelf(detail.work, state);
      renderHeader(currentData.work, currentData.status);
      const tab = dlg.querySelector('.wc-tab[aria-selected="true"]')?.dataset.tab || 'overview';
      dlg
        .querySelectorAll('.wc-tab')
        .forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === tab)));
      renderTab(tab);
    } catch (e) {
      if (shelf !== state) return;
      if (!state.work && !state.busy && !state.error) loadShelf(currentData.work, state);
      renderTab(dlg.querySelector('.wc-tab[aria-selected=true]')?.dataset.tab || 'overview');
    }
  }
  function showPendingDetail(info) {
    const dlg = ensureDialog();
    dlg.scrollTop = 0;
    currentData = {
      work: { ...info, work_id: info.work_id || info.id, cover: info.cover || info.thumb },
      status: {},
    };
    renderHeader(currentData.work, {});
    dlg
      .querySelectorAll('.wc-tab')
      .forEach((b) =>
        b.setAttribute(
          'aria-selected',
          String(b.dataset.tab === (info.showTree ? 'relations' : 'overview')),
        ),
      );
    dlg.querySelector('#wcBody').textContent = '正在读取作品资料…';
    if (!dlg.open) dlg.showModal();
    return dlg;
  }
  function restoreDetailProgress(state, dlg) {
    api('/api/history')
      .then((d) => {
        if (shelf !== state) return;
        const w = currentData.work;
        state.last = d.items?.find((x) => x.source === w.source && String(x.work_id) === String(w.work_id));
        if (!state.last) return;
        renderHeader(w, currentData.status);
        const active = dlg.querySelector('.wc-tab[aria-selected=true]')?.dataset.tab;
        if (active === 'overview' || active === 'chapters') renderTab(active);
      })
      .catch(() => {});
  }
  window.openWorkDetail = openDetail;

  // Subtle "详情" button injection inside .ai-fav-row (right after AI 渲染 / 总结)
  function injectDetailButtons() {
    for (const row of document.querySelectorAll('.ai-fav-row')) {
      if (row.querySelector('.wc-open-btn')) continue;
      const card = row.closest('.home-card,.card');
      if (!card) continue;
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'home-favorite quiet wc-open-btn';
      btn.textContent = '详情';
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        const title = (card.querySelector('.home-card-title,.title')?.textContent || '').trim();
        const author = (card.querySelector('.home-card-author,.author')?.textContent || '').trim();
        const cover = card.querySelector('img')?.getAttribute('src') || '';
        const src = (function (c) {
          if (c?.dataset?.source) return c.dataset.source;
          const u = c?.querySelector('img')?.getAttribute('src') || '';
          if (u.includes('/api/copy/')) return 'copymanga';
          if (u.includes('/api/komiic/')) return 'komiic';
          if (u.includes('/api/dm5/')) return 'dm5';
          if (u.includes('/api/dong/')) return 'dongman';
          if (u.includes('/api/bao/')) return 'baozimh';
          if (u.includes('/api/yy/')) return 'yymanhua';
          if (u.includes('/api/mangadex/')) return 'mangadex';
          if (u.includes('/api/jm-cover/')) return 'jm';
          if (u.includes('/api/pixiv-media/')) return 'pixiv';
          const bm = u.match(/\/api\/booru\/([^/]+)\//);
          if (bm) return bm[1];
          return typeof homeSource === 'string' && homeSource ? homeSource : '';
        })(card);
        const key = card.querySelector('[data-work-favorite]')?.dataset.workFavorite || '';
        const item = workFavorites.get(key);
        if (item)
          return openDetail({
            title: item.title,
            author: item.author,
            source: item.source,
            tags: item.tags,
            work_id: item.id,
            cover: item.thumb || cover,
          });
        openDetail({
          title,
          author,
          cover,
          source: key.split('/')[0] || src,
          work_id: key.split('/').slice(1).join('/') || card.dataset.workId || '',
        });
      });
      row.append(btn);
    }
  }

  let wcObsT = 0;
  new MutationObserver(() => {
    clearTimeout(wcObsT);
    wcObsT = setTimeout(injectDetailButtons, 120);
  }).observe(document.body, { childList: true, subtree: true });
  injectDetailButtons();
})();
