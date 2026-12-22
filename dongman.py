from chapter_sort import sort_chapters

"""Dongman public catalogue and reader adapter."""
import re
import threading
import time
from functools import lru_cache
from urllib.parse import urlparse, quote
import requests
from bs4 import BeautifulSoup

BASE = 'https://www.dongman.la'
_guard = threading.Lock()
_last = 0


def ident(s):
    if not re.fullmatch(r'[0-9]{1,12}', str(s)):
        raise ValueError('动漫啦 ID 无效')
    return str(s)


def media_path(url, kind):
    u = urlparse(url or '')
    if (
        u.scheme != 'https'
        or u.hostname != 'img.dongman.la'
        or u.username
        or u.password
        or u.port not in (None, 443)
    ):
        return ''
    pattern = (
        r'/uploads/manhua/(?:cover|[0-9]{4}/[0-9]{2}/[0-9]{2})/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)'
        if kind == 'cover'
        else r'/(?:r|g)/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)'
    )
    return u.path if re.fullmatch(pattern, u.path, re.I) else ''


def fetch(url, params=None):
    global _last
    with _guard:
        delay = max(0, _last + 0.35 - time.monotonic())
        if delay:
            time.sleep(delay)
        _last = time.monotonic()
    try:
        r = requests.get(
            url,
            params=params,
            headers={'User-Agent': 'Rman/1.0 (+https://comics.ragole.live)'},
            timeout=(8, 25),
            allow_redirects=False,
        )
        if r.status_code != 200:
            raise ValueError('动漫啦返回 HTTP ' + str(r.status_code))
        return r
    except requests.RequestException as e:
        raise ValueError('动漫啦网络请求失败') from e


def soup(url, params=None):
    return BeautifulSoup(fetch(url, params).text, 'html.parser')


def cards(s):
    items = []
    seen = set()
    for a in s.select('a.comic-card[href], li a[href^="/manhua/detail/"]'):
        m = re.fullmatch(r'/manhua/detail/([0-9]+)/', a.get('href', ''))
        if not m or m[1] in seen:
            continue
        id = ident(m[1])
        seen.add(id)
        img = a.find('img')
        box = a.find_parent('li')
        title = a.get('title', '') or a.get_text(' ', strip=True)
        if box:
            h = box.select_one('h2 a')
            if h:
                title = h.get_text(' ', strip=True)
        if not img and box:
            img = box.find('img')
        path = media_path(img.get('src', '') if img else '', 'cover')
        author = ''
        if box:
            text = box.get_text(' ', strip=True)
            am = re.search(r'作者：\s*(.*?)(?:\s+最新：|$)', text)
            if am:
                author = am[1]
        items.append(
            {
                'id': id,
                'source': 'dongman',
                'title': title,
                'author': author,
                'thumb': '/api/dong/cover' + path if path else '',
            }
        )
    return items


def search(q, page=1):
    if not q or len(q) > 120:
        raise ValueError('搜索词无效')
    s = soup(BASE + '/manhua/so/' + quote(q, safe='') + '/', {'page': page} if page > 1 else None)
    if not s.title or '搜索' not in s.title.get_text():
        raise ValueError('搜索页面不可用')
    items = cards(s)
    more = any(
        re.search(r'(?:[?&]page=|/page/)' + str(page + 1) + r'(?:&|/|$)', a.get('href', ''))
        for a in s.select('a[href]')
    )
    return items, more


def home():
    return cards(soup(BASE + '/'))


@lru_cache(maxsize=128)
def _detail(id, bucket):
    s = soup(BASE + '/manhua/detail/' + id + '/')
    title = s.select_one('h1[itemprop=name]')
    if not title:
        raise ValueError('动漫啦作品详情不可用')
    img = s.select_one('.detail-cover img')
    path = media_path(img.get('src', '') if img else '', 'cover')
    meta = s.select_one('.detail-summary .detail-meta')
    author = meta.get_text(' ', strip=True).removeprefix('作者：') if meta else ''
    chapters = []
    seen = set()
    for a in s.select('a[href^="/manhua/chapter/"]'):
        if 'primary-link' in (a.get('class') or []):
            continue
        m = re.fullmatch(r'/manhua/chapter/([0-9]+)/([0-9]+)/', a.get('href', ''))
        if not m or m[1] != id or m[2] in seen or not a.get_text(strip=True):
            continue
        seen.add(m[2])
        chapters.append({'id': m[2], 'title': a.get_text(' ', strip=True)})
    # Chapter grid is usually newest first. Start with the oldest chapter.
    chapters = sort_chapters(chapters)
    return {
        'id': id,
        'source': 'dongman',
        'title': title.get_text(' ', strip=True),
        'author': author,
        'thumb': '/api/dong/cover' + path if path else '',
        'tags': [a.get_text(' ', strip=True) for a in s.select('.detail-facts a')],
        'chapters': chapters,
    }


def detail(id):
    return _detail(ident(id), int(time.time() // 300))


@lru_cache(maxsize=64)
def _chapter(mid, cid, bucket):
    if not any(c['id'] == cid for c in detail(mid)['chapters']):
        raise ValueError('章节不属于该作品')
    s = soup(BASE + '/manhua/chapter/' + mid + '/' + cid + '/all.html')
    urls = [media_path(x.get('data-src') or x.get('src', ''), 'page') for x in s.select('img.reader-img')]
    if not urls or not all(urls) or len(urls) > 600:
        raise ValueError('章节图片不可用')
    return tuple(urls)


def chapter(mid, cid):
    return _chapter(ident(mid), ident(cid), int(time.time() // 300))


def image(path, kind):
    if not media_path('https://img.dongman.la' + path, kind):
        raise ValueError('图片地址无效')
    r = fetch('https://img.dongman.la' + path)
    mime = r.headers.get('Content-Type', '').split(';')[0]
    if mime not in ('image/jpeg', 'image/png', 'image/webp') or len(r.content) > 40 * 1024 * 1024:
        raise ValueError('图片不可用')
    return r.content, mime
