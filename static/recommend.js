(() => {
  function notify(msg) {
    try {
      if (typeof notice === 'function') {
        notice(msg);
        return;
      }
    } catch {}
    console.log('[rec]', msg);
  }

  async function sendEvent(event_type, info) {
    if (!info?.title) return false;
    try {
      const d = await api('/api/behavior/event', {
        method: 'POST',
        body: JSON.stringify({ ...info, event_type }),
      });
      return d?.ok === true;
    } catch {
      return false;
    }
  }

  // 1. Homepage "为你推荐" strip
  let recGen = 0;
  async function loadRecommendations(forceRefresh = false) {
    const gen = ++recGen;
    const homeView = document.getElementById('homeView');
    const sections = document.getElementById('homeSections');
    if (!homeView || !sections || homeView.hidden) return;
    let d;
    try {
      const qs = new URLSearchParams();
      if (typeof r18Mode !== 'undefined' && r18Mode) qs.set('r18', '1');
      if (forceRefresh) qs.set('refresh', '1');
      d = await api('/api/recommendations' + (qs.toString() ? '?' + qs.toString() : ''));
    } catch {
      return;
    }
    if (gen !== recGen) return;
    const items = d?.items || [];
    const existing = document.getElementById('recSection');
    if (!items.length) {
      if (existing) existing.remove();
      return;
    }

    const sec = existing || document.createElement('section');
    sec.id = 'recSection';
    sec.className = 'rec-section';
    sec.innerHTML =
      '<div class="rec-head"><div><h2>为你推荐</h2><span>' +
      (d.personalized ? '结合停留时长、标签权重与探索偏好' : '热门精选 · 多浏览收藏后自动个性化') +
      '</span></div><button type="button" class="quiet rec-refresh-btn">换一批</button></div><div class="rec-grid"></div>';
    sec.querySelector('.rec-refresh-btn').onclick = () => loadRecommendations(true);
    const grid = sec.querySelector('.rec-grid');

    for (const it of items) {
      const card = document.createElement('div');
      card.className = 'rec-card';
      const open = () => {
        sendEvent('click', it);
        if (typeof window.openWorkDetail === 'function')
          window.openWorkDetail({
            id: it.id,
            title: it.title,
            author: it.author,
            cover: it.cover,
            tags: it.tags,
            r18: it.r18,
          });
      };
      if (it.cover) {
        const im = document.createElement('img');
        im.className = 'rec-cover';
        im.loading = 'lazy';
        im.src = it.cover;
        im.alt = it.title;
        im.onclick = open;
        card.append(im);
      }
      const t = document.createElement('div');
      t.className = 'rec-title';
      t.textContent = it.title;
      t.onclick = open;
      const meta = document.createElement('div');
      meta.className = 'rec-meta';
      const author = document.createElement('span');
      author.textContent = it.author || '精选';
      const label = document.createElement('span');
      label.className = 'rec-match';
      label.textContent = it.exploration ? '探索' : d.personalized ? '偏好推荐' : '热门精选';
      meta.append(author, label);
      const reason = document.createElement('div');
      reason.className = 'rec-reason';
      reason.textContent = it.reason || '';

      const acts = document.createElement('div');
      acts.className = 'rec-acts';
      const bLike = document.createElement('button');
      bLike.type = 'button';
      bLike.className = 'quiet';
      bLike.textContent = '喜欢';
      bLike.onclick = async () => {
        if (await sendEvent('like', it)) {
          bLike.disabled = true;
          notify('已记入偏好：' + it.title);
        } else notify('偏好没有保存，请重试');
      };
      const bNo = document.createElement('button');
      bNo.type = 'button';
      bNo.className = 'quiet';
      bNo.textContent = '不感兴趣';
      bNo.onclick = async () => {
        if (await sendEvent('dislike', it)) {
          card.remove();
          notify('这部作品已降权');
        } else notify('偏好没有保存，请重试');
      };
      const bBlk = document.createElement('button');
      bBlk.type = 'button';
      bBlk.className = 'quiet';
      bBlk.textContent = '屏蔽';
      bBlk.onclick = async () => {
        if (await sendEvent('block', it)) {
          card.remove();
          notify('已屏蔽：' + it.title);
        } else notify('没有屏蔽成功，请重试');
      };
      acts.append(bLike, bNo, bBlk);

      const more = document.createElement('details'),
        summary = document.createElement('summary');
      summary.textContent = '···';
      summary.setAttribute('aria-label', '推荐原因与偏好');
      more.append(summary, reason, acts);
      card.append(t, meta, more);
      grid.append(card);
    }
    if (!existing) homeView.querySelector('.home-heading')?.after(sec);
    homeView.dispatchEvent(new Event('shelf-ready'));
  }

  // 2. Settings: "我的阅读偏好" control panel
  async function mountPrefPanel() {
    const settings = document.getElementById('settingsView');
    if (!settings || document.getElementById('prefCard')) return;
    const card = document.createElement('div');
    card.id = 'prefCard';
    card.className = 'pref-card';
    card.innerHTML = `
   <h2>我的阅读偏好</h2>
   <div class="pref-row">
    <span>符合口味</span>
    <input type="range" id="prefExplore" class="pref-slider" min="0" max="100" value="20">
    <span>探索未知 (<strong id="prefExploreVal">20%</strong>)</span>
   </div>
   <div class="pref-row">
    <input type="text" id="prefPreferredTags" aria-label="偏好标签" placeholder="偏好标签（用逗号分隔）">
    <input type="text" id="prefExcludedTags" aria-label="排除标签" placeholder="排除标签（用逗号分隔，例如：恐怖, 虐心）">
    <button type="button" id="prefSave">保存偏好</button>
    <button type="button" id="prefClear" class="quiet">清空推荐画像</button>
   </div>`;
    settings.append(card);

    const slider = card.querySelector('#prefExplore');
    const valEl = card.querySelector('#prefExploreVal');
    slider.addEventListener('input', () => {
      valEl.textContent = slider.value + '%';
    });

    try {
      const d = await api('/api/interests');
      slider.value = Math.round((d.explore_ratio ?? 0.2) * 100);
      valEl.textContent = slider.value + '%';
      card.querySelector('#prefPreferredTags').value = (d.preferred_tags || []).join(', ');
      card.querySelector('#prefExcludedTags').value = (d.excluded_tags || []).join(', ');
    } catch {}

    card.querySelector('#prefSave').addEventListener('click', async () => {
      try {
        const split = (id) =>
          card
            .querySelector(id)
            .value.split(/[,，]/)
            .map((s) => s.trim())
            .filter(Boolean);
        await api('/api/interests', {
          method: 'POST',
          body: JSON.stringify({
            explore_ratio: Number(slider.value) / 100,
            preferred_tags: split('#prefPreferredTags'),
            excluded_tags: split('#prefExcludedTags'),
          }),
        });
        notify('阅读偏好已保存');
        loadRecommendations();
      } catch (e) {
        notify(e.message);
      }
    });

    card.querySelector('#prefClear').addEventListener('click', async () => {
      if (!confirm('确定清空你的推荐偏好与行为记录？')) return;
      try {
        await api('/api/interests', { method: 'POST', body: JSON.stringify({ clear: true }) });
        slider.value = '20';
        valEl.textContent = '20%';
        card.querySelector('#prefPreferredTags').value = '';
        card.querySelector('#prefExcludedTags').value = '';
        notify('已清空推荐画像');
        loadRecommendations();
      } catch (e) {
        notify(e.message);
      }
    });
  }

  // 3. Passive behavior tracking on card clicks / favorites
  document.addEventListener(
    'click',
    (e) => {
      const card = e.target.closest('.home-card,.card');
      if (!card) return;
      const open = e.target.closest('.home-card-open,.cover,.wc-open-btn');
      const fav = e.target.closest('[data-work-favorite]');
      if (!open && !fav) return;
      const title = (card.querySelector('.home-card-title,.title')?.textContent || '').trim();
      const author = (card.querySelector('.home-card-author,.author')?.textContent || '').trim();
      const cover = card.querySelector('img')?.getAttribute('src') || '';
      if (!title) return;
      const key = card.querySelector('[data-work-favorite]')?.dataset.workFavorite || '';
      const slash = key.indexOf('/');
      const source = slash >= 0 ? key.slice(0, slash) : '';
      const work_id = slash >= 0 ? key.slice(slash + 1) : '';
      const info = {
        title,
        author,
        cover,
        source,
        work_id,
        r18: typeof r18Mode !== 'undefined' && r18Mode,
      };
      if (fav) {
        // The existing favorite handler updates aria-pressed only after its
        // successful API response. An attempted add/removal isn't a new favorite.
        if (fav.getAttribute('aria-pressed') !== 'false') return;
        const observer = new MutationObserver(() => {
          if (fav.getAttribute('aria-pressed') === 'true') {
            observer.disconnect();
            clearTimeout(timeout);
            sendEvent('favorite', info);
          }
        });
        observer.observe(fav, { attributes: true, attributeFilter: ['aria-pressed'] });
        const timeout = setTimeout(() => observer.disconnect(), 10000);
      } else if (open) {
        sendEvent('click', info);
      }
    },
    true,
  );

  // Trigger on init and home tab clicks
  const homeTab = document.getElementById('homeTab');
  if (homeTab) homeTab.addEventListener('click', () => setTimeout(loadRecommendations, 250));
  const setTab = document.getElementById('settingsTab');
  if (setTab) setTab.addEventListener('click', () => mountPrefPanel());

  setTimeout(() => {
    loadRecommendations();
    mountPrefPanel();
  }, 600);

  // 3. Active Dwell-Time Tracker (Reader + Detail Dialog + Page/Site Section)
  (function startDwellTracker() {
    let readerActiveSec = 0,
      lastReaderTitle = '',
      readerMeta = null;
    let dlgActiveSec = 0,
      dlgMeta = null;
    let secActiveSec = 0,
      lastSection = '';

    function getReaderWorkMeta() {
      try {
        if (typeof readerWork === 'undefined' || !readerWork) return null;
        const w = readerWork;
        const title = (w.title || document.getElementById('readerTitle')?.textContent || '')
          .split(' · ')[0]
          .trim();
        if (!title) return null;
        const src =
          w.dongManga?.source ||
          w.source ||
          (w.baoPreview
            ? 'baozimh'
            : w.yyPreview
              ? 'yymanhua'
              : w.mdPreview
                ? 'mangadex'
                : w.jmPreview
                  ? 'jm'
                  : '');
        const author =
          w.dongManga?.author ||
          w.baoManga?.author ||
          w.yyManga?.author ||
          w.mdManga?.author ||
          w.author ||
          '';
        const tags =
          w.dongManga?.tags || w.baoManga?.tags || w.yyManga?.tags || w.mdManga?.tags || w.tags || [];
        return {
          title,
          source: src,
          author,
          tags: Array.isArray(tags) ? tags : [],
          work_id: String(
            w.dongManga?.id || w.baoManga?.id || w.yyManga?.id || w.mdManga?.id || w.id || '',
          ),
        };
      } catch {
        return null;
      }
    }

    function flushReaderDwell() {
      if (readerMeta && readerActiveSec >= 8) {
        sendEvent('read_dwell', { ...readerMeta, dwell_seconds: readerActiveSec });
      }
      readerActiveSec = 0;
    }

    function flushDlgDwell() {
      if (dlgMeta && dlgActiveSec >= 6) {
        sendEvent('view_dwell', { ...dlgMeta, dwell_seconds: dlgActiveSec });
      }
      dlgActiveSec = 0;
    }

    function flushSecDwell() {
      if (lastSection && secActiveSec >= 15) {
        sendEvent('section_dwell', {
          title: lastSection,
          source: lastSection,
          tags: [lastSection],
          dwell_seconds: secActiveSec,
        });
      }
      secActiveSec = 0;
    }

    setInterval(() => {
      if (document.hidden) return;
      // Track active reader dwell
      const reader = document.getElementById('reader');
      if (reader && reader.open) {
        const m = getReaderWorkMeta();
        if (m) {
          if (m.title !== lastReaderTitle) {
            flushReaderDwell();
            lastReaderTitle = m.title;
            readerMeta = m;
          }
          readerActiveSec += 5;
          if (readerActiveSec >= 45) {
            flushReaderDwell();
          }
        }
      } else if (readerActiveSec > 0) {
        flushReaderDwell();
        lastReaderTitle = '';
        readerMeta = null;
      }

      // Track detail modal dwell
      const dlg = document.getElementById('wcDialog');
      if (dlg && dlg.open) {
        const t = (dlg.querySelector('.wc-title')?.textContent || '').trim();
        const au = (dlg.querySelector('.wc-subtitle')?.textContent || '').trim();
        const tags = Array.from(dlg.querySelectorAll('.wc-tag'))
          .map((e) => e.textContent.trim())
          .filter(Boolean);
        if (t) {
          if (!dlgMeta || dlgMeta.title !== t) {
            flushDlgDwell();
            dlgMeta = { title: t, author: au, tags };
          }
          dlgActiveSec += 5;
        }
      } else if (dlgActiveSec > 0) {
        flushDlgDwell();
        dlgMeta = null;
      }

      // Track current active section/site dwell
      const activeSite =
        typeof homeSource !== 'undefined' && !document.getElementById('homeView')?.hidden
          ? 'site:' + homeSource
          : !document.getElementById('rankView')?.hidden
            ? 'rank:' + (document.getElementById('rankSource')?.value || '')
            : '';
      if (activeSite) {
        if (activeSite !== lastSection) {
          flushSecDwell();
          lastSection = activeSite;
        }
        secActiveSec += 5;
        if (secActiveSec >= 60) {
          flushSecDwell();
        }
      }
    }, 5000);

    window.addEventListener('beforeunload', () => {
      flushReaderDwell();
      flushDlgDwell();
      flushSecDwell();
    });
  })();
})();
