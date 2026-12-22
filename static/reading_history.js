(() => {
  let saveTimer = null;

  function fmtTime(ts) {
    if (!ts) return '';
    return new Date(ts * 1000).toLocaleString('zh-CN', { hour12: false });
  }

  function getCurrentReaderMeta() {
    try {
      if (typeof readerWork === 'undefined' || !readerWork) return null;
      const w = readerWork;
      if (w.renderBook)
        return {
          source: w.renderBook.source,
          work_id: w.renderBook.work_id,
          cover: w.renderBook.cover,
          title: w.renderBook.title,
          chapter_id: w.chapterId,
          chapter_title: w.renderBook.chapters[w.renderIndex].title,
          page: readerPage + 1,
          total_pages: w.pages,
        };
      const title = (w.title || document.getElementById('readerTitle')?.textContent || '')
        .split(' · ')[0]
        .trim();
      if (!title) return null;
      const prog = document.getElementById('readerProgress');
      const page = prog ? Math.max(1, parseInt(prog.value || '1', 10)) : 1;
      const total = prog ? Math.max(1, parseInt(prog.max || '1', 10)) : w.pages || 1;
      const chSel = document.getElementById('readerChapter');
      const chTitle =
        chSel && chSel.selectedOptions?.[0] ? chSel.selectedOptions[0].textContent.trim() : '';
      let source = w.source || '',
        work_id = w.id || '',
        cover = '';
      if (w.dongPreview && w.dongManga) {
        source = w.dongManga.source || 'dongman';
        work_id = w.dongManga.id;
        cover = w.dongManga.thumb || '';
      } else if (w.baoPreview && w.baoManga) {
        source = 'baozimh';
        work_id = w.baoManga.id;
        cover = w.baoManga.thumb || '';
      } else if (w.yyPreview && w.yyManga) {
        source = 'yymanhua';
        work_id = w.yyManga.id;
        cover = w.yyManga.thumb || '';
      } else if (w.mdPreview && w.mdManga) {
        source = 'mangadex';
        work_id = w.mdManga.id;
        cover = w.mdManga.thumb || '';
      } else if (w.komiicPreview && w.komiicManga) {
        source = 'komiic';
        work_id = w.komiicManga.id;
        cover = w.komiicManga.thumb || '';
      }
      return {
        title,
        source,
        work_id: String(work_id || ''),
        cover,
        chapter_id: String(w.chapterId || ''),
        chapter_title: chTitle,
        page,
        total_pages: total,
      };
    } catch {
      return null;
    }
  }

  function scheduleSave() {
    clearTimeout(saveTimer);
    saveTimer = setTimeout(async () => {
      const meta = getCurrentReaderMeta();
      if (!meta) return;
      try {
        await api('/api/history', { method: 'POST', body: JSON.stringify(meta) });
      } catch {}
    }, 700);
  }

  function ensureView() {
    const main = document.getElementById('mainContent');
    if (!main) return null;
    let v = document.getElementById('historyView');
    if (v) return v;
    v = document.createElement('section');
    v.id = 'historyView';
    v.hidden = true;
    v.innerHTML =
      '<div class="heading"><div><h1>阅读历史</h1></div><button type="button" id="rhClearAll" class="quiet">清空历史</button></div><div class="rh-list" id="rhList"></div>';
    main.append(v);
    v.querySelector('#rhClearAll').onclick = async () => {
      if (!confirm('确定清空当前账号的全部阅读历史？')) return;
      await api('/api/history', { method: 'DELETE' });
      loadHistoryView();
    };
    return v;
  }

  async function loadHistoryView() {
    const v = ensureView();
    if (!v) return;
    const list = v.querySelector('#rhList');
    list.innerHTML = '<p class="muted">正在加载阅读历史…</p>';
    try {
      const d = await api('/api/history');
      const items = d.items || [];
      list.replaceChildren();
      if (!items.length) {
        list.innerHTML =
          '<p class="muted" style="text-align:center;padding:32px">当前账号暂无阅读历史，打开漫画阅读后会自动记录。</p>';
        return;
      }
      for (const it of items) {
        const row = document.createElement('div');
        row.className = 'rh-item';
        if (it.cover) {
          const im = document.createElement('img');
          im.className = 'rh-cover';
          im.src = it.cover;
          im.alt = '';
          row.append(im);
        }
        const info = document.createElement('div');
        info.className = 'rh-info';
        const t = document.createElement('div');
        t.className = 'rh-title';
        t.textContent = it.title;
        const m = document.createElement('div');
        m.className = 'rh-meta';
        m.textContent = [
          '上次看到：' + (it.chapter_title || '第 1 话'),
          '第 ' + it.page + '/' + it.total_pages + ' 页',
          fmtTime(it.updated_at),
        ]
          .filter(Boolean)
          .join(' · ');
        info.append(t, m);
        const acts = document.createElement('div');
        acts.className = 'rh-acts';
        const go = document.createElement('button');
        go.type = 'button';
        go.textContent = '继续阅读';
        go.onclick = () => {
          if (it.source && it.work_id && typeof homeAdapters !== 'undefined' && homeAdapters[it.source]) {
            homeAdapters[it.source].preview({
              id: it.work_id,
              title: it.title,
              thumb: it.cover,
              source: it.source,
            });
          } else {
            const tab = document.getElementById('searchTab');
            if (tab) tab.click();
            const gq = document.getElementById('globalQuery');
            if (gq) gq.value = it.title;
            document
              .getElementById('globalSearchForm')
              ?.dispatchEvent(new Event('submit', { cancelable: true }));
          }
        };
        const del = document.createElement('button');
        del.type = 'button';
        del.className = 'quiet';
        del.textContent = '删除';
        del.onclick = async () => {
          await api('/api/history/' + it.work_key, { method: 'DELETE' });
          loadHistoryView();
        };
        acts.append(go, del);
        row.append(info, acts);
        list.append(row);
      }
    } catch (e) {
      list.innerHTML = '<p class="muted">加载失败：' + (e.message || '') + '</p>';
    }
  }

  function mountTab() {
    const nav = document.querySelector('.sidebar-nav');
    if (!nav || document.getElementById('historyTab')) return;
    const btn = document.createElement('button');
    btn.id = 'historyTab';
    btn.type = 'button';
    btn.title = '阅读历史';
    btn.innerHTML = '<svg class="icon"><use href="#i-book"/></svg><span>历史</span>';
    btn.addEventListener('click', () => {
      const main = document.getElementById('mainContent');
      if (main) main.querySelectorAll(':scope > section').forEach((s) => (s.hidden = true));
      const v = ensureView();
      if (v) {
        v.hidden = false;
        loadHistoryView();
      }
    });
    nav.append(btn);
    document
      .querySelectorAll('.sidebar-nav button:not(#historyTab), #settingsTab, #adminTab')
      .forEach((nb) => {
        nb.addEventListener('click', () => {
          const v = document.getElementById('historyView');
          if (v) v.hidden = true;
        });
      });
  }

  // Hook reader changes
  const prog = document.getElementById('readerProgress');
  if (prog) {
    prog.addEventListener('input', scheduleSave);
    prog.addEventListener('change', scheduleSave);
  }
  const rp = document.getElementById('readerPages');
  if (rp) new MutationObserver(() => scheduleSave()).observe(rp, { childList: true });
  const ch = document.getElementById('readerChapter');
  if (ch) ch.addEventListener('change', scheduleSave);

  mountTab();

  // Auto-resume last chapter & page (instant memory + localStorage + PostgreSQL sync, supports ALL sites incl. MangaDex)
  const LS_KEY = 'rman_resume_v1';
  let rhByKey = new Map(),
    rhByTitle = new Map(),
    pendingResumePage = 0,
    pendingResumeTitle = '',
    pendingMdChapterId = '';

  function loadLocalResume() {
    try {
      const arr = JSON.parse(localStorage.getItem(LS_KEY) || '[]');
      for (const it of arr) putResumeItem(it, false);
    } catch {}
  }
  function saveLocalResume() {
    try {
      const arr = Array.from(rhByTitle.values()).slice(0, 200);
      localStorage.setItem(LS_KEY, JSON.stringify(arr));
    } catch {}
  }
  function putResumeItem(it, persist = true) {
    if (!it) return;
    if (it.source && it.work_id) rhByKey.set((it.source + ':' + it.work_id).toLowerCase(), it);
    if (it.title) rhByTitle.set(String(it.title).split(' · ')[0].trim().toLowerCase(), it);
    if (persist) saveLocalResume();
  }

  async function syncHistoryCache() {
    try {
      const d = await api('/api/history');
      for (const it of d.items || []) putResumeItem(it, false);
      saveLocalResume();
    } catch {}
  }

  function lookupHistory(x) {
    if (!x) return null;
    const k = ((x.source || '') + ':' + (x.id || x.work_id || '')).toLowerCase();
    if (rhByKey.has(k)) return rhByKey.get(k);
    const t = String(x.title || '')
      .split(' · ')[0]
      .trim()
      .toLowerCase();
    if (t && rhByTitle.has(t)) return rhByTitle.get(t);
    return null;
  }

  // Save synchronously to memory + localStorage on every reader update & flush to server on close
  function recordInstant() {
    const m = getCurrentReaderMeta();
    if (m && m.title) putResumeItem(m, true);
  }
  const origScheduleSave = scheduleSave;
  scheduleSave = function () {
    recordInstant();
    origScheduleSave();
  };
  const readerDlg = document.getElementById('reader');
  if (readerDlg) {
    readerDlg.addEventListener('close', () => {
      const m = getCurrentReaderMeta();
      if (m && m.title) {
        putResumeItem(m, true);
        api('/api/history', { method: 'POST', body: JSON.stringify(m) }).catch(() => {});
      }
    });
  }

  // Wrap previewDong, previewBao, previewYy
  ['previewDong', 'previewBao', 'previewYy'].forEach((fnName) => {
    if (typeof window[fnName] !== 'function') return;
    const orig = window[fnName];
    window[fnName] = function (x, cid = null, known = null) {
      if (!cid) {
        const h = lookupHistory(x);
        if (h) {
          if (h.chapter_id) cid = h.chapter_id;
          if (h.page && h.page > 1) {
            pendingResumePage = h.page - 1;
            pendingResumeTitle = String(h.chapter_title || '');
          }
        }
      }
      return orig.call(this, x, cid, known);
    };
  });

  // Wrap previewMd (MangaDex)
  if (typeof window.previewMd === 'function') {
    const origMd = window.previewMd;
    window.previewMd = function (x) {
      const h = lookupHistory(x);
      if (h) {
        pendingMdChapterId = String(h.chapter_id || '');
        if (h.page && h.page > 1) {
          pendingResumePage = h.page - 1;
          pendingResumeTitle = String(h.chapter_title || '');
        }
      }
      return origMd.call(this, x);
    };
  }

  // After reader renders pages, switch MangaDex chapter if needed, then jump to pendingResumePage
  const rpResume = document.getElementById('readerPages');
  if (rpResume) {
    new MutationObserver(() => {
      if (typeof readerWork === 'undefined' || !readerWork) return;
      if (pendingMdChapterId && readerWork.mdPreview && Array.isArray(readerWork.mdChapterChoices)) {
        const idx = readerWork.mdChapterChoices.findIndex((c) => String(c.id) === pendingMdChapterId);
        const needSwitch = idx >= 0 && String(readerWork.chapterId) !== pendingMdChapterId;
        pendingMdChapterId = '';
        if (needSwitch) {
          const sel = document.getElementById('readerChapter');
          if (sel) {
            sel.value = String(idx);
            sel.dispatchEvent(new Event('change'));
            return;
          }
        }
      }
      if (pendingResumePage > 0 && typeof goReaderPage === 'function') {
        const target = Math.min(pendingResumePage, Math.max(0, (readerWork.pages || 1) - 1));
        const chLabel = pendingResumeTitle;
        pendingResumePage = 0;
        pendingResumeTitle = '';
        setTimeout(() => {
          try {
            goReaderPage(target, false, false);
            if (typeof notice === 'function')
              notice(
                '已续读至上次位置：' + (chLabel ? chLabel + ' · ' : '') + '第 ' + (target + 1) + ' 页',
              );
          } catch {}
        }, 180);
      }
    }).observe(rpResume, { childList: true });
  }

  loadLocalResume();
  syncHistoryCache();

  // readerScrollSave: save progress during scroll reading and right before clicking Close
  const rEl = document.getElementById('reader');
  if (rEl) {
    let scT = 0;
    rEl.addEventListener(
      'scroll',
      () => {
        clearTimeout(scT);
        scT = setTimeout(() => scheduleSave(), 300);
      },
      { passive: true },
    );
  }
  const closeBtn = document.getElementById('closeReader');
  if (closeBtn) {
    closeBtn.addEventListener(
      'click',
      () => {
        const m = getCurrentReaderMeta();
        if (m && m.title) {
          putResumeItem(m, true);
          api('/api/history', { method: 'POST', body: JSON.stringify(m) }).catch(() => {});
        }
      },
      true,
    );
  }

  document.addEventListener(
    'keydown',
    (e) => {
      if (e.key === 'Escape' && document.getElementById('reader')?.open) {
        const m = getCurrentReaderMeta();
        if (m && m.title) {
          putResumeItem(m, true);
          api('/api/history', { method: 'POST', body: JSON.stringify(m) }).catch(() => {});
        }
      }
    },
    true,
  );
})();
