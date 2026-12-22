from chapter_sort import sort_chapters

"""DM5 Japanese catalogue and publicly served chapter images."""
import re
from functools import lru_cache
from time import time
from urllib.parse import urlsplit
import requests
from bs4 import BeautifulSoup

BASE = 'https://www.dm5.cn'
SLUG = re.compile(r'[a-z0-9][a-z0-9-]{0,179}')
CHAPTER = re.compile(r'/m([0-9]{1,12})/')
COVER = re.compile(r'mhfm[0-9]+[a-z]*\.cdndm5\.com')
IMAGE = re.compile(r'manhua[0-9][a-z0-9-]{0,48}\.cdndm5\.com')


def ident(value):
    if not SLUG.fullmatch(value):
        raise ValueError('DM5 作品 ID 无效')
    return value


def cid(value):
    if not re.fullmatch(r'[0-9]{1,12}', value):
        raise ValueError('DM5 章节 ID 无效')
    return value


def fetch(url, params=None, referer=BASE + '/'):
    try:
        response = requests.get(
            url, params=params, headers={'Referer': referer}, timeout=(6, 15), allow_redirects=False
        )
    except requests.RequestException as error:
        raise ValueError('DM5 连接失败') from error
    if response.status_code != 200:
        raise ValueError('DM5 返回 HTTP ' + str(response.status_code))
    return response


def parse(path, params=None):
    return BeautifulSoup(fetch(BASE + path, params).text, 'html.parser')


def cover_path(url):
    parts = urlsplit(url)
    if parts.scheme != 'https' or not COVER.fullmatch(parts.netloc):
        return ''
    if not re.fullmatch(r'/[0-9]+/[0-9]+/[a-zA-Z0-9_-]+\.(?:jpg|jpeg|png|webp)', parts.path):
        return ''
    return '/api/dm5/cover/' + parts.netloc + parts.path


def cards(page):
    items = {}
    for card in page.select('.mh-item'):
        link = card.select_one('.title a[href]')
        if not link:
            continue
        match = re.fullmatch(r'/manhua-(' + SLUG.pattern + r')/', link['href'])
        if not match or match[1] in items:
            continue
        poster = card.select_one('.mh-cover')
        url = re.search(r'url\((https://[^)]+)\)', poster.get('style', '')) if poster else None
        items[match[1]] = {
            'id': match[1],
            'source': 'dm5',
            'title': link.get_text(' ', strip=True),
            'thumb': cover_path(url[1]) if url else '',
        }
    return list(items.values())


def home():
    return cards(parse('/manhua-jp/'))


def search(query, page):
    document = parse('/search', {'title': query[:120], 'language': 1, 'page': page})
    more = any(a.get_text(strip=True) == str(page + 1) for a in document.select('.page-pagination a'))
    return cards(document), more


@lru_cache(maxsize=128)
def _detail(slug, bucket):
    document = parse('/manhua-' + slug + '/')
    info = document.select_one('.banner_detail_form')
    title = info.select_one('.info .title') if info else None
    if not title:
        raise ValueError('DM5 作品详情不可用')
    poster = info.select_one('.cover img')
    chapters = {}
    for link in document.select('#chapterlistload a[href]'):
        match = CHAPTER.fullmatch(link['href'])
        if not match:
            continue
        chapters[match[1]] = {'id': match[1], 'title': link.get_text(' ', strip=True)}
    return {
        'id': slug,
        'source': 'dm5',
        'title': next(iter(title.stripped_strings), slug),
        'author': '、'.join(a.get_text(' ', strip=True) for a in info.select('.subtitle a')),
        'tags': [a.get_text(' ', strip=True) for a in info.select('.tip a')],
        'thumb': cover_path(poster.get('src', '')) if poster else '',
        'chapters': sort_chapters(list(chapters.values())),
    }


def detail(slug):
    return _detail(ident(slug), int(time() // 300))


@lru_cache(maxsize=64)
def _chapter(slug, chapter_id, bucket):
    if not any(c['id'] == chapter_id for c in detail(slug)['chapters']):
        raise ValueError('章节不属于该作品')
    response = fetch(BASE + '/m' + chapter_id + '/')
    page = BeautifulSoup(response.text, 'html.parser')
    if page.select_one('.warning-bar') or re.search(
        r'(?:isVip|DM5_ISNEED)\s*=\s*["\']True', response.text, re.I
    ):
        raise ValueError('DM5 未公开提供本章')
    urls = []
    for img in page.select('#barChapter img.load-src[data-src]'):
        url = img['data-src']
        parts = urlsplit(url)
        if (
            parts.scheme != 'https'
            or not IMAGE.fullmatch(parts.netloc)
            or not re.fullmatch(
                rf'/[0-9]+/[0-9]+/{chapter_id}/[0-9_]+\.(?:jpg|jpeg|png|webp)', parts.path, re.I
            )
        ):
            raise ValueError('DM5 图片地址不可用')
        urls.append(url)
    count = re.search(r'DM5_IMAGE_COUNT\s*=\s*(\d+)', response.text)
    if not count or not 0 < len(urls) <= 600 or len(urls) != int(count[1]):
        raise ValueError('DM5 未公开提供本章完整图片')
    return tuple(urls)


def chapter(slug, chapter_id):
    return _chapter(ident(slug), cid(chapter_id), int(time() // 120))


def image(url, referer=BASE + '/'):
    response = fetch(url, referer=referer)
    mime = response.headers.get('Content-Type', '').split(';')[0]
    if mime not in ('image/jpeg', 'image/png', 'image/webp') or len(response.content) > 40 * 1024 * 1024:
        raise ValueError('DM5 图片不可用')
    return response.content, mime
