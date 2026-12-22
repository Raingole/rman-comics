(() => {
  const FAV_TEXTS = new Set(['收藏', '已收藏', '取消收藏']);

  function ensureDialog() {
    let dlg = document.getElementById('aiSummaryDialog');
    if (dlg) return dlg;
    dlg = document.createElement('dialog');
    dlg.id = 'aiSummaryDialog';
    dlg.setAttribute('aria-label', 'AI 一段话总结');
    dlg.innerHTML =
      '<div class="ai-dlg-head"><span class="ai-dlg-title" id="aiDlgTitle"></span><button type="button" class="quiet" id="aiDlgClose">关闭</button></div><div class="ai-dlg-body" id="aiDlgBody"></div><div class="ai-dlg-meta" id="aiDlgMeta"></div>';
    document.body.append(dlg);
    dlg.querySelector('#aiDlgClose').addEventListener('click', () => dlg.close());
    dlg.addEventListener('click', (e) => {
      if (e.target === dlg) dlg.close();
    });
    return dlg;
  }

  async function openSummaryPopup(info) {
    if (!info.title) return;
    const dlg = ensureDialog();
    const titleEl = dlg.querySelector('#aiDlgTitle');
    const bodyEl = dlg.querySelector('#aiDlgBody');
    const metaEl = dlg.querySelector('#aiDlgMeta');
    titleEl.textContent = info.title;
    bodyEl.textContent = '正在联网搜索资料并生成一段话总结…';
    metaEl.textContent = '';
    if (!dlg.open) dlg.showModal();
    try {
      const d = await api('/api/ai/summary', {
        method: 'POST',
        body: JSON.stringify(info),
      });
      if (titleEl.textContent !== info.title) return;
      bodyEl.textContent = d.summary || '暂无总结';
      metaEl.textContent = 'AI 一段话总结 · ' + (d.cached ? '已缓存' : d.model || 'AI');
    } catch (e) {
      if (titleEl.textContent !== info.title) return;
      bodyEl.textContent = '生成失败：' + (e.message || '请稍后重试');
    }
  }

  function injectButtons() {
    // 1. Homepage shelf cards (.home-card)
    for (const card of document.querySelectorAll('.home-card')) {
      if (card.dataset.aiSumBound) continue;
      const fav = card.querySelector('.home-favorite');
      if (!fav) continue;
      card.dataset.aiSumBound = '1';
      const row = document.createElement('div');
      row.className = 'ai-fav-row';
      const sumBtn = document.createElement('button');
      sumBtn.type = 'button';
      sumBtn.className = 'home-favorite quiet ai-sum-btn';
      sumBtn.textContent = '总结';
      sumBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        const title = (card.querySelector('.home-card-title')?.textContent || '').trim();
        const author = (card.querySelector('.home-card-author')?.textContent || '').trim();
        openSummaryPopup({ title, author, tags: [] });
      });
      fav.replaceWith(row);
      row.append(fav, sumBtn);
    }

    // 2. Search / Rank / Library cards (.card)
    for (const card of document.querySelectorAll('.card')) {
      if (card.dataset.aiSumBound) continue;
      const body = card.querySelector('.card-body') || card;
      const btns = Array.from(body.querySelectorAll('button'));
      const fav = btns.find((b) => FAV_TEXTS.has((b.textContent || '').trim()));
      if (!fav) continue;
      card.dataset.aiSumBound = '1';
      const sumBtn = document.createElement('button');
      sumBtn.type = 'button';
      sumBtn.className = 'quiet ai-sum-btn';
      sumBtn.textContent = '总结';
      sumBtn.addEventListener('click', (e) => {
        e.stopPropagation();
        const title = (card.querySelector('.title')?.textContent || '').trim();
        const author = (card.querySelector('.author')?.textContent || '').trim();
        const tags = Array.from(card.querySelectorAll('.tag'))
          .map((t) => t.textContent.trim())
          .filter(Boolean);
        openSummaryPopup({ title, author, tags });
      });
      fav.after(sumBtn);
    }
  }

  new MutationObserver(() => injectButtons()).observe(document.body, { childList: true, subtree: true });
  injectButtons();
})();
