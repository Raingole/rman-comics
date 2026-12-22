(() => {
  const bookDialog = document.createElement('dialog');
  bookDialog.id = 'rqBook';
  bookDialog.setAttribute('aria-label', '渲染详情');
  document.body.append(bookDialog);
  const make = (tag, text, cls = '') => {
    const e = document.createElement(tag);
    e.className = cls;
    e.textContent = text;
    return e;
  };
  const action = (label, fn, cls = 'quiet') => {
    const b = make('button', label, cls);
    b.type = 'button';
    b.onclick = async () => {
      b.disabled = true;
      try {
        await fn();
      } catch (e) {
        notify(e.message);
      } finally {
        b.disabled = false;
      }
    };
    return b;
  };
  const meta = (t) => ({ title: t.title, source: t.source, work_id: t.work_id, cover: t.cover });
  const original = (t) => window.openWorkDetail(meta(t));
  function download(book, ch) {
    if (book.source === 'baozimh') return saveBao(ch.slug, ch.id);
    if (book.source === 'mangadex') return saveMd(ch.id);
    if (book.source === 'yymanhua') return saveYy(ch.id, book.work_id);
    return saveDong({ id: book.work_id, source: book.source }, ch.id);
  }
  let generation = 0,
    timer;
  bookDialog.onclose = () => {
    clearInterval(timer);
  };
  function position(id) {
    try {
      return JSON.parse(localStorage.getItem('rman:color:' + id) || '{}') || {};
    } catch {
      return {};
    }
  }
  window.rememberColorPage = (w, page) => {
    try {
      localStorage.setItem('rman:color:' + w.renderBook.id, JSON.stringify({ chapter: w.chapterId, page }));
    } catch {}
  };
  async function launch(book, ch, prior = null) {
    const token = ++generation;
    let count = ch.total || ch.count;
    if (!ch.total && ch.info) {
      try {
        const info = await api(ch.info, { signal: AbortSignal.timeout(5000) });
        const n = Array.isArray(info.pages) ? info.pages.length : Number(info.pages);
        if (n > 0) count = Math.max(count, n);
      } catch {
        notify('来源暂时不可用，已按缓存页码打开');
      }
    }
    if (!count) throw Error('暂无可读页面');
    const data = await api(
      '/api/render-queue/' +
        book.id +
        '/book/' +
        ch.index +
        '?' +
        new URLSearchParams({ id: ch.id, count }),
    );
    if (generation !== token || (prior && readerWork !== prior)) return;
    if (!data.pages.length) throw Error('章节暂无图片');
    if (bookDialog.open) bookDialog.close();
    const saved = position(book.id);
    const page = !prior && saved.chapter === ch.id ? Math.min(saved.page || 0, data.pages.length - 1) : 0;
    const w = {
      renderBook: book,
      renderPages: data.pages,
      renderIndex: ch.index,
      chapterId: ch.id,
      title: book.title + ' · ' + ch.title,
      pages: data.pages.length,
    };
    if (!prior) window.setCachedColor(true);
    read(w);
    if (page > 0) goReaderPage(page, false);
    const dl = document.getElementById('mdSaveChapter');
    dl.hidden = false;
    dl.onclick = () => download(book, ch);
    const menu = document.getElementById('mdBrowseChapters');
    menu.hidden = false;
    menu.onclick = () => {
      document.getElementById('reader').close();
      details(book);
    };
    if (!prior && data.pages.some((x) => !x.color)) notify('缺少彩页的位置将显示原图');
  }
  window.chooseColorChapter = (w, i) =>
    launch(w.renderBook, w.renderBook.chapters[i], w).catch((e) => notify(e.message));
  document.getElementById('reader').addEventListener('close', () => {
    generation++;
  });
  function paint(book) {
    const title = make('h2', book.title),
      top = make('header', '', 'rq-top');
    top.append(
      title,
      action('关闭', () => bookDialog.close()),
    );
    const rows = make('div', '', 'rq-chapters');
    const bad = book.chapters.filter((c) => c.missing.length);
    const note = make(
      'p',
      [
        STATUS_LABELS[book.status],
        book.chapters.filter((c) => c.checked).length + ' / ' + book.chapters.length + ' 章已检查',
        bad.length ? bad.length + ' 章有缺页' : '',
      ]
        .filter(Boolean)
        .join(' · '),
    );
    const controls = make('div', '', 'rq-top');
    controls.append(
      action('查看原作', () => {
        bookDialog.close();
        original(book);
      }),
    );
    if (bad.length)
      controls.append(
        action('只看缺页', () => {
          rows.classList.toggle('missing-only');
          controls.lastChild.textContent = rows.classList.contains('missing-only')
            ? '全部章节'
            : '只看缺页';
        }),
      );
    if (bookDialog.querySelector('.missing-only') && bad.length) {
      rows.classList.add('missing-only');
      controls.lastChild.textContent = '全部章节';
    }
    for (const ch of book.chapters) {
      const row = make('section', '', ch.missing.length ? 'missing' : '');
      const info = make('div', '');
      info.append(make('strong', ch.title));
      const state = ch.total
        ? ch.ready + ' / ' + ch.total + ' 页已上色'
        : ch.ready
          ? ch.ready + ' 张彩页 · 总页数待确认'
          : '等待处理';
      info.append(make('small', state));
      if (ch.missing.length)
        info.append(make('small', '未完成 · 第 ' + ch.missing.join('、') + ' 页', 'rq-warn'));
      row.append(info);
      if (ch.ready) row.append(action('阅读', () => launch(book, ch), ''));
      row.append(action('下载原章', () => download(book, ch)));
      rows.append(row);
    }
    const old = bookDialog.scrollTop;
    bookDialog.replaceChildren(top, note, controls);
    if (book.error) bookDialog.append(make('p', book.error));
    if (!book.chapters.length) rows.append(make('p', '章节列表尚未就绪'));
    bookDialog.append(rows);
    bookDialog.scrollTop = old;
  }
  async function details(t, direct = false) {
    const token = ++generation;
    clearInterval(timer);
    async function pull() {
      const book = await api('/api/render-queue/' + t.id + '/book');
      if (token !== generation) return;
      if (direct === 'favorite' || (direct && book.status === 'done')) {
        const saved = position(book.id);
        const ch =
          book.chapters.find((c) => c.id === saved.chapter && c.ready) ||
          book.chapters.find((c) => c.ready);
        if (ch) return launch(book, ch);
        if (direct === 'favorite') notify('暂未找到可读页面，请查看章节状态');
      }
      paint(book);
      if (!bookDialog.open) bookDialog.showModal();
      if (['running', 'queued'].includes(book.status))
        timer = setTimeout(() => {
          if (bookDialog.open && token === generation) pull().catch((e) => notify(e.message));
        }, 5000);
    }
    await pull();
  }
  let pollTimer = null;

  function notify(msg) {
    try {
      if (typeof notice === 'function') {
        notice(msg);
        return;
      }
    } catch {}
    console.log('[render_queue]', msg);
  }

  // 1. Smart ascending chapter sort key (0/1 -> 2 -> 3 ... -> 番外)
  function chapterSortKey(text) {
    const s = String(text || '').trim();
    if (/序章|预告|prologue|第\s*0\b/i.test(s)) return [0, 0, s];
    if (/番外|特典|extra|omake|后记/i.test(s)) return [2, 99999, s];
    const m = s.match(/(\d+(?:\.\d+)?)/);
    if (m) return [1, parseFloat(m[1]), s];
    return [3, 999999, s];
  }
  function cmpChapter(a, b) {
    const ka = chapterSortKey(a),
      kb = chapterSortKey(b);
    if (ka[0] !== kb[0]) return ka[0] - kb[0];
    if (ka[1] !== kb[1]) return ka[1] - kb[1];
    return ka[2].localeCompare(kb[2], 'zh-CN');
  }

  function sortSelectOptions(sel) {
    if (!sel || sel.options.length < 2) return;
    const sig = Array.from(sel.options)
      .map((o) => o.textContent)
      .join('|');
    if (sel.dataset.rqSortedSig === sig) return;
    const curVal = sel.value;
    const opts = Array.from(sel.options);
    opts.sort((a, b) => cmpChapter(a.textContent, b.textContent));
    sel.replaceChildren(...opts);
    if (curVal && Array.from(sel.options).some((o) => o.value === curVal)) sel.value = curVal;
    sel.dataset.rqSortedSig = Array.from(sel.options)
      .map((o) => o.textContent)
      .join('|');
  }

  function sortChapterRows(container) {
    if (!container) return;
    const rows = Array.from(container.querySelectorAll(':scope > .md-row'));
    if (rows.length < 2) return;
    const sig = rows.map((r) => r.textContent.slice(0, 30)).join('|');
    if (container.dataset.rqSortedSig === sig) return;
    rows.sort((a, b) =>
      cmpChapter(
        a.firstElementChild?.textContent || a.textContent,
        b.firstElementChild?.textContent || b.textContent,
      ),
    );
    for (const r of rows) container.append(r);
    container.dataset.rqSortedSig = rows.map((r) => r.textContent.slice(0, 30)).join('|');
  }

  function watchChapterLists() {
    for (const id of ['jmChapter']) {
      const el = document.getElementById(id);
      if (el) {
        new MutationObserver(() => sortSelectOptions(el)).observe(el, { childList: true });
        sortSelectOptions(el);
      }
    }
    for (const id of ['dongList', 'baoList', 'yyList', 'mdList']) {
      const el = document.getElementById(id);
      if (el) {
        new MutationObserver(() => sortChapterRows(el)).observe(el, { childList: true });
        sortChapterRows(el);
      }
    }
  }

  function setup(item) {
    const panel = make('dialog', '', 'rq-setup');
    document.body.append(panel);
    panel.onclose = () => panel.remove();
    const head = make('header', ''),
      note = make('p', '选择要上色的章节。服务器空闲时逐页处理，跳过已有彩页。');
    head.append(
      make('strong', '预约上色'),
      action('关闭', () => panel.close()),
    );
    panel.append(head, make('h3', item.title), note);
    function check(title, desc, parent = panel) {
      const l = make('label', ''),
        input = make('input', ''),
        body = make('div', '');
      input.type = 'checkbox';
      body.append(make('strong', title));
      if (desc) body.append(make('small', desc));
      l.append(input, body);
      parent.append(l);
      return input;
    }
    const scope = make('select', '');
    scope.setAttribute('aria-label', '处理范围');
    scope.append(new Option('选择章节', 'pick'), new Option('全部章节 · 跳过已有结果', 'all'));
    const list = make('div', '', 'rq-pick'),
      msg = make('p', '');
    const post = (suffix, data = {}) =>
      api('/api/render-queue' + suffix, {
        method: 'POST',
        signal: AbortSignal.timeout(90000),
        body: JSON.stringify({ favorite_ticket: item.render_ticket, ...data }),
      });
    const submit = action(
      '加入闲时队列',
      async () => {
        const chapters =
          scope.value === 'all' ? null : [...list.querySelectorAll('input:checked')].map((x) => x.value);
        if (chapters?.length === 0) {
          msg.textContent = '请选择章节';
          return;
        }
        try {
          await post('', { chapters });
          panel.close();
          notify('已提交，可在「上色队列」查看进度');
        } catch (e) {
          msg.textContent = e.message;
        }
      },
      'rq-submit',
    );
    panel.append(scope, list, msg, submit);
    panel.onchange = () => {
      list.hidden = scope.value === 'all';
      const count = list.querySelectorAll('input:checked').length;
      submit.textContent = '加入闲时队列 · ' + (list.hidden ? '全部章节' : count + ' 章');
    };
    panel.showModal();
    panel.onchange();
    list.textContent = '正在读取章节…';
    post('/chapters')
      .then((d) => {
        list.textContent = d.chapters.length ? '' : '暂无章节';
        for (const ch of d.chapters) check(ch.title, '', list).value = ch.id;
      })
      .catch((e) => (list.textContent = e.message));
    api('/api/render-queue')
      .then((d) => {
        for (const t of d.tasks) {
          if (
            t.source !== item.source ||
            String(t.work_id) !== String(item.id) ||
            !['paused', 'error', 'partial'].includes(t.status)
          )
            continue;
          const resume = action(
            '继续' + '上色' + ' · ' + (t.cur_chapter_title || t.total_chapters + ' 章'),
            async () => {
              try {
                await post('/resume', { id: t.id });
                panel.close();
                notify('任务已继续');
              } catch (e) {
                msg.textContent = e.message;
              }
            },
          );
          note.before(resume);
        }
      })
      .catch(() => {});
  }
  function injectRenderButtons() {
    for (const row of document.querySelectorAll('#workFavoriteGrid .ai-fav-row')) {
      if (row.querySelector('.ai-render-btn')) continue;
      const key = row.querySelector('[data-work-favorite]')?.dataset.workFavorite;
      const item = workFavorites.get(key);
      if (item?.color_book_id && !row.querySelector('.rq-color-open')) {
        const open = action(
          '读彩色版',
          () => details({ id: item.color_book_id }, 'favorite'),
          'rq-color-open',
        );
        open.addEventListener('click', (e) => e.stopPropagation());
        open.title = '直接阅读已缓存的彩页，缺页显示原图';
        row.prepend(open);
      }
      if (!item?.render_ticket) continue;
      const b = document.createElement('button');
      b.type = 'button';
      b.className = 'home-favorite quiet ai-render-btn';
      b.textContent = '渲染上色';
      b.title = '选择章节并预约上色';
      b.onclick = (e) => {
        e.stopPropagation();
        if (b.closest('#workFavoriteGrid') && !document.getElementById('workFavoritesView').hidden)
          setup(item);
      };
      row.append(b);
    }
  }

  // 3. Sidebar "渲染进度" tab & view
  function ensureRenderView() {
    const main = document.getElementById('mainContent');
    if (!main) return null;
    let view = document.getElementById('renderQueueView');
    if (view) return view;
    view = document.createElement('section');
    view.id = 'renderQueueView';
    view.hidden = true;
    view.innerHTML = `
   <div class="heading"><div><h1>上色队列</h1></div><button type="button" id="rqRefresh" class="quiet">刷新进度</button></div>
   <div class="rq-summary" id="rqSummary"></div>
   <div class="rq-list" id="rqList"></div>`;
    main.append(view);
    view.querySelector('#rqRefresh').addEventListener('click', () => loadQueue());
    return view;
  }

  const STATUS_LABELS = {
    archived: '已缓存',
    partial: '部分完成',
    running: '处理中',
    queued: '排队中',
    paused: '已暂停',
    done: '已完成',
    error: '出错',
  };

  async function loadQueue() {
    const view = ensureRenderView();
    if (!view) return;
    try {
      const d = await api('/api/render-queue');
      const esc = (s) =>
        String(s ?? '')
          .replaceAll('&', '&amp;')
          .replaceAll('<', '&lt;')
          .replaceAll('>', '&gt;')
          .replaceAll('"', '&quot;');
      const tasks = (d.tasks || []).map((t) => ({
        ...t,
        title: esc(t.title),
        cover: esc(t.cover),
        cur_chapter_title: esc(t.cur_chapter_title),
      }));
      const doneCount = tasks.filter((t) => t.status === 'done').length;

      view.querySelector('#rqSummary').innerHTML = `
    <div class="rq-stat"><small>我的任务</small><strong>${tasks.length}</strong></div>
    <div class="rq-stat"><small>已完成</small><strong>${doneCount} / ${tasks.length}</strong></div>
    <div class="rq-stat"><small>我的排队进度</small><strong style="font-size:15px">${d.ahead == null ? '暂无等待任务' : '你前面有 ' + Number(d.ahead) + ' 个用户在排队'}</strong></div>`;

      const list = view.querySelector('#rqList');
      list.replaceChildren();
      if (!tasks.length) {
        list.innerHTML =
          '<p class="muted" style="text-align:center;padding:32px">渲染队列为空。在收藏页点击支持作品的「渲染上色」即可排队。</p>';
        return;
      }
      tasks.forEach((task, index) => appendQueueItem(list, task, index, tasks, d));
    } catch (e) {
      notify(e.message || '加载渲染队列失败');
    }
  }
  function appendQueueItem(list, task, index, tasks, queueResponse) {
    const chPct = task.cur_page_total ? Math.round((task.cur_page_done / task.cur_page_total) * 100) : 0;
    const totPct = task.total_chapters
      ? Math.round((task.done_chapters / task.total_chapters) * 100)
      : task.status === 'done'
        ? 100
        : 0;
    const el = document.createElement('div');
    el.className = 'rq-item';
    el.style.cursor = 'pointer';
    el.onclick = (ev) => {
      if (ev.target.closest('button')) return;
      details(queueResponse.tasks[index], true).catch((e) => notify(e.message));
    };
    el.innerHTML = `
     <div class="rq-pos">#${index + 1}</div>
     ${task.cover ? `<img class="rq-cover" src="${task.cover}" alt="">` : ''}
     <div class="rq-body">
      <div class="rq-head"><span class="rq-title">${task.title}</span><span class="rq-badge ${task.status}">${STATUS_LABELS[task.status] || task.status}</span></div>
      <div class="rq-bar-row"><span>页码：${task.cur_chapter_title || '等待章节'} (${task.cur_page_done}/${task.cur_page_total} 页)</span><progress class=\"rq-prog\" value=\"${chPct}\" max=\"100\"></progress><span>${chPct}%</span></div>
      <div class="rq-bar-row"><span>已检查：${task.done_chapters}/${task.total_chapters} 章</span><progress class=\"rq-prog\" value=\"${totPct}\" max=\"100\"></progress><span>${totPct}%</span></div>
     </div>
     <div class="rq-actions"></div>`;
    const actions = el.querySelector('.rq-actions');

    const originalTask = queueResponse.tasks[index];
    actions.append(
      action(
        task.status === 'done' ? '阅读彩色版' : task.status === 'partial' ? '章节与缺页' : '查看进度',
        () => details(originalTask, true),
        '',
      ),
    );
    if (task.status === 'done') actions.append(action('章节与下载', () => details(originalTask)));
    actions.append(action('查看原作', () => original(originalTask)));
    appendReorderButtons(actions, tasks, index);
    const pauseButton = document.createElement('button');
    pauseButton.className = 'quiet';
    if (['running', 'queued'].includes(task.status)) {
      pauseButton.textContent = '暂停';
      pauseButton.onclick = async () => {
        await api('/api/render-queue/' + task.id, {
          method: 'PATCH',
          body: JSON.stringify({ status: 'paused' }),
        });
        loadQueue();
      };
      actions.append(pauseButton);
    }
    if (task.error || ['paused', 'partial', 'error'].includes(task.status)) {
      const note = document.createElement('small');
      note.textContent =
        (task.error || '') +
        (['paused', 'partial', 'error'].includes(task.status)
          ? ' · 从收藏页点击 渲染上色可继续，已生成页会复用'
          : '');
      el.querySelector('.rq-body').append(note);
    }
    const removeButton = document.createElement('button');
    removeButton.className = 'quiet';
    removeButton.textContent = '移除';
    removeButton.onclick = async () => {
      await api('/api/render-queue/' + task.id, { method: 'DELETE' });
      loadQueue();
    };
    actions.append(removeButton);
    if (task.status === 'done' || task.status === 'partial') el.querySelector('.rq-bar-row')?.remove();
    list.append(el);
  }
  function appendReorderButtons(actions, tasks, index) {
    const move = async (newIdx) => {
      const ids = tasks.map((x) => x.id);
      const [moved] = ids.splice(index, 1);
      ids.splice(newIdx, 0, moved);
      try {
        await api('/api/render-queue/reorder', { method: 'POST', body: JSON.stringify({ ids }) });
      } catch (e) {
        notify(e.message);
      }
      loadQueue();
    };
    const waiting = tasks.map((x, i) => (x.status === 'queued' ? i : -1)).filter((i) => i >= 0),
      rank = waiting.indexOf(index);
    if (rank > 0) {
      const up = document.createElement('button');
      up.className = 'quiet';
      up.textContent = '↑';
      up.title = '上移';
      up.onclick = () => move(waiting[rank - 1]);
      actions.append(up);
      const top = document.createElement('button');
      top.className = 'quiet';
      top.textContent = '个人置顶';
      top.onclick = () => move(waiting[0]);
      actions.append(top);
    }
    if (rank >= 0 && rank < waiting.length - 1) {
      const dn = document.createElement('button');
      dn.className = 'quiet';
      dn.textContent = '↓';
      dn.title = '下移';
      dn.onclick = () => move(waiting[rank + 1]);
      actions.append(dn);
    }
  }
  function mountSidebarTab() {
    const nav = document.querySelector('.sidebar-nav');
    if (!nav || document.getElementById('renderQueueTab')) return;
    const btn = document.createElement('button');
    btn.id = 'renderQueueTab';
    btn.type = 'button';
    btn.title = '上色队列';
    btn.innerHTML = '<svg class="icon"><use href="#i-book"/></svg><span>上色队列</span>';
    btn.addEventListener('click', () => {
      const main = document.getElementById('mainContent');
      if (main) main.querySelectorAll(':scope > section').forEach((s) => (s.hidden = true));
      const v = ensureRenderView();
      if (v) {
        v.hidden = false;
        loadQueue();
        clearInterval(pollTimer);
        pollTimer = setInterval(() => {
          if (!v.hidden) loadQueue();
          else clearInterval(pollTimer);
        }, 3000);
      }
    });
    nav.append(btn);

    document
      .querySelectorAll('.sidebar-nav button:not(#renderQueueTab), #settingsTab, #adminTab')
      .forEach((nb) => {
        nb.addEventListener('click', () => {
          const v = document.getElementById('renderQueueView');
          if (v) v.hidden = true;
          clearInterval(pollTimer);
        });
      });
  }

  let rqBtnTimer = 0;
  new MutationObserver(() => {
    clearTimeout(rqBtnTimer);
    rqBtnTimer = setTimeout(injectRenderButtons, 120);
  }).observe(document.body, { childList: true, subtree: true });
  injectRenderButtons();
  watchChapterLists();
  mountSidebarTab();
})();
