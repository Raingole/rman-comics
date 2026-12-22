(() => {
  const extraCache = new Map();

  function getActiveSourceId() {
    try {
      if (typeof homeSource === 'string' && homeSource) return homeSource;
    } catch {}
    return '';
  }

  async function loadMoreForSection(srcId, secCfg, rail) {
    const cacheKey = srcId + ':' + secCfg.id;
    let extraItems = extraCache.get(cacheKey);
    if (!extraItems) {
      extraItems = [];
      for (const page of [2, 3]) {
        try {
          const params = new URLSearchParams({ ...secCfg.params, page });
          const d = await api(secCfg.path + '?' + params);
          const list = d.items || [];
          if (!list.length) break;
          extraItems.push(...list);
          if (!d.more) break;
        } catch {
          break;
        }
      }
      extraCache.set(cacheKey, extraItems);
    }
    if (!rail.isConnected || getActiveSourceId() !== srcId) return;

    const seen = new Set(
      Array.from(rail.querySelectorAll('.home-card-title')).map((el) => (el.textContent || '').trim()),
    );
    let added = 0;
    for (const x of extraItems) {
      const title = (x.title || '').trim();
      if (!title || seen.has(title)) continue;
      if (typeof isR18Item === 'function' && typeof r18Mode !== 'undefined' && !r18Mode && isR18Item(x))
        continue;
      seen.add(title);
      try {
        if (typeof homeCard === 'function') {
          rail.append(homeCard(srcId, x));
          added++;
        }
      } catch {}
      if (added >= 24) break;
    }
  }

  function enhanceHome() {
    const sections = document.getElementById('homeSections');
    if (!sections) return;
    const srcId = getActiveSourceId();
    if (!srcId) return;
    const sources = typeof homeSources !== 'undefined' && Array.isArray(homeSources) ? homeSources : [];
    const cfg = sources.find((s) => s.id === srcId);
    if (!cfg || !Array.isArray(cfg.sections)) return;

    const secEls = Array.from(sections.querySelectorAll(':scope > .home-section'));
    secEls.forEach((secEl, idx) => {
      if (secEl.dataset.hlExpanded === srcId) return;
      const rail = secEl.querySelector('.home-rail');
      if (!rail || !rail.querySelector('.home-card')) return;
      const title = (secEl.querySelector('h2')?.textContent || '').trim();
      const secCfg = cfg.sections.find((s) => s.title === title) || cfg.sections[idx];
      if (!secCfg) return;
      secEl.dataset.hlExpanded = srcId;
      loadMoreForSection(srcId, secCfg, rail);
    });
  }

  const sections = document.getElementById('homeSections');
  if (sections) {
    let t = null;
    new MutationObserver(() => {
      clearTimeout(t);
      t = setTimeout(enhanceHome, 120);
    }).observe(sections, { childList: true, subtree: true });
    enhanceHome();
  }
})();
