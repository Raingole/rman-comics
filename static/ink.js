(() => {
  const get = (id) => document.getElementById(id),
    nav = document.querySelector('.sidebar-nav'),
    home = get('homeView');
  const button = (text, fn) => {
    const b = document.createElement('button');
    b.type = 'button';
    b.textContent = text;
    b.onclick = fn;
    b.className = 'quiet';
    return b;
  };
  const toggle = button('☰', () => {
    document.body.classList.toggle('compact');
    toggle.setAttribute('aria-expanded', String(!document.body.classList.contains('compact')));
  });
  toggle.id = 'foldNav';
  toggle.setAttribute('aria-label', '切换侧栏');
  document.querySelector('.rman-nav-row').prepend(toggle);
  const extra = button('更多', () => {
    nav.classList.toggle('expanded');
    extra.setAttribute('aria-expanded', String(nav.classList.contains('expanded')));
  });
  extra.id = 'extraNav';
  nav.append(extra);
  nav.addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b || b === extra) return;
    nav.classList.remove('expanded');
    extra.setAttribute('aria-expanded', 'false');
    if (b.id === 'historyTab' || b.id === 'renderQueueTab') {
      for (const x of nav.querySelectorAll('button')) x.classList.toggle('active', x === b);
      get(b.id === 'historyTab' ? 'renderQueueView' : 'historyView')?.setAttribute('hidden', '');
    } else for (const id of ['historyTab', 'renderQueueTab']) get(id)?.classList.remove('active');
    window.scrollTo(0, 0);
  });
  document.addEventListener('click', (e) => {
    if (!nav.contains(e.target)) nav.classList.remove('expanded');
  });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') nav.classList.remove('expanded');
    if (
      (e.ctrlKey || e.metaKey) &&
      e.key.toLowerCase() === 'k' &&
      !get('app').hidden &&
      !document.querySelector('dialog[open]')
    ) {
      e.preventDefault();
      get('searchTab').click();
      setTimeout(
        () => document.querySelector('#searchView input:not([type=checkbox]):not([hidden])')?.focus(),
        100,
      );
    }
  });
  const hero = home.querySelector('.home-heading'),
    heading = hero.querySelector('h1'),
    kicker = hero.querySelector('p');
  const line = document.createElement('div'),
    actions = document.createElement('div');
  actions.className = 'inkActions';
  line.className = 'inkMeta';
  const start = button('浏览排行', () => get('rankTab').click()),
    history = button('阅读历史', () => get('historyTab').click());
  actions.append(start, history);
  heading.after(line, actions);
  const cover = new Image(),
    fog = new Image(),
    flip = document.createElement('div');
  cover.className = 'shelfCover';
  fog.className = 'shelfFog';
  flip.className = 'shelfSwitch';
  cover.alt = '';
  fog.alt = '';
  hero.append(fog, cover, flip);
  let seq = 0,
    books = [],
    pos = 0;
  function clearArt() {
    cover.removeAttribute('src');
    fog.removeAttribute('src');
  }
  cover.onerror = clearArt;
  cover.onclick = () => start.click();
  function display(i) {
    pos = (i + books.length) % books.length;
    const it = books[pos];
    clearArt();
    flip.replaceChildren();
    if (!it) return;
    if (it.cover?.startsWith('/api/')) cover.src = fog.src = it.cover;
    heading.textContent = it.title;
    kicker.textContent = it.rec ? '为你推荐' : '最近阅读　/　' + it.source;
    line.textContent = it.rec
      ? it.author
      : [it.chapter_title, it.page ? '第 ' + it.page + ' / ' + it.total_pages + ' 页' : '']
          .filter(Boolean)
          .join('　·　');
    start.textContent = it.rec ? '查看作品' : '▶　继续阅读';
    start.onclick = it.rec
      ? () => it.rec.click()
      : () =>
          homeAdapters[it.source].preview({
            id: it.work_id,
            title: it.title,
            thumb: it.cover,
            source: it.source,
          });
    if (books.length > 1)
      for (const delta of [-1, 1]) {
        const b = button(delta < 0 ? '‹' : '›', () => display(pos + delta));
        b.setAttribute('aria-label', delta < 0 ? '上一部' : '下一部');
        flip.append(b);
      }
  }
  function fallback() {
    if (books.length && !books[0].rec) return;
    books = Array.from(document.querySelectorAll('#recSection .rec-card'))
      .slice(0, 5)
      .map((card) => ({
        title: card.querySelector('.rec-title').textContent,
        rec: card.querySelector('.rec-title'),
        author: card.querySelector('.rec-meta span')?.textContent || '',
        cover: card.querySelector('img')?.getAttribute('src'),
      }));
    display(0);
  }
  home.addEventListener('shelf-ready', fallback);
  async function refresh() {
    if (home.hidden || get('app').hidden) return;
    const request = ++seq;
    books = [];
    clearArt();
    flip.replaceChildren();
    heading.textContent = '发现作品';
    kicker.textContent = 'R漫　/　私人漫画库';
    line.textContent = '';
    start.textContent = '浏览排行';
    start.onclick = () => get('rankTab').click();
    try {
      const data = await api('/api/history');
      if (request !== seq) return;
      books = (data.items || []).filter((i) => i.work_id && homeAdapters[i.source]?.preview).slice(0, 5);
      if (books.length) display(0);
      else fallback();
    } catch {
      if (request === seq) fallback();
    }
  }
  const watch = new MutationObserver(refresh);
  for (const node of [home, get('app')])
    watch.observe(node, { attributes: true, attributeFilter: ['hidden'] });
  get('reader').addEventListener('close', () => setTimeout(refresh, 800));
  refresh();
  const reader = get('reader'),
    tools = reader.querySelector('.reader-actions');
  const more = button('更多', () => {
    tools.classList.toggle('unfold');
    more.setAttribute('aria-expanded', String(tools.classList.contains('unfold')));
  });
  more.id = 'moreRead';
  get('closeReader').before(more);
  reader.addEventListener('close', () => tools.classList.remove('unfold'));
  const rank = get('rankView');
  if (rank) {
    const tag = rank.querySelector('button[type=submit]');
    if (tag?.textContent === '向量搜索') tag.textContent = '智能搜索';
  }
})();
