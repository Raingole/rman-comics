from chapter_sort import sort_chapters

"""Baozi public web pages. Only fixed upstream hosts and validated paths are used."""
import re
import threading
import time
from functools import lru_cache
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup

BASE = 'https://appgb3.baozimh.com/baozimhapp'
SLUG = re.compile(r'[a-z0-9][a-z0-9-]{0,180}(?:_[a-z0-9]{1,16})?')
CDN = {'s1.baozicdn.com', 's2.baozicdn.com', 's.baozicdn.com', 's2.baozimh.com'}
_guard = threading.Lock()
_last = 0


def ident(s):
    if not isinstance(s, str) or not SLUG.fullmatch(s):
        raise ValueError('包子漫画作品 ID 无效')
    return s


def chapter_id(s):
    if not re.fullmatch(r'[0-9]{1,7}_[0-9]{1,9}', str(s)):
        raise ValueError('章节 ID 无效')
    return str(s)


def fetch(url, params=None):
    global _last
    if not any(d in url for d in ('baozicdn', 'bzcdn', '.jpg', '.jpeg', '.png', '.webp')):
        with _guard:
            delay = max(0, _last + 0.5 - time.monotonic())
            if delay:
                time.sleep(delay)
            _last = time.monotonic()
    try:
        return requests.get(
            url,
            params=params,
            headers={'User-Agent': 'Rman/1.0 (+https://comics.ragole.live)'},
            timeout=(8, 25),
            allow_redirects=False,
        )
    except requests.RequestException as e:
        raise ValueError('包子漫画网络请求失败') from e


def html(url, params=None):
    r = fetch(url, params)
    if r.status_code != 200:
        raise ValueError('包子漫画返回 HTTP ' + str(r.status_code))
    return BeautifulSoup(r.text, 'html.parser')


def cover_url(s):
    u = urlparse(s or '')
    if (
        u.scheme != 'https'
        or u.hostname != 's.baozicdn.com'
        or u.username
        or u.password
        or u.port not in (None, 443)
    ):
        return ''
    return u.path if re.fullmatch(r'/baozimhapp/cover/[a-z0-9_-]+\.(?:jpg|png|webp)', u.path, re.I) else ''


def image_url(s):
    u = urlparse(s or '')
    if (
        u.scheme != 'https'
        or u.hostname not in CDN
        or u.username
        or u.password
        or u.port not in (None, 443)
    ):
        return ''
    if not re.fullmatch(r'/scomic/[a-z0-9-]+/[0-9]+/[a-z0-9-]+/[0-9]+\.(jpg|jpeg|png|webp)', u.path, re.I):
        return ''
    return 'https://' + u.hostname + u.path


def get_image(url):
    r = fetch(url)
    mime = r.headers.get('Content-Type', '').split(';')[0]
    if (
        r.status_code != 200
        or mime not in ('image/jpeg', 'image/png', 'image/webp')
        or len(r.content) > 40 * 1024 * 1024
    ):
        raise ValueError('包子漫画图片不可用')
    return r.content, mime


def cards(s):
    result = []
    seen = set()
    for box in s.select('.comics-card'):
        poster = box.select_one('.comics-card__poster')
        if not poster:
            continue
        m = re.search(r"\['comic',\s*'([^']+)'\]", poster.get('onclick', ''))
        if not m or not SLUG.fullmatch(m[1]) or m[1] in seen:
            continue
        seen.add(m[1])
        img = poster.find('img')
        path = cover_url(img.get('data-src', '') if img else '')
        author = box.select_one('.comics-card__info small')
        result.append(
            {
                'id': m[1],
                'source': 'baozimh',
                'title': poster.get('title') or poster.get('aria-label') or m[1],
                'author': author.get_text(' ', strip=True) if author else '',
                'thumb': '/api/bao/cover' + path if path else '',
                'tags': [t.get_text(' ', strip=True) for t in box.select('.tab')],
            }
        )
    return result


def search(q):
    if not q or len(q) > 120:
        raise ValueError('搜索词无效')
    s = html(BASE + '/search', {'q': q})
    if not s.select_one('.classify-items'):
        raise ValueError('包子漫画搜索页面结构变化')
    return cards(s)


def home():
    return cards(html(BASE + '/homepage'))


def detail(id):
    id = ident(id)
    s = html(BASE + '/comic/' + id)
    title = s.select_one('h1.comics-detail__title')
    author = s.select_one('h2.comics-detail__author')
    if not title:
        raise ValueError('包子漫画详情不可用')
    img = s.select_one('meta[property="og:image"],meta[name="og:image"]')
    path = cover_url(img.get('content', '') if img else '')
    chapters = []
    seen = set()
    for item in s.select('.comics-chapters__item'):
        m = re.search(r"\['chapter',\s*'([a-z0-9_-]+)',\s*(\d+),\s*(\d+)\]", item.get('onclick', ''))
        if not m or not SLUG.fullmatch(m[1]):
            continue
        cid = m[2] + '_' + m[3]
        if cid in seen:
            continue
        seen.add(cid)
        chapters.append({'id': cid, 'slug': m[1], 'title': item.get_text(' ', strip=True)})
    return {
        'id': id,
        'source': 'baozimh',
        'title': title.get_text(' ', strip=True),
        'author': author.get_text(' ', strip=True) if author else '',
        'thumb': '/api/bao/cover' + path if path else '',
        'tags': [t.get_text(' ', strip=True) for t in s.select('.tag-list .tag')],
        'chapters': sort_chapters(chapters),
    }


@lru_cache(maxsize=32)
def _chapter(slug, cid, bucket):
    s = html(BASE + '/comic/chapter/' + slug + '/' + cid + '.html')
    urls = [image_url(x.get('data-src', '')) for x in s.select('img.comic-contain__item')]
    if not urls or not all(urls) or len(urls) > 600:
        raise ValueError('章节图片不可用')
    return tuple(urls)


def chapter(slug, cid):
    return _chapter(ident(slug), chapter_id(cid), int(time.time() // 300))


def check(id, title):
    """Return absent only with explicit detail 404/410 AND successful search without exact title.
    Any challenge, timeout, parser failure or ambiguous result is unknown.
    """
    id = ident(id)
    r = fetch(BASE + '/comic/' + id)
    if r.status_code == 200:
        s = BeautifulSoup(r.text, 'html.parser')
        return 'present' if s.select_one('h1.comics-detail__title') else 'unknown'
    if r.status_code == 200:
        return 'unknown'
    if r.status_code not in (404, 410) or not title:
        return 'unknown'
    results = search(title[:120])
    if any(x['id'].split('_')[0] == id.split('_')[0] or x['title'] == title for x in results):
        return 'unknown'
    return 'absent'
