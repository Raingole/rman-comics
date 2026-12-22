(() => {
  // 1. Allow ALL logged-in accounts to toggle R18 via the 5-click brand logo
  window.__canR18 = true;

  // 2. Automatically pass X-R18-Mode header on all same-origin fetch() calls when r18Mode is ON
  const origFetch = window.fetch;
  window.fetch = function (input, init) {
    try {
      const r18On = typeof r18Mode !== 'undefined' && !!r18Mode;
      const url = typeof input === 'string' ? input : (input && input.url) || '';
      if (r18On && url.startsWith('/api/')) {
        init = Object.assign({}, init);
        const h = new Headers(init.headers || {});
        h.set('X-R18-Mode', '1');
        init.headers = h;
      }
    } catch {}
    return origFetch.call(this, input, init);
  };

  // 3. Frontend DOM-level safety net when R18 mode is OFF
  const R18_RE =
    /\br[\s_-]?18g?\b|\b18\s*[+＋禁]|\bnsfw\b|\bhentai\b|\bporn|\berotica|\buncensored\b|\bahegao\b|\bpaizuri\b|\bfutanari\b|\bnetorare\b|\bntr\b|\bbondage\b|\bbdsm\b|成人向|成年コミック|工口|里番|无修正|無修正|调教|調教|凌辱|陵辱|催眠|牛头人|痴汉|颜射|中出|乳交|足交|口交|自慰|高潮|母乳|榨精|精液|淫纹|肉便器|性奴|破处|乱伦|性交|强暴|轮奸|群交|阿黑颜|エロ|アダルト|フェラ|パイズリ|まんこ|ちんこ|19금|성인/i;

  function enforceDomR18() {
    if (typeof r18Mode !== 'undefined' && r18Mode) {
      document.querySelectorAll('[data-r18-hidden="1"]').forEach((el) => {
        el.style.display = '';
        delete el.dataset.r18Hidden;
      });
      return;
    }
    document.querySelectorAll('.card, .home-card, .rec-card, .rh-item').forEach((el) => {
      const txt = el.textContent || '';
      if (R18_RE.test(txt)) {
        el.style.display = 'none';
        el.dataset.r18Hidden = '1';
      }
    });
  }

  let t = 0;
  new MutationObserver(() => {
    clearTimeout(t);
    t = setTimeout(enforceDomR18, 120);
  }).observe(document.body || document.documentElement, { childList: true, subtree: true });
  // MutationObserver handles DOM updates without 2s polling
})();
