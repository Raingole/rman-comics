const R18_SITES = new Set(['jm', 'yandere']);
const R18_TAG_RE =
  /(^|[\s_\-\[\(【（])(r-?18g?|18\+|nsfw|explicit|erotica|pornographic|hentai|smut|adult|成人|禁漫|无修|无修正|工口|里番|肉番|色情)($|[\s_\-\]\)】）])/i;
let r18Mode = localStorage.getItem('rman_r18') === '1';
const isR18Site = (s) => R18_SITES.has(s);
const isR18Item = (x) => {
  if (!x) return false;
  if (isR18Site(x.source)) return true;
  if (x.x_restrict || x.xRestrict || x.r18 || ['erotica', 'pornographic'].includes(x.contentRating))
    return true;
  if (R18_TAG_RE.test(String(x.title || ''))) return true;
  if (Array.isArray(x.tags) && x.tags.some((t) => R18_TAG_RE.test(String(t || '')))) return true;
  return false;
};
const filterR18 = (items) => (r18Mode ? items || [] : (items || []).filter((x) => !isR18Item(x)));
function syncR18UI() {
  for (const selId of ['source', 'rankSource']) {
    const sel = $(selId);
    if (!sel) continue;
    for (const o of sel.options) {
      const h = (!r18Mode || window.__canR18 === false) && isR18Site(o.value);
      o.hidden = selId !== 'rankSource' && h;
      o.disabled = h;
    }
    if (selId === 'rankSource') {
      const hint = $('rankRestriction');
      if (hint) hint.hidden = !Array.from(sel.options).some((o) => o.disabled);
    }
    if (sel.selectedOptions[0]?.disabled) {
      const first = Array.from(sel.options).find((o) => !o.disabled);
      if (first) sel.value = first.value;
    }
  }
  if (!r18Mode && isR18Site(homeSource)) homeSource = 'mangadex';
  // The startup call precedes registration of deferred search adapters.
  if (homeSources.length) syncGlobalSearchScope(homeSources);
  if (globalSearchRun?.r18 && !globalAllowsR18())
    startGlobalSearch(globalSearchRun.query, { reveal: false });
}
const BOORU_NAMES = { danbooru: 'Danbooru', yandere: 'Yande.re', safebooru: 'Safebooru' };
const isBooru = (s) => Object.prototype.hasOwnProperty.call(BOORU_NAMES, s);
const srcLabel = (s) =>
  s === 'lezhin'
    ? 'Lezhin US'
    : s === 'komiic'
      ? 'Komiic'
      : s === 'copymanga'
        ? '拷贝漫画'
        : s === 'jm'
          ? 'JMComic'
          : s === 'mangadex'
            ? 'MangaDex'
            : s === 'yymanhua'
              ? 'YY漫画'
              : s === 'baozimh'
                ? '包子漫画'
                : s === 'dongman'
                  ? '动漫啦'
                  : s === 'dm5'
                    ? 'DM5 动漫屋'
                    : BOORU_NAMES[s] || 'Pixiv';
const $ = (id) => document.getElementById(id);
let csrf = '',
  library = [],
  query = '',
  mode = 'title',
  page = 1,
  polling = null;
function notice(s) {
  $('notice').textContent = s;
  $('notice').hidden = false;
  clearTimeout(notice.timer);
  notice.timer = setTimeout(() => ($('notice').hidden = true), 3500);
}
async function api(path, opts = {}) {
  const sig =
    opts.signal ||
    (typeof AbortSignal !== 'undefined' && AbortSignal.timeout
      ? AbortSignal.timeout(
          /^\/api\/(?:ai\/|translate|summary|recognize-image|colorize)/.test(path) ? 90000 : 18000,
        )
      : undefined);
  const r = await fetch(path, {
    ...opts,
    signal: sig,
    mode: 'same-origin',
    credentials: 'same-origin',
    redirect: 'error',
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf, ...opts.headers },
  });
  let d;
  try {
    d = await r.json();
  } catch {
    throw Error(r.ok ? '响应格式异常' : '服务暂时繁忙，请稍后重试 (' + r.status + ')');
  }
  if (!r.ok) throw Error(d.error || '请求失败');
  return d;
}
function el(tag, cls, text) {
  let e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
function pixMedia(url) {
  return typeof url === 'string' && url.startsWith('/api/pixiv-media/')
    ? url
    : '/api/preview?url=' + encodeURIComponent(url || '');
}
const seenLibraryCards = new Set();
let libraryRevealObserver;
function revealLibraryCards(grid) {
  if (!('IntersectionObserver' in window) || matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  if (!libraryRevealObserver)
    libraryRevealObserver = new IntersectionObserver(
      (entries) => {
        for (const entry of entries)
          if (entry.isIntersecting) {
            const card = entry.target;
            card.classList.remove('reveal-pending');
            seenLibraryCards.add(card.dataset.workId);
            libraryRevealObserver.unobserve(card);
          }
      },
      { rootMargin: '80px 0px' },
    );
  requestAnimationFrame(() => {
    if (!grid.isConnected) return;
    for (const card of grid.querySelectorAll('.card')) {
      if (seenLibraryCards.has(card.dataset.workId)) continue;
      card.classList.add('reveal-pending');
      libraryRevealObserver.observe(card);
    }
  });
}
function view(which, { loadHomeBrowse = true } = {}) {
  if (which !== 'author' && location.hash.startsWith('#pixiv-user/'))
    history.replaceState(null, '', location.pathname + location.search);
  for (const [id, name] of [
    ['homeView', 'home'],
    ['workFavoritesView', 'workFavorites'],
    ['settingsView', 'settings'],
    ['libraryView', 'library'],
    ['searchView', 'search'],
    ['authorView', 'author'],
    ['followingView', 'following'],
    ['rankView', 'rank'],
  ])
    $(id).hidden = which !== name;
  for (const id of ['adminView', 'renderQueueView']) {
    const panel = $(id);
    if (panel) panel.hidden = true;
  }
  for (const [id, name] of [
    ['homeTab', 'home'],
    ['workFavoritesTab', 'workFavorites'],
    ['libraryTab', 'library'],
    ['searchTab', 'search'],
    ['followingTab', 'following'],
    ['rankTab', 'rank'],
    ['settingsTab', 'settings'],
  ])
    $(id).classList.toggle('active', which === name || (name === 'search' && which === 'author'));
  if (which === 'home' && loadHomeBrowse) loadHome();
  if (which === 'workFavorites') showWorkFavorites();
  if (which === 'library') loadLibrary();
  if (which === 'following') loadFollowing();
  if (which === 'rank') loadRank();
}
function grid(target, items, local) {
  if (local) libraryRevealObserver?.disconnect();
  let g = $(target);
  g.replaceChildren();
  if (!items.length) {
    g.append(el('div', 'empty', local ? '图库暂无匹配作品' : '没有找到匹配作品'));
    return;
  }
  for (const x of items) {
    let card = el('article', 'card'),
      img = el('img', 'cover');
    img.loading = 'lazy';
    img.alt = x.title;
    if (local) card.dataset.workId = x.id;
    img.src = local ? '/api/image/' + x.id + '/cover' : pixMedia(x.thumb);
    if (local) img.onclick = () => read(x);
    let body = el('div', 'card-body');
    body.append(
      el('div', 'title', x.title),
      el(
        'div',
        'author',
        x.source === 'jm'
          ? 'JMComic · ' + x.author
          : x.source === 'mangadex'
            ? 'MangaDex · ' + x.author
            : isBooru(x.source)
              ? BOORU_NAMES[x.source] + ' · ' + x.author
              : x.author + ' · UID ' + x.authorId,
      ),
      el('div', 'meta', (x.source === 'jm' ? '' : 'ID ') + x.id + ' · ' + x.pages + ' 页'),
    );

    let b = el(
      'button',
      '',
      local ? (x.progress ? '继续阅读 · 第 ' + (x.progress.page + 1) + ' 页' : '阅读') : '保存到图库',
    );
    b.onclick = () => (local ? read(x) : save(x.id));
    body.append(b);
    if (local && x.progress) {
      const restart = el('button', 'quiet', '从头阅读');
      restart.onclick = () => read({ ...x, progress: null });
      body.append(restart);
    }
    card.append(img, body);
    g.append(card);
  }
  if (local) revealLibraryCards(g);
}
function updateTagOptions() {
  let select = $('libraryTag'),
    current = select.value;
  let tags = [...new Set(library.flatMap((x) => (Array.isArray(x.tags) ? x.tags : [])))].sort((a, b) =>
    a.localeCompare(b, 'zh-CN'),
  );
  select.replaceChildren();
  let all = el('option', '', '全部标签');
  all.value = '';
  select.append(all);
  for (let tag of tags) {
    let opt = el('option', '', tag);
    opt.value = tag;
    select.append(opt);
  }
  select.value = tags.includes(current) ? current : '';
}
let featuredId = '',
  featuredSignature = '',
  tagBrowseSignature = '';
function renderFeatured() {
  const hero = $('featuredWork');
  if (!library.length || $('localSearch').value.trim() || $('libraryTag').value) {
    hero.hidden = true;
    return;
  }
  hero.hidden = false;
  let index = library.findIndex((x) => x.id === featuredId);
  if (index < 0) index = 0;
  const x = library[index];
  featuredId = x.id;
  const covers = Array.from(
    { length: Math.min(3, library.length) },
    (_, i) => library[(index + i) % library.length],
  );
  const signature = JSON.stringify([
    x.id,
    x.title,
    x.author,
    x.source,
    x.pages,
    x.tags,
    covers.map((c) => c.id),
  ]);
  if (signature === featuredSignature) return;
  featuredSignature = signature;
  $('featuredWork').dataset.workId = String(x.id || '');
  $('featuredTitle').textContent = x.title;
  $('featuredAuthor').textContent = [
    x.author || '未知作者',
    x.source === 'jm' ? 'JMComic' : x.source === 'mangadex' ? 'MangaDex' : srcLabel(x.source),
    x.pages + ' 页',
  ].join(' · ');
  $('featuredTags').replaceChildren();
  $('readFeatured').onclick = () => read(x);
  $('nextFeatured').hidden = library.length < 2;
  $('featuredCovers').replaceChildren();
  covers.forEach((c, i) => {
    const img = el('img', 'featured-cover cover-' + i);
    img.alt = '';
    img.decoding = 'async';
    if (i) img.loading = 'lazy';
    img.src = '/api/image/' + encodeURIComponent(c.id) + '/cover';
    $('featuredCovers').append(img);
  });
}
function renderTagBrowse() {
  const tag = $('libraryTag').value,
    active = $('activeTag');
  active.hidden = !tag;
  active.replaceChildren();
  if (tag) {
    const b = el('button', 'browse-tag', tag + ' ×');
    b.onclick = () => {
      $('libraryTag').value = '';
      renderLibrary();
    };
    active.append(b);
  }
  $('openTagFilter').textContent = tag ? '筛选标签 · 1' : '筛选标签';
}
function renderTagOptions() {
  const q = $('tagQuery').value.trim().toLowerCase(),
    selected = $('libraryTag').value;
  const counts = new Map();
  for (const x of library) for (const t of x.tags || []) counts.set(t, (counts.get(t) || 0) + 1);
  const root = $('tagOptions');
  root.replaceChildren();
  const tags = [...counts]
    .filter(([t]) => t.toLowerCase().includes(q))
    .sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0], 'zh-CN'));
  for (const [tag, count] of tags) {
    const b = el('button', 'tag-option', tag + ' · ' + count);
    b.setAttribute('aria-pressed', String(tag === selected));
    b.onclick = () => {
      $('libraryTag').value = tag === selected ? '' : tag;
      $('tagFilter').close();
      renderLibrary();
    };
    root.append(b);
  }
  if (!tags.length) root.append(el('p', 'muted', '没有匹配的标签'));
}
$('openTagFilter').onclick = () => {
  $('tagQuery').value = '';
  renderTagOptions();
  $('tagFilter').showModal();
};
$('tagQuery').oninput = renderTagOptions;
$('closeTagFilter').onclick = () => $('tagFilter').close();
$('clearTagFilter').onclick = () => {
  $('libraryTag').value = '';
  $('tagFilter').close();
  renderLibrary();
};
function renderResumeShelf() {
  const root = $('resumeShelf'),
    recent = library.filter((x) => x.progress).sort((a, b) => b.progress.updated - a.progress.updated)[0];
  root.hidden = !recent;
  root.replaceChildren();
  if (!recent) return;
  const copy = el('div', '');
  copy.append(
    el('strong', '', '上次阅读'),
    el('p', 'muted', recent.title + ' · 第 ' + (recent.progress.page + 1) + ' / ' + recent.pages + ' 页'),
  );
  const b = el('button', '', '继续阅读');
  b.onclick = () => read(recent);
  root.append(copy, b);
}
function renderLibrary() {
  const q = $('localSearch').value.trim().toLowerCase(),
    tag = $('libraryTag').value;
  let items = library.filter(
    (x) =>
      (!tag || (x.tags || []).includes(tag)) &&
      [x.title, x.author, x.id, x.authorId].some((v) =>
        String(v || '')
          .toLowerCase()
          .includes(q),
      ),
  );
  if (!q && !tag && items.length > 3) {
    const dupIds = new Set();
    const fc = document.getElementById('featuredWork')?.dataset?.workId;
    const lc = document.getElementById('resumeShelf')?.dataset?.workId;
    if (fc) dupIds.add(fc);
    if (lc) dupIds.add(lc);
    if (dupIds.size) items = items.filter((x) => !dupIds.has(String(x.id)));
  }
  const sort = $('librarySort').value;
  if (sort === 'title') items.sort((a, b) => (a.title || '').localeCompare(b.title || '', 'zh-CN'));
  if (sort === 'pages') items.sort((a, b) => (b.pages || 0) - (a.pages || 0));
  $('libraryCount').textContent =
    q || tag ? items.length + ' / ' + library.length + ' 部' : library.length + ' 部作品';
  renderFeatured();
  renderTagBrowse();
  renderResumeShelf();
  grid('localGrid', items, true);
  if (!items.length) {
    const empty = $('localGrid').querySelector('.empty');
    if (empty) {
      empty.replaceChildren(
        el('strong', '', library.length ? '没有匹配的作品' : '图库还没有作品'),
        el('p', '', library.length ? '试试其他关键词或标签。' : '搜索作品并保存后，会显示在这里。'),
      );
      const b = el('button', 'quiet', library.length ? '清除筛选' : '搜索作品');
      b.onclick = () => {
        if (library.length) {
          $('localSearch').value = '';
          $('libraryTag').value = '';
          renderLibrary();
        } else view('search');
      };
      empty.append(b);
    }
  }
}
$('nextFeatured').onclick = () => {
  const index = library.findIndex((x) => x.id === featuredId);
  if (library.length) {
    featuredId = library[(index + 1) % library.length].id;
    renderFeatured();
  }
};
$('librarySort').onchange = renderLibrary;
let tagPolling = false;
async function pollTags() {
  if (tagPolling) return;
  tagPolling = true;
  try {
    let s = await api('/api/library-tags');
    while (s.running) {
      $('refreshTags').textContent = '更新中 ' + s.done + '/' + s.total;
      await new Promise((r) => setTimeout(r, 2000));
      s = await api('/api/library-tags');
    }
    $('refreshTags').textContent = '更新标签';
    if (s.failed) notice('部分标签暂时无法更新');
    library = filterR18((await api('/api/library')).items);
    updateTagOptions();
    renderLibrary();
  } catch (e) {
    $('refreshTags').textContent = '更新标签';
  } finally {
    tagPolling = false;
  }
}
async function loadLibrary() {
  try {
    library = filterR18((await api('/api/library')).items);
    updateTagOptions();
    renderLibrary();
    let s = await api('/api/library-tags');
    if (s.running) pollTags();
  } catch (e) {
    notice(e.message);
  }
}
$('libraryTag').onchange = renderLibrary;
$('refreshTags').onclick = async () => {
  try {
    await api('/api/library-tags', { method: 'POST' });
    pollTags();
  } catch (e) {
    notice(e.message);
  }
};
setInterval(() => {
  if (!$('app').hidden && !$('libraryView').hidden && !tagPolling) loadLibrary();
}, 60000);
let source = 'jm',
  jmOrder = 'latest',
  pixTab = 'art',
  favorites = [],
  followingAuthors = [],
  authorNovelId = '',
  authorBookmarkId = '',
  searchGeneration = 0,
  authorOrigin = 'search';
const jmModes = [
  ['site', '站内搜索'],
  ['id', '车号'],
  ['work', '作品名'],
  ['author', '作者'],
  ['tag', '标签'],
  ['actor', '角色'],
];
const pixModes = {
  art: [
    ['title', '作品名'],
    ['author', '作者昵称'],
    ['authorId', '作者 ID'],
    ['id', '作品 ID'],
    ['tag', '标签'],
  ],
  novel: [
    ['title', '小说名'],
    ['id', '小说 ID'],
    ['tag', '标签'],
  ],
  author: [
    ['author', '作者昵称'],
    ['authorId', '作者 ID'],
  ],
};
let jmLineTimer;
async function updateJmLineHint() {
  clearTimeout(jmLineTimer);
  if ($('source').value !== 'jm') return;
  try {
    const d = await api('/api/jm-lines');
    if ($('source').value !== 'jm') return;
    const best = d.lines.find((x) => x.ok);
    $('searchHint').textContent = best
      ? 'JM 自动线路 · ' + best.host + ' · ' + best.ms + ' ms · 每 5 分钟测速'
      : d.running
        ? 'JM 正在测试备用线路…'
        : 'JM 暂无通过测速的线路，将继续尝试';
    jmLineTimer = setTimeout(updateJmLineHint, d.running || !d.checked ? 10000 : 300000);
  } catch (e) {
    if ($('source').value === 'jm') jmLineTimer = setTimeout(updateJmLineHint, 30000);
  }
}
function updateSearchMode() {
  let src = $('source').value,
    select = $('mode');
  select.replaceChildren();
  let choices =
    src === 'jm'
      ? jmModes
      : src === 'baozimh'
        ? [['title', '作品名']]
        : src === 'yymanhua'
          ? [
              ['title', '作品名'],
              ['author', '作者'],
              ['id', '作品 ID'],
            ]
          : src === 'mangadex'
            ? [
                ['title', '作品名'],
                ['author', '作者'],
                ['tag', '标签'],
                ['id', '作品 ID'],
              ]
            : isBooru(src)
              ? [
                  ['tag', '标签（英文）'],
                  ['id', '作品 ID'],
                ]
              : pixModes[pixTab] || [];
  for (let [value, label] of choices) {
    let opt = el('option', '', label);
    opt.value = value;
    select.append(opt);
  }
  $('pixivNav').hidden = src !== 'pixiv';
  $('searchHint').textContent =
    src === 'baozimh'
      ? '包子漫画 · 搜索、在线预览与服务器下载'
      : src === 'yymanhua'
        ? 'YY漫画 · 公开作品搜索、章节预览和服务器下载'
        : src === 'mangadex'
          ? 'MangaDex 在线章节 · 图片由服务器代理加载 · 阅读时显示汉化组'
          : isBooru(src)
            ? BOORU_NAMES[src] + ' 公开图站 · 支持英文标签（空格分隔）或作品 ID 搜索 · 图片由服务器代理加载'
            : src === 'jm'
              ? 'JMComic 支持车号、作品、作者、标签和角色搜索。'
              : 'Pixiv 搜索与排行榜使用已连接账号的权限，收藏保存在图库。';
  if (src === 'jm') updateJmLineHint();
  else clearTimeout(jmLineTimer);
  let special = src === 'pixiv' && (['rank', 'favorites'].includes(pixTab) || !!authorBookmarkId);
  $('searchForm').hidden = special;
  $('pixivFilters').hidden = !special;
  $('rankKind').hidden = $('rankPeriod').hidden = !(special && pixTab === 'rank');
  $('favoriteScope').hidden = !(special && pixTab === 'favorites');
  $('authorBookmarkKind').hidden = !(src === 'pixiv' && authorBookmarkId);
  document
    .querySelectorAll('[data-pix]')
    .forEach((b) => b.classList.toggle('selected', b.dataset.pix === pixTab));
  updateSearchInput();
}
function updateSearchInput() {
  let m = $('mode').value;
  $('query').placeholder =
    m === 'id'
      ? $('source').value === 'jm'
        ? '输入 JM 车号'
        : '输入作品 ID'
      : m === 'authorId'
        ? '输入作者 ID'
        : '输入搜索关键词';
  $('jmOrder').hidden = $('source').value !== 'jm' || m === 'id';
}
$('source').onchange = () => {
  searchGeneration++;
  updateSearchMode();
  $('results').replaceChildren();
  $('next').hidden = true;
};
$('mode').onchange = updateSearchInput;
document.querySelectorAll('[data-pix]').forEach(
  (b) =>
    (b.onclick = () => {
      searchGeneration++;
      pixTab = b.dataset.pix;
      authorNovelId = '';
      authorBookmarkId = '';
      page = 1;
      updateSearchMode();
      $('results').replaceChildren();
      $('next').hidden = true;
      if (['rank', 'favorites'].includes(pixTab)) search();
    }),
);
for (let id of ['rankKind', 'rankPeriod', 'favoriteScope', 'authorBookmarkKind'])
  $(id).onchange = () => {
    page = 1;
    search();
  };
updateSearchMode();
async function refreshFavorites() {
  try {
    favorites = (await api('/api/pixiv-favorites')).items;
  } catch {}
}
async function refreshFollowing() {
  try {
    followingAuthors = (await api('/api/following')).items;
  } catch {}
}
function followButton(id) {
  let b = el('button', 'quiet', followingAuthors.some((a) => a.id === String(id)) ? '取消关注' : '关注');
  b.onclick = async () => {
    b.disabled = true;
    try {
      let exists = followingAuthors.some((a) => a.id === String(id));
      await api('/api/following/' + id, { method: exists ? 'DELETE' : 'POST' });
      await refreshFollowing();
      b.textContent = exists ? '关注' : '取消关注';
      notice(exists ? '已取消关注' : '已关注作者');
      if (!$('followingView').hidden) renderFollowing();
    } catch (e) {
      notice(e.message);
    } finally {
      b.disabled = false;
    }
  };
  return b;
}
function renderFollowing() {
  let g = $('followingGrid');
  g.replaceChildren();
  if (!followingAuthors.length) {
    g.append(el('div', 'empty', '还没有关注的作者'));
    return;
  }
  for (let a of followingAuthors) authorCard(a, g);
}
async function loadFollowing() {
  try {
    await refreshFollowing();
    renderFollowing();
  } catch (e) {
    notice(e.message);
  }
}
function isFavorite(kind, id) {
  return favorites.some((f) => f.kind === kind && f.id === String(id));
}
async function toggleFavorite(kind, x, button) {
  try {
    let exists = isFavorite(kind, x.id);
    await api('/api/pixiv-favorites', {
      method: exists ? 'DELETE' : 'POST',
      body: JSON.stringify({ ...x, kind, id: String(x.id), title: x.title || x.name || '' }),
    });
    await refreshFavorites();
    await refreshWorkFavorites(true);
    button.textContent = exists ? '收藏' : '取消收藏';
    notice(exists ? '已取消收藏' : '已收藏到图库');
    if (pixTab === 'favorites') search();
  } catch (e) {
    notice(e.message);
  }
}
function favoriteButton(kind, x) {
  let b = el('button', 'quiet', isFavorite(kind, x.id) ? '取消收藏' : '收藏');
  b.onclick = () => toggleFavorite(kind, x, b);
  return b;
}
function openAuthor(id) {
  openAuthorPage(id, 'home');
}
function openAuthorNovels(id) {
  openAuthorPage(id, 'novel');
}
function openAuthorBookmarks(id) {
  openAuthorPage(id, 'bookmarks');
}
let previewGeneration = 0;
async function loadPreview(title, fetchWork, retry) {
  const generation = ++previewGeneration;
  $('readerTitle').textContent = title || '预览';
  $('jmChapter').hidden = true;
  $('readerFloat').hidden = true;
  $('readerFavorite').hidden = true;
  $('readerMode').disabled = true;
  if (typeof abortReaderImages === 'function') abortReaderImages();
  $('readerPages').replaceChildren(el('p', 'preview-status', '正在加载预览…'));
  if (!$('reader').open) $('reader').showModal();
  try {
    const work = await fetchWork();
    if (generation !== previewGeneration || !$('reader').open) return;
    $('readerMode').disabled = false;
    read(work);
  } catch (e) {
    if (generation !== previewGeneration || !$('reader').open) return;
    const message = el('p', 'preview-status', e.message || '预览加载失败');
    const button = el('button', 'quiet', '重试');
    button.onclick = retry;
    $('readerPages').replaceChildren(message, button);
  }
}
function previewArt(x) {
  return loadPreview(
    x.title,
    async () => {
      const d = await api('/api/pixiv-art-pages/' + x.id);
      if (!d.urls?.length) throw Error('暂无预览图片');
      return { ...x, artUrls: d.urls, pages: d.urls.length };
    },
    () => previewArt(x),
  );
}
async function readNovel(x) {
  try {
    notice('正在加载小说');
    let d = await api('/api/pixiv-novel/' + x.id);
    $('novelTitle').textContent = d.title + ' · ' + d.author;
    $('novelText').textContent = d.content
      .replaceAll('[newpage]', '\n\n')
      .replace(/\[chapter:([^\]]+)\]/g, '\n$1\n');
    $('novelReader').showModal();
    $('notice').hidden = true;
  } catch (e) {
    notice(e.message);
  }
}
$('closeNovel').onclick = () => $('novelReader').close();
function authorCard(a, g) {
  let card = el('article', 'card'),
    body = el('div', 'card-body');
  if (a.thumb) {
    let im = el('img', 'cover');
    im.loading = 'lazy';
    im.alt = a.name || a.title;
    im.src = pixMedia(a.thumb);
    card.append(im);
  }
  body.append(el('div', 'title', a.name || a.title), el('div', 'meta', '作者 UID ' + a.id));
  let b = el('button', '', '打开作者主页');
  b.onclick = () => openAuthor(a.id);
  body.append(b, followButton(a.id), favoriteButton('author', { ...a, title: a.name || a.title }));
  card.append(body);
  g.append(card);
}
function pixCard(x, g, kind, showAuthor = true) {
  let card = el('article', 'card'),
    body = el('div', 'card-body');
  if (x.thumb) {
    let img = el('img', 'cover');
    img.loading = 'lazy';
    img.alt = x.title;
    img.src = pixMedia(x.thumb);
    img.onclick = () => (kind === 'novel' ? readNovel(x) : previewArt(x));
    card.append(img);
  }
  body.append(el('div', 'title', (x.rank ? '#' + x.rank + ' · ' : '') + x.title));
  if (showAuthor && x.authorId) {
    let a = el('button', 'author-link', 'Pixiv · ' + (x.author || '作者'));
    a.onclick = () => openAuthor(x.authorId);
    body.append(a);
  } else body.append(el('div', 'author', 'Pixiv · ' + (x.author || '')));
  body.append(el('div', 'meta', 'ID ' + x.id));
  if (x.tags?.length) body.append(tagList(x.tags.slice(0, 5)));
  let b = el(
    'button',
    '',
    kind === 'novel' ? '阅读小说' : x.progress ? '继续阅读 · 第 ' + (x.progress.page + 1) + ' 页' : '预览',
  );
  b.onclick = () => (kind === 'novel' ? readNovel(x) : previewArt(x));
  body.append(b, favoriteButton(kind, x));
  if (kind === 'art') {
    let saveButton = el('button', 'quiet', '保存到图库');
    saveButton.onclick = () => save(x.id);
    body.append(saveButton);
  }
  card.append(body);
  g.append(card);
}
function tagList(tags) {
  let list = el('div', 'tag-list');
  for (let tag of tags) list.append(el('span', 'tag-chip', tag));
  return list;
}
function jmCard(x, g) {
  let card = el('article', 'card'),
    body = el('div', 'card-body'),
    cover = el('img', 'cover');
  cover.loading = 'lazy';
  cover.alt = x.title;
  cover.src = '/api/jm-cover/' + x.id;
  cover.onclick = () => previewJm(x.id);
  card.append(cover);
  body.append(
    el('div', 'title', (x.rank ? '#' + x.rank + ' · ' : '') + x.title),
    el('div', 'author', 'JMComic'),
    el('div', 'meta', 'JM' + x.id),
  );
  if (Array.isArray(x.tags) && x.tags.length) body.append(tagList(x.tags.slice(0, 5)));
  let p = el('button', '', '预览');
  p.onclick = () => previewJm(x.id);
  let s = el('button', '', '保存到图库');
  s.onclick = () => saveJm(x.id);
  body.append(p, s);
  card.append(body);
  g.append(card);
}
async function jmSearch(params, generation) {
  for (let i = 0; i < 120; i++) {
    if (generation !== searchGeneration) return null;
    let d = await api('/api/jm-search?' + new URLSearchParams(params));
    if (!d.pending) return d;
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw Error('JM 响应超时，请重试');
}
async function search() {
  const generation = ++searchGeneration;
  const resultsGrid = $('results');
  resultsGrid.replaceChildren(el('div', 'empty', '正在搜索…'));
  $('next').hidden = true;
  source = $('source').value;
  mode = $('mode').value;
  jmOrder = $('jmOrder').value;
  try {
    let results,
      kind = 'art';
    if (source === 'jm') results = await jmSearch({ q: query, mode, page, order: jmOrder }, generation);
    else if (source === 'baozimh')
      results = await api('/api/bao/search?' + new URLSearchParams({ q: query }));
    else if (source === 'yymanhua')
      results = await api('/api/yy/search?' + new URLSearchParams({ q: query, mode, page }));
    else if (source === 'mangadex')
      results = await api('/api/mangadex/search?' + new URLSearchParams({ q: query, mode, page }));
    else if (isBooru(source))
      results = await api(
        '/api/booru/' +
          source +
          '/search?' +
          new URLSearchParams({ q: query, mode, page, ...(r18Mode ? { r18: '1' } : {}) }),
      );
    else if (pixTab === 'rank') {
      kind = $('rankKind').value === 'novel' ? 'novel' : 'art';
      results = await api(
        '/api/pixiv-rank?' +
          new URLSearchParams({ kind: $('rankKind').value, period: $('rankPeriod').value, page }),
      );
    } else if (pixTab === 'favorites') {
      await refreshFavorites();
      let scope = $('favoriteScope').value;
      if (scope === 'local') results = { items: favorites, more: false };
      else {
        let [k, v] = scope.split('-');
        kind = k;
        results = await api(
          '/api/pixiv-bookmarks?' + new URLSearchParams({ kind: k, visibility: v, page }),
        );
      }
    } else if (pixTab === 'author' && authorBookmarkId) {
      kind = $('authorBookmarkKind').value;
      results = await api(
        '/api/pixiv-author-bookmarks/' + authorBookmarkId + '?' + new URLSearchParams({ kind, page }),
      );
    } else if (pixTab === 'author' && authorNovelId) {
      kind = 'novel';
      results = await api('/api/pixiv-author-novels/' + authorNovelId + '?page=' + page);
    } else if (pixTab === 'novel') {
      kind = 'novel';
      results = await api('/api/pixiv-novels?' + new URLSearchParams({ q: query, mode, page }));
    } else results = await api('/api/search?' + new URLSearchParams({ q: query, mode, page }));
    if (generation !== searchGeneration || !results) return;
    if (source === 'pixiv') await refreshFavorites();
    if (generation !== searchGeneration) return;
    renderSourceResults(resultsGrid, results, kind);
  } catch (e) {
    if (generation === searchGeneration) resultsGrid.replaceChildren(el('div', 'empty', e.message));
  }
}
function renderSourceResults(resultsGrid, results, kind) {
  resultsGrid.replaceChildren();
  if (source === 'jm') {
    if (results.line)
      $('searchHint').textContent = 'JM 本次搜索线路 · ' + results.line + ' · 每 5 分钟测速';
    for (let x of results.items || []) jmCard(x, resultsGrid);
  } else if (source === 'baozimh') {
    for (let x of filterR18(results.items)) baoCard(x, resultsGrid);
  } else if (source === 'yymanhua') {
    for (let x of filterR18(results.items)) yyCard(x, resultsGrid);
  } else if (source === 'mangadex') {
    for (let x of filterR18(results.items)) mdCard(x, resultsGrid);
  } else if (isBooru(source)) {
    for (let x of filterR18(results.items)) booruCard(x, resultsGrid);
  } else {
    for (let a of results.authors || []) authorCard(a, resultsGrid);
    for (let x of filterR18(results.items)) {
      let k = pixTab === 'favorites' && $('favoriteScope').value === 'local' ? x.kind : kind;
      if (k === 'author') authorCard(x, resultsGrid);
      else pixCard(x, resultsGrid, k);
    }
  }
  if (!resultsGrid.children.length) resultsGrid.append(el('div', 'empty', '没有找到匹配作品'));
  $('next').hidden = !results.more;
}
let authorState = null,
  authorRequest = 0;
function authorHash(id, tab) {
  return '#pixiv-user/' + id + '/' + tab;
}
function openAuthorPage(id, tab = 'home', restore = false) {
  id = String(id);
  if (!/^\d+$/.test(id)) return;
  if (!restore) authorOrigin = $('followingView').hidden ? 'search' : 'following';
  let fromApp = !restore || !!history.state?.fromApp;
  if (!restore) history.pushState({ pixivAuthor: id, tab, fromApp: true }, '', authorHash(id, tab));
  authorState = {
    id,
    tab,
    filter: tab === 'bookmarks' ? 'art' : 'illust',
    page: 1,
    profile: null,
    fromApp,
  };
  view('author');
  $('authorName').textContent = '加载作者…';
  $('authorBio').textContent = '';
  $('authorAvatar').hidden = true;
  $('authorActions').replaceChildren();
  $('authorResults').replaceChildren();
  loadAuthorProfile(authorState);
}
async function loadAuthorProfile(state) {
  try {
    let p = await api('/api/pixiv-author/' + state.id);
    if (authorState !== state) return;
    state.profile = p;
    await Promise.all([refreshFavorites(), refreshFollowing()]);
    if (authorState !== state) return;
    $('authorName').textContent = p.name + (p.premium ? ' · Premium' : '');
    $('authorBio').textContent = p.comment || '';
    let avatar = $('authorAvatar');
    avatar.hidden = !p.thumb;
    if (p.thumb) avatar.src = pixMedia(p.thumb);
    $('authorActions').replaceChildren(
      el(
        'span',
        'muted',
        'UID ' +
          p.id +
          ' · 插画 ' +
          p.counts.illusts +
          ' · 漫画 ' +
          p.counts.manga +
          ' · 小说 ' +
          p.counts.novels,
      ),
      followButton(p.id),
      favoriteButton('author', { id: p.id, title: p.name, thumb: p.thumb }),
    );
    renderAuthor();
  } catch (e) {
    if (authorState === state) $('authorResults').replaceChildren(el('div', 'empty', e.message));
  }
}
function setAuthorTab(tab) {
  if (!authorState) return;
  authorState.tab = tab;
  authorState.filter = tab === 'bookmarks' ? 'art' : 'illust';
  authorState.page = 1;
  history.replaceState(
    { pixivAuthor: authorState.id, tab, fromApp: authorState.fromApp },
    '',
    authorHash(authorState.id, tab),
  );
  renderAuthor();
}
function addAuthorSection(title, items, kind, tab, filter) {
  let root = $('authorResults'),
    head = el('div', 'heading'),
    h = el('h2', '', title),
    b = el('button', 'quiet', '查看全部');
  b.onclick = () => {
    setAuthorTab(tab);
    if (filter && authorState) {
      authorState.filter = filter;
      $('authorFilter').value = filter;
      renderAuthor();
    }
  };
  head.append(h, b);
  root.append(head);
  let grid = el('div', 'grid');
  root.append(grid);
  if (!items.length) grid.append(el('div', 'empty', '暂无精选作品'));
  else for (let x of items) pixCard(x, grid, kind, false);
}
async function renderAuthor() {
  let state = authorState;
  if (!state?.profile) return;
  let request = ++authorRequest,
    root = $('authorResults'),
    tab = state.tab;
  document
    .querySelectorAll('[data-author-tab]')
    .forEach((b) => b.classList.toggle('selected', b.dataset.authorTab === tab));
  let filter = $('authorFilter');
  filter.replaceChildren();
  $('authorFilters').hidden = !['art', 'bookmarks'].includes(tab);
  if (tab === 'art' || tab === 'bookmarks') {
    let choices =
      tab === 'art'
        ? [
            ['illust', '插画'],
            ['manga', '漫画'],
          ]
        : [
            ['art', '收藏的插画与漫画'],
            ['novel', '收藏的小说'],
          ];
    for (let [v, label] of choices) {
      let o = el('option', '', label);
      o.value = v;
      filter.append(o);
    }
    filter.value = state.filter;
  }
  $('authorNext').hidden = true;
  root.replaceChildren();
  if (tab === 'home') {
    let p = state.profile;
    addAuthorSection('精选插画与漫画', p.art, 'art', 'art', 'illust');
    addAuthorSection('精选小说', p.novels, 'novel', 'novel');
    return;
  }
  root.append(el('div', 'empty', '正在加载…'));
  try {
    let path,
      kind = 'art';
    if (tab === 'art')
      path =
        '/api/pixiv-author-works/' +
        state.id +
        '?' +
        new URLSearchParams({ kind: state.filter, page: state.page });
    else if (tab === 'novel') {
      kind = 'novel';
      path = '/api/pixiv-author-novels/' + state.id + '?page=' + state.page;
    } else {
      kind = state.filter;
      path =
        '/api/pixiv-author-bookmarks/' + state.id + '?' + new URLSearchParams({ kind, page: state.page });
    }
    let d = await api(path);
    if (request !== authorRequest || authorState !== state || state.tab !== tab) return;
    root.replaceChildren();
    let grid = el('div', 'grid');
    root.append(grid);
    if (!d.items.length) grid.append(el('div', 'empty', '暂无公开作品'));
    else for (let x of d.items) pixCard(x, grid, kind, false);
    $('authorNext').hidden = !d.more;
  } catch (e) {
    if (request === authorRequest) root.replaceChildren(el('div', 'empty', e.message));
  }
}
document
  .querySelectorAll('[data-author-tab]')
  .forEach((b) => (b.onclick = () => setAuthorTab(b.dataset.authorTab)));
$('authorFilter').onchange = () => {
  if (authorState) {
    authorState.filter = $('authorFilter').value;
    authorState.page = 1;
    renderAuthor();
  }
};
$('authorNext').onclick = () => {
  if (authorState) {
    authorState.page++;
    renderAuthor();
    $('authorNav').scrollIntoView({ block: 'start' });
  }
};
$('authorBack').onclick = () => {
  if (history.state?.fromApp) history.back();
  else {
    history.replaceState(null, '', location.pathname + location.search);
    view('search');
  }
};
window.addEventListener('popstate', (e) => {
  if (e.state?.pixivAuthor) openAuthorPage(e.state.pixivAuthor, e.state.tab || 'home', true);
  else if (!$('authorView').hidden) view(authorOrigin);
});
async function save(id) {
  try {
    await api('/api/import/' + id, { method: 'POST' });
    notice('已开始保存');
    watch(id);
  } catch (e) {
    notice(e.message);
  }
}
async function saveJm(id) {
  try {
    await api('/api/jm-import/' + id, { method: 'POST' });
    notice('已开始保存 JM 作品');
    watch('jm' + id);
  } catch (e) {
    notice(e.message);
  }
}
function previewJm(id) {
  return loadPreview(
    'JM' + id,
    async () => {
      const x = await api('/api/jm-preview/' + id);
      if (!x.pages) throw Error('暂无预览图片');
      return { ...x, jmPreview: true };
    },
    () => previewJm(id),
  );
}
function watch(id) {
  clearInterval(polling);
  $('task').hidden = false;
  polling = setInterval(async () => {
    try {
      let j = (await api('/api/jobs')).jobs[id];
      if (!j) return;
      $('task').textContent = '保存 ' + id + ' · ' + j.done + '/' + j.total;
      if (j.status !== 'saving') {
        clearInterval(polling);
        $('task').hidden = true;
        notice(j.status === 'done' ? '保存完成' : j.error);
        if (j.status === 'done') loadLibrary();
      }
    } catch (e) {
      clearInterval(polling);
      $('task').hidden = true;
      notice(e.message);
    }
  }, 1000);
}
// Measure visible reading time only after the page image has loaded.
let paceState = null,
  paceHistory = [],
  pacePending = new Map(),
  paceLoaded = false,
  paceLoading = false,
  paceSending = false,
  paceRetry = null;
function paceTick() {
  if (!paceState) return;
  const now = performance.now(),
    p = paceState;
  if (p.ready && !document.hidden) {
    const until = Math.min(now, p.lastInput + 60000);
    p.active += Math.max(0, Math.min(2, (until - p.last) / 1000));
  }
  p.last = now;
}
function paceActivity() {
  if (!paceState) return;
  const now = performance.now(),
    idle = now - paceState.lastInput >= 60000;
  paceTick();
  if (idle) paceState.active = 0;
  paceState.lastInput = now;
}
function paceReset() {
  const now = performance.now();
  paceState = { last: now, lastInput: now, active: 0, ready: false };
}
function paceReady(page, work) {
  if (paceState && readerWork === work && readerPage === page) {
    paceTick();
    paceState.ready = true;
    paceState.last = performance.now();
  }
}
function paceSample(seconds) {
  if (seconds < 1.5 || seconds > 180) return;
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  const id = [...bytes].map((b) => b.toString(16).padStart(2, '0')).join('');
  const sample = { id, seconds: Math.round(seconds * 100) / 100 };
  paceHistory.push(sample);
  paceHistory = paceHistory.slice(-120);
  pacePending.set(id, sample);
  flushPace();
}
function paceMove(from, to, measure = true) {
  if (from === to) return;
  paceTick();
  if (paceState && measure && to === from + 1 && performance.now() - paceState.lastInput < 60000)
    paceSample(paceState.active);
  paceReset();
  if (!paged) {
    const image = $('readerPages').querySelector('[data-page="' + to + '"]');
    if (image?.classList.contains('loaded') && paceState) paceState.ready = true;
  }
}
async function loadPace() {
  if (paceLoaded || paceLoading) return;
  paceLoading = true;
  try {
    const d = await api('/api/reading-pace');
    const old = new Set((d.samples || []).map((s) => s.id));
    paceHistory = [...(d.samples || []), ...paceHistory.filter((s) => !old.has(s.id))].slice(-120);
    paceLoaded = true;
    updatePaceEstimate();
  } catch {
  } finally {
    paceLoading = false;
  }
}
async function flushPace() {
  if (paceSending || !pacePending.size) return;
  clearTimeout(paceRetry);
  paceRetry = null;
  paceSending = true;
  const batch = [...pacePending.values()].slice(0, 20);
  try {
    const r = await fetch('/api/reading-pace', {
      method: 'POST',
      credentials: 'same-origin',
      keepalive: true,
      headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
      body: JSON.stringify({ samples: batch }),
    });
    if (!r.ok) throw Error();
    for (const s of batch) pacePending.delete(s.id);
  } catch {
    clearTimeout(paceRetry);
    paceRetry = setTimeout(flushPace, 15000);
  } finally {
    paceSending = false;
  }
  if (pacePending.size && !paceRetry) flushPace();
}
function readingSeconds() {
  const recent = paceHistory
    .slice(-12)
    .map((s) => s.seconds)
    .filter((n) => n >= 1.5 && n <= 180);
  if (!recent.length) return null;
  const sorted = [...recent].sort((a, b) => a - b);
  const median =
    sorted.length % 2
      ? sorted[(sorted.length - 1) / 2]
      : (sorted[sorted.length / 2 - 1] + sorted[sorted.length / 2]) / 2;
  let sum = 0,
    weight = 0;
  for (let i = 0; i < recent.length; i++) {
    const w = Math.pow(0.78, recent.length - 1 - i);
    const bounded = Math.max(median * 0.45, Math.min(median * 2.5, recent[i]));
    sum += bounded * w;
    weight += w;
  }
  const baseline = sum / weight;
  // A long current page updates the estimate while the reader is still on it.
  return Math.max(baseline, Math.min(paceState?.active || 0, baseline * 3, 180));
}
function formatReadingTime(seconds) {
  if (seconds < 60) return Math.max(1, Math.ceil(seconds)) + ' 秒';
  return Math.ceil(seconds / 60) + ' 分钟';
}
function updatePaceEstimate() {
  if (!readerWork) return;
  const chapters = readerChapters(),
    chapter = currentChapter(),
    speed = readingSeconds(),
    max = readerWork.pages || 1;
  const el = $('readerEstimate');
  if (max <= 1) {
    el.textContent = '单页作品';
    el.title = '';
    return;
  }
  if (speed === null) {
    el.textContent = '第 ' + (chapter + 1) + ' / ' + chapters.length + ' 章 · 正在测量阅读速度';
    el.title = '完成一次正常翻页后开始估算';
    return;
  }
  const total = readerWork.yyPreview
    ? readerWork.yyTotal || max
    : readerWork.mdPreview
      ? readerWork.mdTotalPages || max
      : readerWork.jmPreview
        ? readerWork.total || max
        : max;
  const chapterOnly =
    (readerWork.mdPreview && !readerWork.mdTotalPages) || readerWork.source === 'mangadex';
  const chapterEnd =
    chapters[chapter]?.start != null && chapters[chapter]?.pages
      ? Math.min(max, chapters[chapter].start + chapters[chapter].pages)
      : max;
  const remaining =
    Math.max(0, chapterEnd - readerPage - 1) * speed + Math.max(0, speed - (paceState?.active || 0));
  el.textContent =
    '第 ' +
    (chapter + 1) +
    ' / ' +
    chapters.length +
    ' 章 · ' +
    (chapterOnly ? '本章' : '全本') +
    '约 ' +
    formatReadingTime(total * speed) +
    ' · 当前章节剩余约 ' +
    formatReadingTime(remaining);
  el.title = '根据近期实际停留和翻页速度动态估算';
}
setInterval(() => {
  if (!$('reader').open || !paceState) return;
  paceTick();
  updatePaceEstimate();
}, 1000);
for (const event of ['pointerdown', 'wheel', 'touchmove', 'keydown'])
  $('reader').addEventListener(event, paceActivity, { passive: true });
document.addEventListener('visibilitychange', () => {
  paceTick();
  if (paceState) {
    paceState.last = performance.now();
    paceState.lastInput = performance.now();
  }
  if (document.hidden) flushPace();
});
let readerWork = null,
  readerPage = 0,
  paged = false,
  readerSaveTimer = null,
  readerScrollFrame = 0,
  readerDirty = false;
function localReader(x) {
  return (
    x &&
    !x.jmPreview &&
    !x.mdPreview &&
    !x.yyPreview &&
    !x.baoPreview &&
    !x.dongPreview &&
    !x.booruPreview &&
    !x.artUrls &&
    !!x.id
  );
}
function progressKey(x) {
  if (localReader(x)) return x.id;
  if (x?.artUrls && isFavorite('art', x.id)) return 'fav-art-' + x.id;
  return '';
}
function readerChapters() {
  if (readerWork?.renderBook)
    return readerWork.renderBook.chapters.map((c, index) => ({ title: c.title, index }));
  if (!readerWork) return [];
  if (readerWork.dongPreview)
    return readerWork.dongManga.chapters.map((c, i) => ({ title: c.title, index: i }));
  if (readerWork.baoPreview)
    return readerWork.baoManga.chapters.map((c, i) => ({ title: c.title, index: i }));
  if (readerWork.yyPreview && readerWork.yyChoices?.length)
    return readerWork.yyChoices.map((c, i) => ({ title: c.title, index: i }));
  if (readerWork.mdPreview && readerWork.mdChapterChoices?.length)
    return readerWork.mdChapterChoices.map((c, i) => ({
      title: (c.number ? '第 ' + c.number + ' 章 ' : '') + (c.title || c.lang || ''),
      index: i,
    }));
  if (readerWork.jmPreview)
    return (readerWork.chapters || []).map((c, i) => ({
      title: c.title || '第 ' + (i + 1) + ' 章',
      index: i,
    }));
  if (readerWork.chapters?.length) return readerWork.chapters.map((c, i) => ({ ...c, index: i }));
  return [{ title: '本章', start: 0, pages: readerWork.pages, index: 0 }];
}
function currentChapter() {
  if (readerWork?.renderBook) return readerWork.renderIndex;
  if (readerWork?.dongPreview)
    return Math.max(
      0,
      readerWork.dongManga.chapters.findIndex((c) => c.id === readerWork.chapterId),
    );
  if (readerWork?.baoPreview)
    return Math.max(
      0,
      readerWork.baoManga.chapters.findIndex((c) => c.id === readerWork.chapterId),
    );
  if (readerWork?.yyPreview)
    return Math.max(
      0,
      readerWork.yyChoices.findIndex((c) => c.id === readerWork.chapterId),
    );
  if (readerWork?.mdPreview && readerWork.mdChapterChoices?.length)
    return Math.max(
      0,
      readerWork.mdChapterChoices.findIndex((c) => c.id === readerWork.chapterId),
    );
  if (readerWork?.jmPreview) return readerWork.chapter || 0;
  const chapters = readerChapters();
  let n = 0;
  for (let i = 0; i < chapters.length; i++) if (readerPage >= chapters[i].start) n = i;
  return n;
}
function updateReaderFloat() {
  if (!readerWork) return;
  const chapters = readerChapters(),
    chapter = currentChapter(),
    sel = $('readerChapter');
  const signature = JSON.stringify(chapters.map((c) => c.title));
  if (sel.dataset.signature !== signature) {
    sel.dataset.signature = signature;
    sel.replaceChildren(
      ...chapters.map((c, i) => {
        const o = el('option', '', c.title || '第 ' + (i + 1) + ' 章');
        o.value = i;
        return o;
      }),
    );
  }
  sel.value = chapter;
  if (readerWork.renderBook) window.rememberColorPage(readerWork, readerPage);
  const max = readerWork.pages || 1;
  $('readerProgress').max = max;
  $('readerProgress').value = readerPage + 1;
  $('pageNumber').textContent = readerPage + 1 + ' / ' + max;
  updatePaceEstimate();
  $('prevPage').disabled = readerPage === 0;
  $('nextPage').disabled = readerPage >= max - 1;
}
function flushReaderProgress() {
  clearTimeout(readerSaveTimer);
  readerSaveTimer = null;
  const key = progressKey(readerWork);
  if (!readerDirty || !key) return;
  readerDirty = false;
  const id = key,
    page = readerPage,
    updated = Date.now() / 1000;
  const item = id.startsWith('fav-art-')
    ? favorites.find((x) => x.kind === 'art' && x.id === readerWork.id)
    : library.find((x) => x.id === id);
  if (item) item.progress = { page, updated };
  fetch('/api/reading-progress/' + encodeURIComponent(id), {
    method: 'POST',
    credentials: 'same-origin',
    keepalive: true,
    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrf },
    body: JSON.stringify({ page }),
  })
    .then((r) => {
      if (!r.ok) throw Error();
    })
    .catch(() => notice('阅读进度保存失败'));
}
function markReaderProgress() {
  if (!progressKey(readerWork)) return;
  readerDirty = true;
  clearTimeout(readerSaveTimer);
  readerSaveTimer = setTimeout(flushReaderProgress, 650);
}
function renderReader() {
  if (!readerWork) return;
  if (paceState) paceState.ready = false;
  $('reader').classList.toggle('paged', paged);
  let p = $('readerPages');
  p.replaceChildren();
  const start = paged ? readerPage : 0,
    end = paged ? readerPage + 1 : readerWork.pages;
  for (let i = start; i < end; i++) {
    p.append(createReaderImage(i, start));
  }
  $('readerFloat').hidden = false;
  $('readerMode').textContent = paged ? '滚动阅读' : '翻页阅读';
  updateReaderFloat();
  $('reader').scrollTop = 0;
}
function createReaderImage(pageIndex, start) {
  let image = el('img');
  image.dataset.page = pageIndex;
  image.loading = pageIndex === readerPage || pageIndex === start ? 'eager' : 'lazy';
  image.alt = '第 ' + (pageIndex + 1) + ' 页';
  const work = readerWork;
  image.className = 'reader-image';
  image.onload = () => {
    image.classList.add('loaded');
    paceReady(pageIndex, work);
  };
  if (work.renderBook) {
    const pair = work.renderPages[pageIndex];
    image.dataset.origSrc = pair.src;
    if (pair.color && $('aiColorizeBtn').getAttribute('aria-pressed') === 'true') {
      image.dataset.colorized = '1';
      image.src = pair.color;
    } else image.src = pair.src;
  } else {
    image.src = readerPageUrl(pageIndex);
  }
  return image;
}

function readerPageUrl(pageIndex) {
  if (readerWork.dongPreview)
    return (
      dongApi(readerWork.dongManga) +
      '/page/' +
      readerWork.dongManga.id +
      '/' +
      readerWork.chapterId +
      '/' +
      pageIndex
    );
  if (readerWork.baoPreview)
    return '/api/bao/page/' + readerWork.baoChapterSlug + '/' + readerWork.chapterId + '/' + pageIndex;
  if (readerWork.yyPreview) return '/api/yy/chapter/' + readerWork.chapterId + '/page/' + pageIndex;
  if (readerWork.booruPreview)
    return (
      '/api/booru/' +
      readerWork.booruSite +
      '/image/' +
      readerWork.id +
      '?kind=file' +
      (r18Mode ? '&r18=1' : '')
    );
  if (readerWork.mdPreview) return '/api/mangadex/chapter/' + readerWork.chapterId + '/page/' + pageIndex;
  if (readerWork.artUrls) return pixMedia(readerWork.artUrls[pageIndex]);
  if (readerWork.jmPreview)
    return '/api/jm-preview/' + readerWork.id + '/' + readerWork.chapter + '/' + pageIndex;
  return '/api/image/' + readerWork.id + '/' + pageIndex;
}

function goReaderPage(page, save = true, measure = true) {
  if (!readerWork) return;
  const target = Math.max(0, Math.min(readerWork.pages - 1, Number(page) || 0));
  paceMove(readerPage, target, measure);
  readerPage = target;
  if (paged) renderReader();
  else {
    const target = $('readerPages').querySelector('[data-page="' + readerPage + '"]');
    target?.scrollIntoView({ block: 'start' });
  }
  updateReaderFloat();
  if (save) markReaderProgress();
}
function read(x) {
  flushReaderProgress();
  readerWork = x;
  readerPage = 0;
  paged = false;
  paceReset();
  loadPace();
  $('readerTitle').textContent = x.title;
  const favorite = readerFavoriteItem(x),
    button = $('readerFavorite');
  button.hidden = !favorite;
  if (favorite) bindWorkFavorite(button, favorite);
  const credit = $('mdReaderCredit'),
    isBao = !!x.baoPreview,
    isDong = !!x.dongPreview,
    isMd = x.mdPreview || x.source === 'mangadex',
    isYy = x.yyPreview || x.source === 'yymanhua';
  credit.hidden = !isMd && !isYy && !isBao && !isDong;
  if (isDong) {
    credit.textContent = srcLabel(x.dongManga.source) + ' · 原站';
    credit.href = dongOriginal(x.dongManga);
  }
  if (isBao) {
    credit.textContent = '包子漫画 · 原站';
    credit.href = 'https://www.baozimh.com/comic/' + x.baoManga.id;
  }
  if (isYy) {
    credit.textContent = 'YY漫画 · 原站';
    credit.href = 'https://www.yymanhua.com/m' + x.chapterId + '/';
  }
  $('mdSaveChapter').hidden = !x.mdPreview && !x.yyPreview && !isBao && !isDong;
  if (isMd) {
    credit.textContent = 'MangaDex · ' + (x.groups?.join('、') || '未知汉化组');
    credit.href = 'https://mangadex.org/chapter/' + x.chapterId;
  }
  $('mdSaveChapter').onclick = () =>
    x.dongPreview
      ? saveDong(x.dongManga, x.chapterId)
      : x.baoPreview
        ? saveBao(x.baoManga.id, x.chapterId)
        : x.yyPreview
          ? saveYy(x.chapterId, x.yyManga.id)
          : saveMd(x.chapterId);
  $('mdBrowseChapters').hidden = !x.mdManga && !x.yyManga && !isBao && !isDong;
  $('mdBrowseChapters').onclick = () => {
    $('reader').close();
    x.dongPreview
      ? openDong(x.dongManga)
      : x.baoPreview
        ? openBao(x.baoManga)
        : x.yyManga
          ? openYy(x.yyManga)
          : openMd(x.mdManga);
  };
  $('reader').classList.remove('tools-hidden');
  $('jmChapter').hidden = true;
  if (x.jmPreview) x.chapter = 0;
  const saved =
    x.progress ||
    (x.artUrls ? favorites.find((f) => f.kind === 'art' && f.id === String(x.id))?.progress : null);
  const resume = progressKey(x) ? Math.min(Math.max(0, saved?.page || 0), x.pages - 1) : 0;
  renderReader();
  if (!$('reader').open) $('reader').showModal();
  reader.dispatchEvent(new Event('chapterchange'));
  if (resume > 0) requestAnimationFrame(() => goReaderPage(resume, false));
  else markReaderProgress();
}
$('readerChapter').onchange = async () => {
  if (!readerWork) return;
  const sel = $('readerChapter');
  sel.disabled = true;
  notice('正在切换章节…');
  try {
    const work = readerWork,
      index = Number(sel.value);
    if (work.renderBook) {
      await window.chooseColorChapter(work, index);
      return;
    }
    if (work.dongPreview) {
      const c = work.dongManga.chapters[index];
      if (!c) return;
      try {
        const d = await api(dongApi(work.dongManga) + '/chapter/' + work.dongManga.id + '/' + c.id);
        if (readerWork !== work) return;
        work.chapterId = c.id;
        work.pages = d.pages;
        work.title = work.dongManga.title + ' · ' + c.title;
        readerPage = 0;
        paceReset();
        $('readerTitle').textContent = work.title;
        $('mdSaveChapter').onclick = () => saveDong(work.dongManga, c.id);
        renderReader();
      } catch (e) {
        updateReaderFloat();
        notice(e.message);
      }
    } else if (work.baoPreview) {
      const c = work.baoManga.chapters[index];
      if (!c) return;
      try {
        const d = await api('/api/bao/chapter/' + c.slug + '/' + c.id);
        if (readerWork !== work) return;
        work.chapterId = c.id;
        work.baoChapterSlug = c.slug;
        work.pages = d.pages;
        work.title = work.baoManga.title + ' · ' + c.title;
        readerPage = 0;
        paceReset();
        $('readerTitle').textContent = work.title;
        $('mdSaveChapter').onclick = () => saveBao(work.baoManga.id, c.id);
        renderReader();
      } catch (e) {
        updateReaderFloat();
        notice(e.message);
      }
    } else if (work.yyPreview) {
      const c = work.yyChoices[index];
      if (!c) return;
      try {
        const d = await api('/api/yy/chapter/' + c.id);
        if (readerWork !== work) return;
        work.chapterId = c.id;
        work.pages = d.pages;
        work.title = work.yyManga.title + ' · ' + c.title;
        readerPage = 0;
        paceReset();
        $('readerTitle').textContent = work.title;
        $('mdReaderCredit').href = 'https://www.yymanhua.com/m' + c.id + '/';
        $('mdSaveChapter').onclick = () => saveYy(c.id, work.yyManga.id);
        renderReader();
      } catch (e) {
        updateReaderFloat();
        notice(e.message);
      }
    } else if (work.mdPreview && work.mdChapterChoices?.length) {
      const chapter = work.mdChapterChoices[index];
      if (!chapter) return;
      try {
        const d = await api('/api/mangadex/chapter/' + chapter.id);
        if (readerWork !== work) return;
        work.chapterId = chapter.id;
        work.groups = chapter.groups;
        work.pages = d.pages;
        readerPage = 0;
        paceReset();
        work.title =
          (work.mdManga?.title || 'MangaDex') + ' · ' + (chapter.number || chapter.title || '章节');
        $('readerTitle').textContent = work.title;
        $('mdReaderCredit').textContent = 'MangaDex · ' + (chapter.groups?.join('、') || '未知汉化组');
        $('mdReaderCredit').href = 'https://mangadex.org/chapter/' + chapter.id;
        renderReader();
      } catch (e) {
        updateReaderFloat();
        notice(e.message);
      }
    } else if (work.jmPreview) {
      try {
        const d = await api('/api/jm-preview/' + work.id + '/chapter/' + index);
        if (readerWork !== work) return;
        work.chapter = index;
        work.pages = d.pages;
        readerPage = 0;
        paceReset();
        renderReader();
      } catch (e) {
        updateReaderFloat();
        notice(e.message);
      }
    } else goReaderPage(readerChapters()[index]?.start || 0);
  } finally {
    sel.disabled = false;
    updateReaderFloat();
    reader.dispatchEvent(new Event('chapterchange'));
  }
};
$('readerProgress').oninput = () => goReaderPage(Number($('readerProgress').value) - 1, true, false);
$('readerMode').onclick = () => {
  paged = !paged;
  renderReader();
  if (!paged && readerPage) goReaderPage(readerPage, false);
};
$('prevPage').onclick = () => goReaderPage(readerPage - 1);
$('nextPage').onclick = () => goReaderPage(readerPage + 1);
$('reader').addEventListener(
  'scroll',
  () => {
    if (paged || !readerWork || readerScrollFrame) return;
    readerScrollFrame = requestAnimationFrame(() => {
      readerScrollFrame = 0;
      if (!readerWork || paged) return;
      const box = $('reader').getBoundingClientRect(),
        line = box.top + box.height * 0.35;
      let current = 0;
      for (const img of $('readerPages').children) {
        if (img.getBoundingClientRect().top > line) break;
        current = Number(img.dataset.page) || 0;
      }
      if (current !== readerPage) {
        paceMove(readerPage, current);
        readerPage = current;
        updateReaderFloat();
        markReaderProgress();
      }
    });
  },
  { passive: true },
);
$('reader').addEventListener('keydown', (e) => {
  if (e.target?.matches('input,select')) return;
  if (e.key === 'ArrowLeft') $('prevPage').click();
  if (e.key === 'ArrowRight') $('nextPage').click();
});
function toggleReaderTools() {
  $('reader').classList.toggle('tools-hidden');
}
let touchStart = null,
  swipedAt = 0;
$('reader').addEventListener(
  'touchstart',
  (e) => {
    if (e.touches.length === 1) touchStart = [e.touches[0].clientX, e.touches[0].clientY];
  },
  { passive: true },
);
$('reader').addEventListener(
  'touchend',
  (e) => {
    if (!touchStart || !paged) return;
    const dx = e.changedTouches[0].clientX - touchStart[0],
      dy = e.changedTouches[0].clientY - touchStart[1];
    touchStart = null;
    if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 1.5) {
      swipedAt = Date.now();
      $(dx < 0 ? 'nextPage' : 'prevPage').click();
    }
  },
  { passive: true },
);
$('reader').addEventListener('click', (e) => {
  if (Date.now() - swipedAt < 350) return;
  if (e.target === $('reader') || e.target === $('readerPages') || e.target.tagName === 'IMG')
    toggleReaderTools();
});
$('reader').addEventListener('keydown', (e) => {
  if (e.key.toLowerCase() === 't' || (e.key === ' ' && e.target === $('reader'))) {
    e.preventDefault();
    toggleReaderTools();
  }
});
$('closeReader').onclick = () => $('reader').close();
$('reader').onclose = () => {
  flushReaderProgress();
  paceTick();
  paceState = null;
  flushPace();
  readerWork = null;
  previewGeneration++;
  $('readerPages').replaceChildren();
  $('readerMode').disabled = false;
  $('reader').classList.remove('tools-hidden', 'paged');
  if (!$('libraryView').hidden) renderLibrary();
};

function applyNovelStyle() {
  const size = Number($('novelSize').value),
    line = Number($('novelLine').value);
  $('novelText').style.setProperty('--novel-size', size + 'px');
  $('novelText').style.setProperty('--novel-line', line);
  $('novelSizeValue').textContent = size + ' px';
  $('novelLineValue').textContent = line.toFixed(1);
  try {
    localStorage.setItem('rmanNovelStyle', JSON.stringify({ size, line }));
  } catch (e) {}
}
try {
  const prefs = JSON.parse(localStorage.getItem('rmanNovelStyle') || '{}');
  if (Number.isFinite(prefs.size)) $('novelSize').value = Math.max(14, Math.min(32, prefs.size));
  if (Number.isFinite(prefs.line)) $('novelLine').value = Math.max(1.4, Math.min(2.6, prefs.line));
} catch (e) {}
$('novelSize').oninput = $('novelLine').oninput = applyNovelStyle;
$('resetNovelStyle').onclick = () => {
  $('novelSize').value = 18;
  $('novelLine').value = 1.9;
  applyNovelStyle();
};
$('novelReader').onclose = () => ($('novelSettings').open = false);
applyNovelStyle();

function installFilterChips(id) {
  const select = $(id);
  if (!select) return;
  const group = el('div', 'chip-group');
  group.setAttribute('role', 'group');
  group.setAttribute('aria-label', select.getAttribute('aria-label') || '筛选');
  select.classList.add('chip-select');
  select.after(group);
  const sync = () => {
    group.hidden = select.hidden;
    group.replaceChildren();
    for (const option of select.options) {
      if (option.hidden) continue;
      const button = el('button', '', option.textContent);
      button.type = 'button';
      button.setAttribute('aria-pressed', String(option.value === select.value));
      button.disabled = option.disabled;
      button.onclick = () => {
        if (select.value === option.value) return;
        select.value = option.value;
        select.dispatchEvent(new Event('change', { bubbles: true }));
        sync();
      };
      group.append(button);
    }
  };
  select.addEventListener('change', sync);
  new MutationObserver(sync).observe(select, {
    attributes: true,
    attributeFilter: ['hidden', 'disabled', 'data-selected'],
    childList: true,
    subtree: true,
  });
  sync();
}
for (const id of ['rankContent', 'rankRange', 'rankKind', 'rankPeriod']) installFilterChips(id);
function enter() {
  $('login').hidden = true;
  $('app').hidden = false;
  refreshFollowing();
  refreshFavorites();
  refreshWorkFavorites();
  let match = location.hash.match(/^#pixiv-user\/(\d+)\/(home|art|novel|bookmarks)$/);
  if (match) openAuthorPage(match[1], match[2], true);
  else view('home');
}
$('loginForm').onsubmit = async (e) => {
  e.preventDefault();
  try {
    csrf = (
      await api('/login', { method: 'POST', body: JSON.stringify({ password: $('password').value }) })
    ).csrf;
    $('password').value = '';
    enter();
  } catch (e) {
    $('loginError').textContent = e.message;
  }
};
$('logout').onclick = async () => {
  try {
    await window.rmanReadingTools?.beforeLogout();
  } catch (e) {
    notice('无法清除本机离线章节，请重试');
    return;
  }
  await api('/api/logout', { method: 'POST' });
  location.reload();
};
$('homeTab').onclick = () => view('home');
$('workFavoritesTab').onclick = () => view('workFavorites');
$('workFavoriteSearch').oninput = renderWorkFavorites;
$('libraryTab').onclick = () => view('library');
$('searchTab').onclick = () => view('search');
$('goSearch').onclick = () => homeSearchSource();
$('localSearch').oninput = renderLibrary;
$('followingTab').onclick = () => view('following');
const rankCatalogueSources = new Set(['lezhin', 'komiic', 'dm5', 'dongman', 'baozimh']);
const siteRankSources = new Set([
  'pixiv',
  'jm',
  'mangadex',
  'yymanhua',
  'danbooru',
  'yandere',
  'safebooru',
  'lezhin',
  'komiic',
]);
let rankPage = 1,
  rankGeneration = 0,
  rankNextPage = null,
  rankTrail = [];
function resetRankPage() {
  rankPage = 1;
  rankNextPage = null;
  rankTrail = [];
}
function rankAllowsAdult() {
  return r18Mode && window.__canR18 !== false;
}
function rankSortLabels(src) {
  if (src === 'mangadex') return { popular: '关注最多', rating: '评分最高', updated: '最近更新' };
  if (src === 'danbooru') return { popular: '评分最高', rating: '收藏最多', updated: '最新上传' };
  if (src === 'yandere') return { popular: '评分最高', rating: '投票排行', updated: '最新上传' };
  return { popular: '热门排行', rating: '高分精选', updated: '最新上传' };
}
function applyRankFilters(src) {
  const content = $('rankContent'),
    range = $('rankRange'),
    canUseRookie = src === 'pixiv' && content.value === 'illust';
  for (const option of range.options) {
    if (option.value === 'rookie') {
      if (option.hidden === canUseRookie) option.hidden = !canUseRookie;
      if (option.disabled === canUseRookie) option.disabled = !canUseRookie;
    }
  }
  if (!canUseRookie && range.value === 'rookie') range.value = 'daily';
  range.dataset.selected = range.value;
  content.hidden = src !== 'pixiv';
  range.hidden = src !== 'pixiv' && src !== 'jm';
  $('yyRankSort').hidden = src !== 'yymanhua';
  const sort = $('mdRankSort'),
    sortNames = rankSortLabels(src);
  sort.hidden = src !== 'mangadex' && !isBooru(src);
  sort.setAttribute('aria-label', srcLabel(src) + ' 排行方式');
  for (const option of sort.options) option.textContent = sortNames[option.value] || option.textContent;
}
function rankLabel(src) {
  if (rankCatalogueSources.has(src)) return srcLabel(src) + ' · 来源待确认';
  const label = (id) => $(id).selectedOptions[0]?.textContent || '';
  if (src === 'pixiv') return 'Pixiv · ' + label('rankContent') + ' · ' + label('rankRange');
  if (src === 'jm') return 'JMComic · ' + label('rankRange');
  if (src === 'yymanhua') return srcLabel(src) + ' · ' + label('yyRankSort');
  return srcLabel(src) + ' · ' + label('mdRankSort');
}
function rankEmpty(g, message, retry = false) {
  const state = el('div', 'rank-empty');
  state.append(el('p', '', message));
  if (retry) {
    const button = el('button', 'quiet', '重试');
    button.type = 'button';
    button.onclick = () => loadRank();
    state.append(button);
  }
  g.replaceChildren(state);
}
$('rankTab').onclick = () => {
  resetRankPage();
  view('rank');
};
for (const id of ['rankSource', 'rankContent', 'rankRange', 'mdRankSort', 'yyRankSort'])
  $(id).onchange = () => {
    resetRankPage();
    loadRank();
  };
function moveRankPage(delta) {
  if (delta < 0) {
    if (rankPage === 1) return;
    rankPage = rankTrail.pop() || 1;
  } else {
    if (!rankNextPage) return;
    rankTrail.push(rankPage);
    rankPage = rankNextPage;
  }
  loadRank();
  $('rankView').scrollIntoView({ block: 'start' });
}
$('rankNext').onclick = () => moveRankPage(1);
$('rankPrev').onclick = () => moveRankPage(-1);
async function loadRank() {
  syncR18UI();
  const generation = ++rankGeneration,
    g = $('rankResults'),
    src = $('rankSource').value;
  const status = $('rankStatus'),
    note = $('rankSourceNote'),
    allowAdult = rankAllowsAdult();
  applyRankFilters(src);
  const kind = $('rankContent').value,
    period = $('rankRange').value,
    requestedPage = rankPage;
  const finish = (message, next = null) => {
    if (generation !== rankGeneration) return;
    rankNextPage = next;
    status.textContent = message;
    g.setAttribute('aria-busy', 'false');
    $('rankPager').hidden = requestedPage <= 1 && !next;
    $('rankPrev').hidden = requestedPage <= 1;
    $('rankNext').hidden = !next;
    $('rankPageLabel').textContent = '第 ' + requestedPage + ' 页';
  };
  $('rankPager').hidden = true;
  rankNextPage = null;
  note.textContent = rankLabel(src);
  note.removeAttribute('data-kind');
  status.textContent = '正在加载…';
  g.setAttribute('aria-busy', 'true');
  rankEmpty(g, '正在读取来源内容…');
  try {
    let d;
    if (isR18Site(src) && !allowAdult) {
      rankEmpty(g, '该来源受当前账号或内容设置限制。');
      finish('来源受限');
      return;
    }
    if (rankCatalogueSources.has(src)) {
      d = await api('/api/rank-catalogue/' + src + '?' + new URLSearchParams({ page: requestedPage }));
    } else if (src === 'yymanhua') {
      d = await api('/api/yy/rank?' + new URLSearchParams({ order: $('yyRankSort').value }));
    } else if (src === 'copymanga') {
      d = await api('/api/copy/rank?' + new URLSearchParams({ period, page: requestedPage }));
    } else if (src === 'mangadex') {
      d = await api(
        '/api/mangadex/rank?' + new URLSearchParams({ order: $('mdRankSort').value, page: requestedPage }),
      );
    } else if (isBooru(src)) {
      d = await api(
        '/api/booru/' +
          src +
          '/rank?' +
          new URLSearchParams({
            order: $('mdRankSort').value,
            page: requestedPage,
            ...(allowAdult ? { r18: '1' } : {}),
          }),
      );
    } else if (src === 'jm') {
      for (let i = 0; i < 120; i++) {
        if (generation !== rankGeneration) return;
        d = await api('/api/jm-rank?' + new URLSearchParams({ period, page: requestedPage }));
        if (!d.pending) break;
        await new Promise((resolve) => setTimeout(resolve, 1000));
      }
      if (d?.pending) throw Error('JM 排行加载超时');
    } else if (src === 'pixiv') {
      d = await api('/api/pixiv-rank?' + new URLSearchParams({ kind, period, page: requestedPage }));
      await refreshFavorites().catch(() => {});
    } else {
      throw Error('该来源尚未配置排行');
    }
    if (generation !== rankGeneration) return;
    const rows = Array.isArray(d.items) ? d.items : [];
    const items = rows.filter(
      (x) =>
        x &&
        typeof x === 'object' &&
        ((allowAdult && rankAllowsAdult()) || !isR18Item({ ...x, source: x.source || src })),
    );
    const catalogue = rankCatalogueSources.has(src);
    if (catalogue) {
      const label =
        typeof d.label === 'string' && d.label.trim() ? d.label.trim() : srcLabel(src) + ' · 来源内容';
      note.textContent = label;
      if (typeof d.kind === 'string' && d.kind) note.dataset.kind = d.kind;
      if (d.kind === 'selection' && !label.includes('非官方榜单'))
        note.textContent = label + '（非官方榜单）';
    } else {
      note.dataset.kind = 'rank';
    }
    g.replaceChildren();
    for (const item of items) {
      if (catalogue || src === 'copymanga') {
        g.append(homeCard(src, { ...item, source: src }));
        continue;
      }
      if (src === 'jm') jmCard(item, g);
      else if (src === 'mangadex') mdCard(item, g);
      else if (src === 'yymanhua') yyCard(item, g);
      else if (isBooru(src)) booruCard({ ...item, source: src }, g);
      else pixCard(item, g, kind === 'novel' ? 'novel' : 'art');
      const card = g.lastElementChild;
      if (card && ['mangadex', 'yymanhua'].includes(src) && !card.querySelector('.wc-open-btn')) {
        const detail = el('button', 'quiet wc-open-btn', '详情 · 关系树');
        detail.type = 'button';
        detail.onclick = () =>
          window.openWorkDetail({
            ...item,
            source: src,
            work_id: item.id,
            cover: item.thumb,
            showTree: true,
          });
        (card.querySelector('.card-body') || card).append(detail);
      }
    }
    if (d.pagination_status === 'upstream_page_mismatch') {
      rankEmpty(g, '上游未返回请求的页码，请重试。', true);
      finish('来源页码未确认');
      return;
    }
    if (!items.length)
      rankEmpty(g, rows.length ? '当前内容筛选条件下暂无可显示作品。' : '该来源本页暂无作品。');
    const explicit = Object.prototype.hasOwnProperty.call(d, 'next_page');
    const next =
      d.more === true
        ? explicit
          ? Number.isInteger(d.next_page) && d.next_page > requestedPage
            ? d.next_page
            : null
          : requestedPage + 1
        : null;
    const explanation =
      {
        next_unavailable: '下一页暂时无法确认。',
        safety_limit: '已达到安全页数上限。',
      }[d.pagination_status] || '';
    finish(
      (items.length ? '本页 ' + items.length + ' 部作品' : '本页没有可显示的作品') +
        (explanation ? ' · ' + explanation : ''),
      next,
    );
  } catch (e) {
    if (generation !== rankGeneration) return;
    rankEmpty(g, e.message || '加载失败，请重试。', true);
    finish('来源暂不可用');
  }
}
async function loadHistory() {
  try {
    let items = (await api('/api/search-history')).items,
      g = $('historyItems');
    g.replaceChildren();
    if (!items.length) {
      g.append(el('span', 'muted', '暂无搜索历史'));
      return;
    }
    for (let h of items) {
      let row = el('div', 'history-row'),
        b = el('button', 'quiet', h.q),
        tag = el('span', 'muted', srcLabel(h.source));
      b.onclick = () => restoreHistory(h);
      let del = el('button', 'quiet', '删除');
      del.onclick = async () => {
        try {
          await api('/api/search-history/' + h.id, { method: 'DELETE' });
          loadHistory();
        } catch (e) {
          notice(e.message);
        }
      };
      row.append(b, tag, del);
      g.append(row);
    }
  } catch (e) {
    notice(e.message);
  }
}
async function recordHistory() {
  try {
    await api('/api/search-history', {
      method: 'POST',
      body: JSON.stringify({ q: query, source, mode, tab: source === 'pixiv' ? pixTab : 'art' }),
    });
    if ($('historyPanel').open) loadHistory();
  } catch (e) {
    notice('搜索历史保存失败');
  }
}
function restoreHistory(h) {
  $('source').value = h.source;
  pixTab = h.tab;
  authorNovelId = '';
  authorBookmarkId = '';
  updateSearchMode();
  $('mode').value = h.mode;
  updateSearchInput();
  $('query').value = h.q;
  query = h.q;
  mode = h.mode;
  source = h.source;
  page = 1;
  recordHistory();
  search();
}
$('historyPanel').ontoggle = () => {
  if ($('historyPanel').open) loadHistory();
};
$('clearHistory').onclick = async () => {
  if (!confirm('清空全部搜索历史？')) return;
  try {
    await api('/api/search-history', { method: 'DELETE' });
    loadHistory();
  } catch (e) {
    notice(e.message);
  }
};
$('searchForm').onsubmit = (e) => {
  e.preventDefault();
  authorNovelId = '';
  authorBookmarkId = '';
  query = $('query').value.trim();
  mode = $('mode').value;
  source = $('source').value;
  jmOrder = $('jmOrder').value;
  page = 1;
  if (query) {
    recordHistory();
    search();
  }
};
$('next').onclick = () => {
  page++;
  search();
};
fetch('/session')
  .then((r) => r.json())
  .then((d) => {
    csrf = d.csrf;
    if (d.logged) enter();
    else $('login').hidden = false;
  })
  .catch(() => {
    $('login').hidden = false;
  });

$('settingsTab').onclick = async () => {
  view('settings');
  try {
    let d = await api('/api/pixiv-session');
    $('pixivStatus').textContent = d.configured
      ? '已保存会话，是否有效由 Pixiv 验证'
      : '尚未连接 Pixiv 账号';
  } catch (e) {
    notice(e.message);
  }
};
$('pixivForm').onsubmit = async (e) => {
  e.preventDefault();
  try {
    await api('/api/pixiv-session', {
      method: 'POST',
      body: JSON.stringify({ cookie: $('pixivCookie').value }),
    });
    $('pixivCookie').value = '';
    $('pixivStatus').textContent = '会话已加密保存，尚未验证有效性';
    notice('已保存');
  } catch (e) {
    notice(e.message);
  }
};
$('removeSession').onclick = async () => {
  try {
    await api('/api/pixiv-session', { method: 'DELETE' });
    $('pixivStatus').textContent = '尚未连接 Pixiv 账号';
    notice('会话已移除');
  } catch (e) {
    notice(e.message);
  }
};

// Keep each cover at its natural aspect ratio in the gallery.
if ('ResizeObserver' in window && 'MutationObserver' in window) {
  document.documentElement.classList.add('masonry');
  const observed = new Set();
  const sizeCard = (card) => {
    if (!card.isConnected) return;
    const height = card.getBoundingClientRect().height;
    if (!height) return;
    const span = 'span ' + Math.ceil((height + 18) / 4);
    if (card.style.gridRowEnd !== span) card.style.gridRowEnd = span;
  };
  const sizes = new ResizeObserver((entries) => entries.forEach((e) => sizeCard(e.target)));
  let scheduled = false;
  const scanCards = () => {
    scheduled = false;
    for (const card of observed) {
      if (!card.isConnected) {
        sizes.unobserve(card);
        observed.delete(card);
      }
    }
    document.querySelectorAll('.grid > .card').forEach((card) => {
      if (!observed.has(card)) {
        observed.add(card);
        sizes.observe(card);
      }
      sizeCard(card);
    });
  };
  const mutations = new MutationObserver(() => {
    if (!scheduled) {
      scheduled = true;
      requestAnimationFrame(scanCards);
    }
  });
  mutations.observe(document.body, { childList: true, subtree: true });
  requestAnimationFrame(scanCards);
}

let mdSelection = null,
  mdOffset = 0,
  mdGeneration = 0;
function mdCard(x, g) {
  const card = el('article', 'card'),
    body = el('div', 'card-body');
  if (x.thumb) {
    const img = el('img', 'cover');
    img.loading = 'lazy';
    img.alt = x.title;
    img.src = x.thumb;
    img.onclick = () => openMd(x);
    card.append(img);
  }
  body.append(el('div', 'title', x.title), el('div', 'author', x.author), el('div', 'meta', 'MangaDex'));
  if (x.tags?.length) body.append(tagList(x.tags.slice(0, 5)));
  const preview = el('button', '', '预览');
  preview.onclick = () => previewMd(x);
  const chapters = el('button', 'quiet', '查看章节 / 下载');
  chapters.onclick = () => openMd(x);
  body.append(preview, chapters);
  card.append(body);
  g.append(card);
}
function openMd(x) {
  mdSelection = x;
  mdOffset = 0;
  $('mdTitle').textContent = x.title;
  $('mdSource').href = x.url;
  if (!$('mdChapters').open) $('mdChapters').showModal();
  loadMdChapters(true);
}
async function loadMdChapters(reset) {
  if (!mdSelection) return;
  const gen = ++mdGeneration,
    x = mdSelection;
  if (reset) {
    $('mdDownloadAll').disabled = true;
    mdOffset = 0;
    $('mdList').replaceChildren();
  }
  $('mdNext').hidden = true;
  const status = el('p', 'muted', '正在加载章节…');
  $('mdList').append(status);
  try {
    const d = await api(
      '/api/mangadex/manga/' +
        x.id +
        '/chapters?' +
        new URLSearchParams({ lang: $('mdLang').value, page: mdOffset }),
    );
    if (gen !== mdGeneration) return;
    status.remove();
    for (const c of d.items) {
      const row = el('div', 'md-row'),
        label = el(
          'div',
          '',
          [c.number ? '第 ' + c.number + ' 话' : '', c.title].filter(Boolean).join(' · ') || '章节',
        );
      label.append(
        el('small', '', [c.lang, c.groups.join('、'), c.pages + ' 页'].filter(Boolean).join(' · ')),
      );
      const actions = el('div', 'md-actions');
      const dl = el('button', 'quiet', '下载');
      dl.onclick = () => saveMd(c.id);
      actions.append(dl);
      const b = el('button', '', '阅读');
      b.onclick = async () => {
        b.disabled = true;
        try {
          const info = await api('/api/mangadex/chapter/' + c.id);
          if (!info.pages) throw Error('章节暂无图片');
          $('mdChapters').close();
          read({
            title: x.title + ' · ' + (c.number || c.title || '章节'),
            pages: info.pages,
            mdPreview: true,
            chapterId: c.id,
            groups: c.groups,
            mdManga: x,
            mdChapterChoices: d.items,
            mdTotalPages: d.estimatedPages,
          });
        } catch (e) {
          notice(e.message);
        } finally {
          b.disabled = false;
        }
      };
      actions.append(b);
      row.append(label, actions);
      $('mdList').append(row);
    }
    $('mdDownloadAll').disabled = !$('mdList').querySelector('.md-row');
    if (!$('mdList').children.length) {
      $('mdList').append(el('p', 'muted', '当前语言本页没有可读章节。'));
      if ($('mdLang').value !== 'all') {
        const all = el('button', 'quiet', '查看全部语言');
        all.type = 'button';
        all.onclick = () => {
          $('mdLang').value = 'all';
          loadMdChapters(true);
        };
        $('mdList').append(all);
      }
    }
    mdOffset++;
    $('mdNext').hidden = !d.more;
  } catch (e) {
    if (gen === mdGeneration) status.textContent = e.message;
  }
}
$('mdLang').onchange = () => loadMdChapters(true);
$('mdNext').onclick = () => loadMdChapters(false);
$('mdClose').onclick = () => $('mdChapters').close();
$('mdChapters').onclose = () => {
  mdGeneration++;
};

async function saveMd(id) {
  try {
    await api('/api/mangadex/import/' + id, { method: 'POST' });
    notice('已开始下载本章');
    watch('md' + id);
  } catch (e) {
    notice(e.message);
  }
}
$('mdDownloadAll').onclick = async () => {
  if (!mdSelection || !confirm('下载所选语言的全部可用章节到服务器？最多 1000 章，可能占用大量空间。'))
    return;
  try {
    const d = await api('/api/mangadex/import-manga/' + mdSelection.id, {
      method: 'POST',
      body: JSON.stringify({ lang: $('mdLang').value }),
    });
    notice('已开始批量下载');
    watch(d.id);
  } catch (e) {
    notice(e.message);
  }
};

function previewMd(x) {
  return loadPreview(
    x.title,
    async () => {
      let chapter, choices, estimatedPages;
      for (const lang of ['zh', 'en', 'all']) {
        const d = await api('/api/mangadex/manga/' + x.id + '/chapters?' + new URLSearchParams({ lang }));
        if (d.items?.length) {
          chapter = d.items[0];
          choices = d.items;
          estimatedPages = d.estimatedPages;
          break;
        }
      }
      if (!chapter) throw Error('暂无可预览的在线章节');
      const info = await api('/api/mangadex/chapter/' + chapter.id);
      if (!info.pages) throw Error('暂无预览图片');
      return {
        title: x.title + ' · ' + (chapter.number || chapter.title || '章节'),
        pages: info.pages,
        mdPreview: true,
        chapterId: chapter.id,
        groups: chapter.groups,
        mdManga: x,
        mdChapterChoices: choices,
        mdTotalPages: estimatedPages,
      };
    },
    () => previewMd(x),
  );
}

// Each source supplies its cover and preview behavior. Homepage sections come
// from the server's source registry and use the same APIs as the rank view.
const homeAdapters = {
  jm: { cover: (x) => '/api/jm-cover/' + x.id, preview: (x) => previewJm(x.id), searchMode: 'tag' },
  pixiv: { cover: (x) => pixMedia(x.thumb), preview: (x) => previewArt(x), searchMode: 'tag' },
  mangadex: { cover: (x) => x.thumb, preview: (x) => previewMd(x), searchMode: 'tag' },
  dm5: { cover: (x) => x.thumb, preview: (x) => previewDong(x), searchMode: 'title' },
  dongman: { cover: (x) => x.thumb, preview: (x) => previewDong(x), searchMode: 'title' },
  baozimh: { cover: (x) => x.thumb, preview: (x) => previewBao(x), searchMode: 'title' },
  yymanhua: { cover: (x) => x.thumb, preview: (x) => previewYy(x), searchMode: 'title' },
  danbooru: {
    cover: (x) => x.thumb + (x.r18 && r18Mode ? '&r18=1' : ''),
    preview: (x) => previewBooru(x),
    searchMode: 'tag',
  },
  yandere: {
    cover: (x) => x.thumb + (x.r18 && r18Mode ? '&r18=1' : ''),
    preview: (x) => previewBooru(x),
    searchMode: 'tag',
  },
  safebooru: {
    cover: (x) => x.thumb + (x.r18 && r18Mode ? '&r18=1' : ''),
    preview: (x) => previewBooru(x),
    searchMode: 'tag',
  },
};
function booruCard(x, g) {
  const card = el('article', 'card'),
    body = el('div', 'card-body');
  if (x.thumb) {
    const img = el('img', 'cover');
    img.loading = 'lazy';
    img.alt = x.title;
    img.src = x.thumb + (x.r18 && r18Mode ? '&r18=1' : '');
    img.onclick = () => previewBooru(x);
    card.append(img);
  }
  body.append(
    el('div', 'title', x.title),
    el('div', 'author', x.author),
    el('div', 'meta', BOORU_NAMES[x.source] || x.source),
  );
  if (x.tags?.length) body.append(tagList(x.tags.slice(0, 5)));
  const preview = el('button', '', '预览');
  preview.onclick = () => previewBooru(x);
  const dl = el('button', 'quiet', '下载到图库');
  dl.onclick = () => saveBooru(x.source, x.id);
  body.append(preview, dl);
  card.append(body);
  g.append(card);
}
function previewBooru(x) {
  read({
    title: x.title,
    pages: 1,
    booruPreview: true,
    booruSite: x.source,
    id: x.id,
    url: x.url,
    favoriteItem: x,
  });
}
async function saveBooru(site, id) {
  try {
    await api('/api/booru/' + site + '/import/' + id + (r18Mode ? '?r18=1' : ''), { method: 'POST' });
    notice('已开始下载');
    watch(site + id);
  } catch (e) {
    notice(e.message);
  }
}
let homeSources = [],
  homeSource = r18Mode ? 'jm' : 'mangadex',
  homeGeneration = 0,
  globalSearchRun = null;
const homeCache = new Map();
async function homeSectionData(section) {
  const params = new URLSearchParams({ ...section.params, page: 1, ...(r18Mode ? { r18: '1' } : {}) }),
    url = section.path + '?' + params;
  const cached = homeCache.get(url);
  if (cached && Date.now() - cached.time < 300000) return cached.items;
  for (let i = 0; i < 120; i++) {
    const r = await api(url);
    if (!r.pending) {
      const items = r.items || [];
      homeCache.set(url, { time: Date.now(), items });
      return items;
    }
    await new Promise((resolve) => setTimeout(resolve, 1000));
  }
  throw Error('来源响应超时');
}
async function loadHome() {
  try {
    refreshWorkFavorites().catch(() => {});
    if (!homeSources.length) homeSources = (await api('/api/home-sources')).sources;
    syncGlobalSearchScope(homeSources);
    if (!homeSources.some((s) => s.id === homeSource)) homeSource = homeSources[0]?.id;
    renderHome();
  } catch (e) {
    $('homeSections').replaceChildren(el('p', 'empty', e.message));
  }
}
function renderHome() {
  const gen = ++homeGeneration,
    config = homeSources.find((s) => s.id === homeSource);
  if (!config) return;
  const tabs = $('homeSources');
  tabs.replaceChildren();
  const visibleHome = r18Mode ? homeSources : homeSources.filter((s) => !isR18Site(s.id));
  if (!visibleHome.some((s) => s.id === homeSource)) homeSource = visibleHome[0]?.id || 'mangadex';
  for (const s of visibleHome) {
    const b = el('button', 'home-source', s.name);
    b.setAttribute('aria-pressed', String(s.id === homeSource));
    b.onclick = () => {
      if (homeSource !== s.id) {
        homeSource = s.id;
        renderHome();
      }
    };
    tabs.append(b);
  }
  const keywords = $('homeKeywords');
  keywords.hidden = true;
  keywords.replaceChildren();
  const root = $('homeSections');
  root.replaceChildren();
  const counts = new Map();
  const hero = el('div', 'home-hero-slot');
  root.append(hero);
  function showKeywords() {
    const list = [...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 12);
    keywords.hidden = !list.length;
    keywords.replaceChildren();
    if (!list.length) return;
    keywords.append(el('span', 'home-keyword-label', '来源标签'));
    for (const [tag] of list) {
      const b = el('button', 'home-keyword', tag);
      b.onclick = () => homeSearchSource(tag, true);
      keywords.append(b);
    }
  }
  for (const section of config.sections) {
    const block = el('section', 'home-section'),
      head = el('div', 'home-section-head');
    head.append(el('h2', '', section.title));
    const more = el('button', 'quiet', siteRankSources.has(config.id) ? '查看榜单 →' : '查看排行与精选 →');
    more.onclick = () => homeOpenRank(config.id, section.rank);
    head.append(more);
    block.append(head);
    const rail = el('div', 'home-rail');
    rail.append(el('p', 'muted', '正在加载…'));
    block.append(rail);
    root.append(block);
    homeSectionData(section)
      .then((items) => {
        if (gen !== homeGeneration) return;
        rail.replaceChildren();
        if (!items.length) {
          rail.append(el('p', 'muted', '该来源暂无内容'));
          return;
        }
        if (section.id === 'recommended' && filterR18(items).length)
          renderHomeHero(hero, config, filterR18(items)[0]);
        for (const x of filterR18(items)) {
          for (const tag of x.tags || [])
            if (typeof tag === 'string') counts.set(tag, (counts.get(tag) || 0) + 1);
        }
        showKeywords();
        for (const x of filterR18(items).slice(0, 12)) rail.append(homeCard(config.id, x));
      })
      .catch((e) => {
        if (gen !== homeGeneration) return;
        rail.replaceChildren();
        const retry = el('button', 'quiet', '重试');
        retry.onclick = renderHome;
        rail.append(el('p', 'muted', e.message), retry);
      });
  }
}
function homeCard(id, x, { showAuthor = true } = {}) {
  const adapter = homeAdapters[id],
    card = el('article', 'home-card');
  const b = el('button', 'home-card-open');
  b.type = 'button';
  const img = el('img', 'home-cover');
  img.alt = '';
  img.loading = 'lazy';
  if (adapter?.cover(x)) img.src = adapter.cover(x);
  b.append(img, el('span', 'home-card-title', x.title || '未命名'));
  b.onclick = () => adapter?.preview(x);
  card.append(b);
  const favorite = el('button', 'home-favorite quiet');
  bindWorkFavorite(favorite, { ...x, source: id });
  card.append(favorite);
  if (id === 'dm5') {
    const chapters = el('button', 'home-favorite quiet', '章节');
    chapters.onclick = () => openDong({ ...x, source: id });
    card.append(chapters);
  }
  if (showAuthor && x.author) card.append(el('span', 'home-card-author', x.author));
  return card;
}
function homeSearchSource(tag = '', isTag = false) {
  $('globalQuery').value = tag;
  if (tag) startGlobalSearch(tag);
  else $('globalQuery').focus();
}
function homeOpenRank(id, settings = {}) {
  syncR18UI();
  const picker = $('rankSource'),
    option = Array.from(picker.options).find((o) => o.value === id);
  if (!option) {
    notice('该来源尚未配置排行');
    return;
  }
  if (option.disabled) {
    notice('该来源受当前账号或内容设置限制');
    return;
  }
  picker.value = id;
  if (settings.kind && id === 'pixiv') $('rankContent').value = settings.kind;
  if (settings.period && (id === 'pixiv' || id === 'jm')) $('rankRange').value = settings.period;
  if (settings.order) $(id === 'yymanhua' ? 'yyRankSort' : 'mdRankSort').value = settings.order;
  for (const key of ['rankContent', 'rankRange']) {
    const select = $(key);
    select.dataset.selected = select.value;
  }
  resetRankPage();
  view('rank');
}

function renderHomeHero(slot, config, x) {
  const adapter = homeAdapters[config.id];
  if (!adapter) return;
  const hero = el('article', 'home-hero'),
    art = el('div', 'home-hero-art'),
    copy = el('div', 'home-hero-copy');
  const url = adapter.cover(x);
  if (url) {
    const bg = el('img', 'home-hero-bg');
    bg.alt = '';
    bg.src = url;
    art.append(bg);
    const cover = el('img', 'home-hero-cover');
    cover.alt = '';
    cover.src = url;
    art.append(cover);
  }
  copy.append(
    el('p', 'home-kicker', config.name + ' · ' + config.sections.find((s) => s.id === 'recommended').title),
    el('h2', '', x.title || '未命名'),
  );
  if (x.author) copy.append(el('p', 'muted', x.author));
  if (x.tags?.length) copy.append(tagList(x.tags.slice(0, 4)));
  const actions = el('div', 'home-hero-actions');
  const b = el('button', '', '预览作品');
  b.onclick = () => adapter.preview(x);
  actions.append(b);
  const favorite = el('button', 'quiet');
  bindWorkFavorite(favorite, { ...x, source: config.id });
  actions.append(favorite);
  copy.append(actions);
  hero.append(copy, art);
  slot.replaceChildren(hero);
}

(() => {
  syncR18UI();
  updateSearchMode();
  const brand = document.querySelector('.brand');
  if (!brand) return;
  brand.style.cursor = 'pointer';
  brand.style.userSelect = 'none';
  let clicks = 0,
    timer = null;
  brand.addEventListener('click', () => {
    clicks++;
    clearTimeout(timer);
    timer = setTimeout(() => {
      clicks = 0;
    }, 2500);
    if (clicks >= 5) {
      clicks = 0;
      clearTimeout(timer);
      if (window.__canR18 === false) {
        notice('普通用户禁止开启 R18 模式');
        return;
      }
      const msg = r18Mode
        ? '当前已开启 R18 模式，是否关闭并重新隐藏 R18 站点与内容？'
        : '是否开启 R18 模式？（将显示隐藏站点并解除 R18 内容过滤）';
      if (confirm(msg)) {
        r18Mode = !r18Mode;
        localStorage.setItem('rman_r18', r18Mode ? '1' : '0');
        homeCache.clear();
        const previousSearch = globalSearchRun;
        syncR18UI();
        if (previousSearch && previousSearch === globalSearchRun)
          startGlobalSearch(previousSearch.query, { reveal: false });
        updateSearchMode();
        if (!$('homeView').hidden) loadHome();
        else if (!$('rankView').hidden) loadRank(true);
        else if (!$('libraryView').hidden) loadLibrary();
        notice(r18Mode ? '已开启 R18 模式' : '已关闭 R18 模式');
      }
    }
  });
})();

let yySelection = null,
  yyGeneration = 0;
function yyCard(x, g) {
  const card = el('article', 'card'),
    body = el('div', 'card-body');
  if (x.thumb) {
    const img = el('img', 'cover');
    img.loading = 'lazy';
    img.alt = x.title;
    img.src = x.thumb;
    img.onclick = () => previewYy(x);
    card.append(img);
  }
  body.append(
    el('div', 'title', x.title),
    el('div', 'author', x.author || 'YY漫画'),
    el('div', 'meta', 'YY漫画 · ' + x.id),
  );
  const p = el('button', '', '预览');
  p.onclick = () => previewYy(x);
  const c = el('button', 'quiet', '章节 / 下载');
  c.onclick = () => openYy(x);
  body.append(p, c);
  card.append(body);
  g.append(card);
}
function previewYy(x, cid = null, known = null) {
  return loadPreview(
    x.title,
    async () => {
      const work = known || (await api('/api/yy/work/' + x.id));
      const chapter =
        (cid && work.chapters.find((c) => String(c.id) === String(cid))?.id) || work.chapters[0]?.id;
      if (!chapter) throw Error('暂无公开章节');
      const d = await api('/api/yy/chapter/' + chapter);
      return {
        title: work.title + ' · ' + d.title,
        pages: d.pages,
        yyPreview: true,
        chapterId: chapter,
        yyManga: work,
        yyChoices: work.chapters,
        yyTotal: work.chapters.reduce((n, c) => n + (c.pages || 0), 0),
      };
    },
    () => previewYy(x, cid, known),
  );
}
async function openYy(x) {
  const gen = ++yyGeneration;
  yySelection = null;
  $('yyTitle').textContent = x.title;
  $('yySource').href = 'https://www.yymanhua.com/' + x.id + 'yy/';
  $('yyList').replaceChildren(el('p', 'muted', '正在加载章节…'));
  $('yyDownloadAll').disabled = true;
  if (!$('yyChapters').open) $('yyChapters').showModal();
  try {
    const work = await api('/api/yy/work/' + x.id);
    if (gen !== yyGeneration) return;
    yySelection = work;
    $('yyDownloadAll').disabled = false;
    $('yyTitle').textContent = work.title;
    const list = $('yyList');
    list.replaceChildren();
    for (const c of work.chapters) {
      const row = el('div', 'md-row'),
        label = el('div', '', c.title),
        actions = el('div', 'md-actions');
      if (c.pages) label.append(el('small', '', c.pages + ' 页'));
      const p = el('button', '', '阅读');
      p.onclick = () => {
        $('yyChapters').close();
        previewYy(work, c.id, work);
      };
      const d = el('button', 'quiet', '下载');
      d.onclick = () => saveYy(c.id, work.id);
      actions.append(d, p);
      row.append(label, actions);
      list.append(row);
    }
    if (!work.chapters.length) list.append(el('p', 'muted', '暂无公开章节'));
  } catch (e) {
    if (gen === yyGeneration) $('yyList').replaceChildren(el('p', 'muted', e.message));
  }
}
$('yyClose').onclick = () => $('yyChapters').close();
$('yyChapters').onclose = () => {
  yyGeneration++;
};
async function saveYy(cid, mid) {
  try {
    await api('/api/yy/import/' + cid, { method: 'POST', body: JSON.stringify({ mid }) });
    notice('已开始下载本章');
    watch('yyc' + cid);
  } catch (e) {
    notice(e.message);
  }
}
$('yyDownloadAll').onclick = async () => {
  if (!yySelection || !confirm('下载这部作品的全部章节到服务器？可能占用大量空间。')) return;
  try {
    const d = await api('/api/yy/import-work/' + yySelection.id, { method: 'POST' });
    notice('已开始批量下载');
    watch(d.id);
  } catch (e) {
    notice(e.message);
  }
};

// Bookmarks refer to source works, independently of downloaded library items.
let workFavorites = new Map(),
  workFavoritesLoading = null,
  workFavoritesLoaded = false;
const workKey = (x) => (x?.source && x?.id ? x.source + '/' + x.id : '');
async function refreshWorkFavorites(force = false) {
  if (workFavoritesLoading) return workFavoritesLoading;
  if (workFavoritesLoaded && !force) return;
  workFavoritesLoading = (async () => {
    const d = await api('/api/work-favorites');
    workFavorites = new Map((d.items || []).map((x) => [workKey(x), x]));
    workFavoritesLoaded = true;
    syncWorkFavoriteButtons();
  })();
  try {
    await workFavoritesLoading;
  } finally {
    workFavoritesLoading = null;
  }
}
function readerFavoriteItem(x) {
  if (x.favoriteItem) return x.favoriteItem;
  if (x.dongPreview) return x.dongManga;
  if (x.baoPreview) return { ...x.baoManga, source: 'baozimh' };
  if (x.yyPreview) return { ...x.yyManga, source: 'yymanhua' };
  if (x.mdPreview && x.mdManga) return { ...x.mdManga, source: 'mangadex' };
  if (x.jmPreview) return { ...x, source: 'jm', thumb: '/api/jm-cover/' + x.id };
  if (x.artUrls) return { ...x, source: 'pixiv' };
  return null;
}
function syncWorkFavoriteButtons() {
  for (const b of document.querySelectorAll('[data-work-favorite]')) {
    const selected = workFavorites.has(b.dataset.workFavorite);
    b.textContent = selected ? '已收藏' : '收藏';
    b.setAttribute('aria-pressed', String(selected));
  }
}
function bindWorkFavorite(button, item) {
  const key = workKey(item);
  if (!key) {
    button.hidden = true;
    return;
  }
  button.dataset.workFavorite = key;
  const selected = workFavorites.has(key);
  button.textContent = selected ? '已收藏' : '收藏';
  button.setAttribute('aria-pressed', String(selected));
  button.onclick = async () => {
    button.disabled = true;
    try {
      await refreshWorkFavorites();
      const exists = workFavorites.has(key);
      const path =
        '/api/work-favorites/' + encodeURIComponent(item.source) + '/' + encodeURIComponent(item.id);
      const d = await api(path, {
        method: exists ? 'DELETE' : 'POST',
        ...(!exists
          ? {
              body: JSON.stringify({
                title: item.title,
                author: item.author,
                thumb: item.thumb,
                tags: item.tags,
                pages: item.pages,
                r18: item.r18,
                xRestrict: item.xRestrict,
                x_restrict: item.x_restrict,
                contentRating: item.contentRating,
              }),
            }
          : {}),
      });
      if (exists) workFavorites.delete(key);
      else workFavorites.set(key, d.item);
      syncWorkFavoriteButtons();
      if (!$('workFavoritesView').hidden) renderWorkFavorites();
      if (item.source === 'pixiv') refreshFavorites();
      notice(exists ? '已取消收藏' : '已加入我的收藏');
    } catch (e) {
      notice(e.message);
    } finally {
      button.disabled = false;
    }
  };
}
async function showWorkFavorites() {
  try {
    await refreshWorkFavorites(true);
    renderWorkFavorites();
  } catch (e) {
    notice(e.message);
  }
}
function renderWorkFavorites() {
  const root = $('workFavoriteGrid'),
    q = $('workFavoriteSearch').value.trim().toLowerCase();
  root.replaceChildren();
  const items = filterR18([...workFavorites.values()]).filter((x) =>
    [x.title, x.author, x.source].some((v) =>
      String(v || '')
        .toLowerCase()
        .includes(q),
    ),
  );
  for (const x of items) if (homeAdapters[x.source]) root.append(homeCard(x.source, x));
  if (!root.children.length)
    root.append(el('div', 'empty', q ? '没有匹配的收藏' : '还没有收藏，在首页或预览时点击收藏'));
}

// Baozi public catalogue and chapter reader.
function baoCard(x, g) {
  const card = el('article', 'card'),
    body = el('div', 'card-body');
  if (x.thumb) {
    const img = el('img', 'cover');
    img.loading = 'lazy';
    img.alt = x.title;
    img.src = x.thumb;
    img.onclick = () => previewBao(x);
    card.append(img);
  }
  body.append(
    el('div', 'title', x.title),
    el('div', 'author', x.author || '包子漫画'),
    el('div', 'meta', '包子漫画'),
  );
  const p = el('button', '', '预览');
  p.onclick = () => previewBao(x);
  const c = el('button', 'quiet', '章节 / 下载');
  c.onclick = () => openBao(x);
  body.append(p, c);
  card.append(body);
  g.append(card);
}
function previewBao(x, cid = null, known = null) {
  return loadPreview(
    x.title,
    async () => {
      const work = known || (await api('/api/bao/work/' + x.id));
      const c = (cid && work.chapters.find((c) => String(c.id) === String(cid))) || work.chapters[0];
      if (!c) throw Error('暂无公开章节');
      const d = await api('/api/bao/chapter/' + c.slug + '/' + c.id);
      return {
        title: work.title + ' · ' + c.title,
        pages: d.pages,
        baoPreview: true,
        chapterId: c.id,
        baoChapterSlug: c.slug,
        baoManga: work,
      };
    },
    () => previewBao(x, cid, known),
  );
}
let baoSelection = null,
  baoGeneration = 0;
async function openBao(x) {
  const gen = ++baoGeneration;
  baoSelection = null;
  $('baoTitle').textContent = x.title;
  $('baoSource').href = 'https://www.baozimh.com/comic/' + x.id;
  $('baoList').replaceChildren(el('p', 'muted', '正在加载章节…'));
  if (!$('baoChapters').open) $('baoChapters').showModal();
  try {
    const w = await api('/api/bao/work/' + x.id);
    if (gen !== baoGeneration) return;
    baoSelection = w;
    $('baoTitle').textContent = w.title;
    const list = $('baoList');
    list.replaceChildren();
    for (const c of w.chapters) {
      const row = el('div', 'md-row'),
        label = el('div', '', c.title),
        actions = el('div', 'md-actions');
      const p = el('button', '', '阅读');
      p.onclick = () => {
        $('baoChapters').close();
        previewBao(w, c.id, w);
      };
      const d = el('button', 'quiet', '下载');
      d.onclick = () => saveBao(w.id, c.id);
      actions.append(d, p);
      row.append(label, actions);
      list.append(row);
    }
    if (!w.chapters.length) list.append(el('p', 'muted', '暂无公开章节'));
  } catch (e) {
    if (gen === baoGeneration) $('baoList').replaceChildren(el('p', 'muted', e.message));
  }
}
$('baoClose').onclick = () => $('baoChapters').close();
$('baoChapters').onclose = () => {
  baoGeneration++;
};
async function saveBao(slug, cid) {
  try {
    const d = await api('/api/bao/import/' + slug + '/' + cid, { method: 'POST' });
    notice('已开始下载本章');
    watch(d.id);
  } catch (e) {
    notice(e.message);
  }
}
$('baoScan').onclick = async () => {
  try {
    await api('/api/bao/scan', { method: 'POST' });
    notice('已启动扫描，重复确认间隔至少 12 小时');
    updateBaoScan();
  } catch (e) {
    notice(e.message);
  }
};
async function updateBaoScan() {
  try {
    const s = await api('/api/bao/scan');
    $('baoScanStatus').textContent = s.running
      ? '扫描中，已检查 ' + s.checked + ' 部'
      : s.lastRun
        ? '上次扫描 ' +
          new Date(s.lastRun * 1000).toLocaleString() +
          '，清除 ' +
          s.removed +
          ' 部，未确认 ' +
          s.unknown +
          ' 部'
        : '等待首次扫描';
    if (s.running) setTimeout(updateBaoScan, 5000);
  } catch (e) {
    $('baoScanStatus').textContent = e.message;
  }
}
$('settingsTab').addEventListener('click', updateBaoScan);

// Existing source-specific search modes. Komiic and Lezhin are registered
// by their deferred UI modules before search can run.
const globalSearchAdapters = {
  jm: (q) => ({ path: '/api/jm-search', params: { q, mode: 'site', order: 'latest' }, pending: true }),
  pixiv: (q) => ({ path: '/api/search', params: { q, mode: 'title' } }),
  mangadex: (q) => ({ path: '/api/mangadex/search', params: { q, mode: 'title' } }),
  yymanhua: (q) => ({ path: '/api/yy/search', params: { q, mode: 'title' } }),
  dm5: (q) => ({ path: '/api/dm5/search', params: { q } }),
  dongman: (q) => ({ path: '/api/dong/search', params: { q } }),
  baozimh: (q) => ({ path: '/api/bao/search', params: { q }, single: true }),
  danbooru: (q) => ({ path: '/api/booru/danbooru/search', params: { q, mode: 'tag' } }),
  yandere: (q) => ({ path: '/api/booru/yandere/search', params: { q, mode: 'tag' } }),
  safebooru: (q) => ({ path: '/api/booru/safebooru/search', params: { q, mode: 'tag' } }),
};
const GLOBAL_RESULT_LIMIT = 4,
  GLOBAL_SEARCH_CONCURRENCY = 4;
function globalActive(run) {
  return globalSearchRun === run && !run.controller.signal.aborted;
}
function globalAllowsR18() {
  return r18Mode && window.__canR18 !== false;
}
function eligibleGlobalSources(sources, allowR18) {
  const seen = new Set();
  return (sources || []).filter((s) => {
    if (seen.has(s.id) || !Object.hasOwn(globalSearchAdapters, s.id) || (!allowR18 && isR18Site(s.id)))
      return false;
    seen.add(s.id);
    return true;
  });
}
function syncGlobalSearchScope(sources) {
  const select = $('globalSearchScope');
  if (!select) return;
  const current = select.value;
  const options = eligibleGlobalSources(sources, globalAllowsR18());
  const all = el('option', '', '所有站点');
  all.value = 'all';
  select.replaceChildren(
    all,
    ...options.map(({ id, name }) => {
      const option = el('option', '', name || srcLabel(id));
      option.value = id;
      return option;
    }),
  );
  select.value = options.some((x) => x.id === current) ? current : 'all';
}
function clearGlobalSearch() {
  if (globalSearchRun) globalSearchRun.controller.abort();
  globalSearchRun = null;
  $('globalQuery').value = '';
  $('globalSearchResults').hidden = true;
  $('homeBrowse').hidden = false;
  $('globalClear').hidden = true;
  $('globalRows').replaceChildren();
  $('globalStatus').textContent = '';
  $('globalMore').hidden = true;
  if (!$('homeView').hidden && !$('homeSections').children.length) loadHome();
}
function globalDelay(ms, signal) {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(signal.reason);
      return;
    }
    const cancel = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', cancel);
      resolve();
    }, ms);
    signal.addEventListener('abort', cancel, { once: true });
  });
}
async function globalBounded(run, ms, work) {
  const controller = new AbortController(),
    outer = run.controller.signal;
  const abort = () => controller.abort(outer.reason);
  if (outer.aborted) abort();
  else outer.addEventListener('abort', abort, { once: true });
  const timer = setTimeout(() => controller.abort(Error('来源响应超时')), ms);
  let rejectOnAbort;
  try {
    const cancelled = new Promise((_, reject) => {
      rejectOnAbort = () => reject(controller.signal.reason);
      if (controller.signal.aborted) rejectOnAbort();
      else controller.signal.addEventListener('abort', rejectOnAbort, { once: true });
    });
    if (controller.signal.aborted) return await cancelled;
    return await Promise.race([cancelled, work(controller.signal)]);
  } finally {
    clearTimeout(timer);
    outer.removeEventListener('abort', abort);
    if (rejectOnAbort) controller.signal.removeEventListener('abort', rejectOnAbort);
  }
}
async function globalFetchPage(run, source, page) {
  const spec = globalSearchAdapters[source](run.query);
  const params = new URLSearchParams({ ...spec.params, page, ...(run.r18 ? { r18: '1' } : {}) });
  return globalBounded(run, run.scope === 'all' ? 12000 : 35000, async (signal) => {
    while (!signal.aborted) {
      const d = await api(spec.path + '?' + params, { signal });
      if (!spec.pending || !d.pending) return { ...d, more: !spec.single && !!d.more };
      // Pending-only protocols poll the same backend job, never another page.
      await globalDelay(1000, signal);
    }
    throw signal.reason;
  });
}
function safeGlobalItems(run, source, items) {
  return Array.isArray(items)
    ? items.filter((item) => item && (run.r18 || !isR18Item({ ...item, source })))
    : [];
}
function interleaveGlobalResults(lanes) {
  const out = [];
  for (let i = 0; i < GLOBAL_RESULT_LIMIT; i++) {
    for (const lane of lanes) if (lane[i]) out.push(lane[i]);
  }
  return out;
}
async function loadGlobalAll(run, sources) {
  const grid = el('div', 'global-result-grid');
  $('globalRows').replaceChildren(grid);
  const lanes = sources.map(() => []);
  let index = 0,
    failed = 0,
    finished = 0;
  const render = () => {
    if (!globalActive(run)) return;
    grid.replaceChildren(...interleaveGlobalResults(lanes));
    if (finished < sources.length) {
      $('globalStatus').textContent = '正在搜索 ' + finished + ' / ' + sources.length;
    } else if (failed === sources.length && sources.length) {
      $('globalStatus').textContent = '站点暂时不可用，请稍后重试';
    } else if (!grid.children.length) {
      $('globalStatus').textContent = failed ? '没有匹配作品；部分站点未响应' : '没有匹配作品';
    } else {
      $('globalStatus').textContent =
        grid.children.length + ' 部作品' + (failed ? '；' + failed + ' 个站点未响应' : '');
    }
  };
  const worker = async () => {
    while (globalActive(run) && index < sources.length) {
      const slot = index++,
        source = sources[slot].id;
      try {
        const d = await globalFetchPage(run, source, 1);
        if (!globalActive(run)) return;
        const labels = new Set(
          [sources[slot].name, srcLabel(source)].map((name) =>
            String(name || '')
              .trim()
              .toLowerCase(),
          ),
        );
        lanes[slot] = safeGlobalItems(run, source, d.items)
          .slice(0, GLOBAL_RESULT_LIMIT)
          .map((item) =>
            homeCard(source, item, {
              showAuthor: !labels.has(
                String(item.author || '')
                  .trim()
                  .toLowerCase(),
              ),
            }),
          );
      } catch {
        if (!globalActive(run)) return;
        failed++;
      }
      finished++;
      render();
    }
  };
  render();
  await Promise.all(Array.from({ length: Math.min(GLOBAL_SEARCH_CONCURRENCY, sources.length) }, worker));
  if (globalActive(run)) run.loading = false;
}
function globalRow(run, source, page) {
  const block = el('section', 'home-section'),
    head = el('div', 'home-section-head');
  head.append(el('h2', '', run.names[source] || srcLabel(source)));
  if (page > 1) head.append(el('span', 'muted', '第 ' + page + ' 页'));
  const rail = el('div', 'home-rail');
  block.append(head, rail);
  $('globalRows').append(block);
  return rail;
}
async function fillGlobalRow(run, source, page, rail) {
  rail.replaceChildren(el('p', 'muted global-row-status', '正在搜索…'));
  try {
    const d = await globalFetchPage(run, source, page);
    if (!globalActive(run)) return false;
    const items = safeGlobalItems(run, source, d.items);
    rail.replaceChildren();
    for (const x of items) rail.append(homeCard(source, x));
    if (!items.length) rail.append(el('p', 'muted global-row-status', '没有匹配作品'));
    return d.more;
  } catch (e) {
    if (!globalActive(run)) return false;
    const retry = el('button', 'quiet', '重试');
    retry.onclick = () =>
      fillGlobalRow(run, source, page, rail).then((more) => {
        if (
          globalActive(run) &&
          more &&
          !run.next.some((x) => x.source === source && x.page === page + 1)
        ) {
          run.next.push({ source, page: page + 1 });
          updateGlobalEnd(run);
        }
      });
    rail.replaceChildren(el('p', 'muted global-row-status', e.message || '来源暂时不可用'), retry);
    return false;
  }
}
function updateGlobalEnd(run) {
  if (!globalActive(run)) return;
  $('globalMore').hidden = run.loading || !run.next.length;
  $('globalStatus').textContent = run.loading
    ? '正在加载各站点…'
    : run.next.length
      ? '继续下滑加载更多'
      : '已显示所有可用结果';
}
async function loadGlobalRound(run) {
  if (!globalActive(run) || run.scope === 'all' || run.loading || !run.next.length) return;
  run.loading = true;
  const tasks = run.next.splice(0).map((x) => ({ ...x, rail: globalRow(run, x.source, x.page) }));
  updateGlobalEnd(run);
  let index = 0;
  const worker = async () => {
    while (globalActive(run) && index < tasks.length) {
      const task = tasks[index++];
      const more = await fillGlobalRow(run, task.source, task.page, task.rail);
      if (more && globalActive(run) && task.page < 100)
        run.next.push({ source: task.source, page: task.page + 1 });
    }
  };
  await Promise.all(Array.from({ length: Math.min(3, tasks.length) }, worker));
  if (!globalActive(run)) return;
  run.loading = false;
  updateGlobalEnd(run);
  requestAnimationFrame(() => {
    if (
      globalActive(run) &&
      run.next.length &&
      !$('homeView').hidden &&
      $('globalEnd').getBoundingClientRect().top < innerHeight + 100
    )
      loadGlobalRound(run);
  });
}
async function startGlobalSearch(q, { reveal = true } = {}) {
  q = q.trim().slice(0, 120);
  if (!q) return;
  if (globalSearchRun) globalSearchRun.controller.abort();
  const run = {
    query: q,
    r18: globalAllowsR18(),
    scope: $('globalSearchScope')?.value || 'all',
    controller: new AbortController(),
    next: [],
    names: {},
    loading: true,
  };
  globalSearchRun = run;
  prepareGlobalSearchView(q, reveal);
  try {
    const sources = homeSources.length
      ? homeSources
      : (await globalBounded(run, 10000, (signal) => api('/api/home-sources', { signal }))).sources;
    if (!globalActive(run)) return;
    homeSources = sources;
    syncGlobalSearchScope(sources);
    const eligible = eligibleGlobalSources(sources, run.r18);
    if (run.scope === 'all') {
      await loadGlobalAll(run, eligible);
      return;
    }
    const source = eligible.find((s) => s.id === run.scope);
    if (!source) {
      run.loading = false;
      $('globalStatus').textContent = '所选站点当前不可用';
      return;
    }
    run.names[source.id] = source.name;
    run.next.push({ source: source.id, page: 1 });
    run.loading = false;
    await loadGlobalRound(run);
  } catch (e) {
    if (globalActive(run)) {
      run.loading = false;
      $('globalStatus').textContent = e.message || '暂时无法搜索';
    }
  }
}
function prepareGlobalSearchView(q, reveal) {
  if (reveal && $('homeView').hidden) view('home', { loadHomeBrowse: false });
  $('globalClear').hidden = false;
  $('homeBrowse').hidden = true;
  $('globalSearchResults').hidden = false;
  $('globalResultTitle').textContent = '搜索结果 · ' + q;
  $('globalRows').replaceChildren();
  $('globalMore').hidden = true;
  $('globalStatus').textContent = '正在准备搜索…';
  refreshWorkFavorites().catch(() => {});
}
$('globalSearchForm').onsubmit = (e) => {
  e.preventDefault();
  startGlobalSearch($('globalQuery').value);
};
$('globalSearchScope')?.addEventListener('change', () => {
  const query = $('globalQuery').value.trim();
  if (globalSearchRun && query) startGlobalSearch(query);
});
$('globalClear').onclick = clearGlobalSearch;
$('globalQuery').addEventListener('search', () => {
  if (!$('globalQuery').value) clearGlobalSearch();
});
$('globalMore').onclick = () => globalSearchRun && loadGlobalRound(globalSearchRun);
if ('IntersectionObserver' in window) {
  const observer = new IntersectionObserver(
    (entries) => {
      const run = globalSearchRun;
      if (
        entries.some((e) => e.isIntersecting) &&
        run &&
        run.scope !== 'all' &&
        !run.loading &&
        run.next.length &&
        !$('homeView').hidden
      )
        loadGlobalRound(run);
    },
    { rootMargin: '100px 0px' },
  );
  observer.observe($('globalEnd'));
}

function dongApi(work) {
  return work.source === 'dm5' ? '/api/dm5' : '/api/dong';
}
function dongOriginal(work) {
  return work.source === 'dm5'
    ? 'https://www.dm5.cn/manhua-' + work.id + '/'
    : 'https://www.dongman.la/manhua/detail/' + work.id + '/';
}
function previewDong(x, cid = null, known = null) {
  return loadPreview(
    x.title,
    async () => {
      const work = known || (await api(dongApi(x) + '/work/' + x.id));
      const c = (cid && work.chapters.find((c) => String(c.id) === String(cid))) || work.chapters[0];
      if (!c) throw Error('暂无公开章节');
      const d = await api(dongApi(work) + '/chapter/' + work.id + '/' + c.id);
      return {
        title: work.title + ' · ' + c.title,
        pages: d.pages,
        dongPreview: true,
        chapterId: c.id,
        dongManga: work,
      };
    },
    () => previewDong(x, cid, known),
  );
}
let dongGeneration = 0;
async function openDong(x) {
  const gen = ++dongGeneration;
  $('dongTitle').textContent = x.title;
  $('dongSource').href = dongOriginal(x);
  $('dongSource').textContent = srcLabel(x.source);
  $('dongList').replaceChildren(el('p', 'muted', '正在加载章节…'));
  if (!$('dongChapters').open) $('dongChapters').showModal();
  try {
    const w = await api(dongApi(x) + '/work/' + x.id);
    if (gen !== dongGeneration) return;
    $('dongTitle').textContent = w.title;
    const list = $('dongList');
    list.replaceChildren();
    for (const c of w.chapters) {
      const row = el('div', 'md-row'),
        actions = el('div', 'md-actions');
      const p = el('button', '', '阅读');
      p.onclick = () => {
        $('dongChapters').close();
        previewDong(w, c.id, w);
      };
      const d = el('button', 'quiet', '下载');
      d.onclick = () => saveDong(w, c.id);
      actions.append(d, p);
      row.append(el('div', '', c.title), actions);
      list.append(row);
    }
    if (!w.chapters.length) list.append(el('p', 'muted', '暂无公开章节'));
  } catch (e) {
    if (gen === dongGeneration) $('dongList').replaceChildren(el('p', 'muted', e.message));
  }
}
$('dongClose').onclick = () => $('dongChapters').close();
$('dongChapters').onclose = () => {
  dongGeneration++;
};
async function saveDong(work, cid) {
  try {
    const d = await api(dongApi(work) + '/import/' + work.id + '/' + cid, { method: 'POST' });
    notice('已开始下载本章');
    watch(d.id);
  } catch (e) {
    notice(e.message);
  }
}

// readerCloseCleanup: cancel leftover image downloads when reader closes
function abortReaderImages() {
  const rp = $('readerPages');
  if (!rp) return;
  rp.querySelectorAll('img').forEach((im) => {
    try {
      im.removeAttribute('src');
    } catch {}
  });
  rp.replaceChildren();
}
$('reader')?.addEventListener('close', abortReaderImages);
