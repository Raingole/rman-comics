from chapter_sort import sort_chapters

"""Public YYManhua catalogue and reader adapter."""
import ast
import json
import re
import threading
import time
from functools import lru_cache
from urllib.parse import urlparse
import requests
from bs4 import BeautifulSoup
from flask import jsonify, request, Response

BASE = 'https://www.yymanhua.com'
HEADERS = {'User-Agent': 'Rman/1.0 (+https://comics.ragole.live)'}
_guard = threading.Lock()
_next = 0.0
_cache = {}
_cache_lock = threading.Lock()


def register(app):
    @app.get('/api/yy/search')
    def yy_search():
        q = request.args.get('q', '').strip()[:120]
        mode = request.args.get('mode', 'title')
        try:
            page = max(1, min(100, int(request.args.get('page', 1))))
        except ValueError:
            raise ValueError('页码无效')
        if not q:
            return jsonify(items=[], more=False)
        if mode == 'id':
            return jsonify(items=[detail(ident(q))], more=False)
        if mode not in ('title', 'author'):
            raise ValueError('搜索类型无效')
        params = {'title': q, 'page': page}
        if mode == 'author':
            params['f'] = 2
        s = soup(get(BASE + '/search', params).text)
        items = []
        for box in s.select('.mh-item'):
            a = box.select_one('h2.title a')
            if a:
                x = card(a, box.select_one('img.mh-cover'))
                if x:
                    items.append(x)
        more = any(a.get_text(strip=True) == str(page + 1) for a in s.select('.page-pagination a'))
        return jsonify(items=items, more=more)

    @app.get('/api/yy/work/<id>')
    def yy_work(id):
        return jsonify(detail(id))

    @app.get('/api/yy/chapter/<id>')
    def yy_chapter(id):
        e = chapter(id)
        return jsonify(
            id=e['id'], mid=e['mid'], title=e['title'], workTitle=e['workTitle'], pages=e['pages']
        )

    @app.get('/api/yy/chapter/<id>/page/<int:page>')
    def yy_page(id, page):
        data, mime = image(id, page)
        r = Response(data, mimetype=mime)
        r.headers['Cache-Control'] = 'private, no-store'
        return r

    @app.get('/api/yy/cover/<path:path>')
    def yy_cover(path):
        path = '/' + path
        if not cover_path('https://cover.yymanhua.com' + path):
            raise ValueError('封面地址无效')
        r = get('https://cover.yymanhua.com' + path, referer=BASE + '/')
        mime = r.headers.get('Content-Type', '').split(';')[0]
        if not mime.startswith('image/') or len(r.content) > 10 * 1024 * 1024:
            raise ValueError('封面不可用')
        return Response(r.content, mimetype=mime)

    @app.get('/api/yy/rank')
    def yy_rank():
        order = request.args.get('order', 'popular')
        selectors = {
            'popular': '.rank-list .list',
            'recommended': '.index-list-con .m-con',
            'rising': '.list-con-2',
            'updated': '.list-con-2',
        }
        if order not in selectors:
            raise ValueError('排行类型无效')
        s = soup(get(BASE + '/').text)
        if order in ('rising', 'updated'):
            needle = '上升最快' if order == 'rising' else '今日更新'
            title = next(
                (p for p in s.select('.list-con-title') if needle in p.get_text(' ', strip=True)), None
            )
            boxes = title.parent.select('a[href]') if title else []
            items = []
            seen = set()
            for a in boxes:
                x = card(a, a.find('img'))
                if x and x['id'] not in seen:
                    items.append(x)
                    seen.add(x['id'])
            return jsonify(items=items, more=False)
        items = []
        seen = set()
        for box in s.select(selectors[order]):
            a = next(
                (a for a in box.select('a[href]') if re.fullmatch(r'/\d+yy/', a.get('href', ''))), None
            )
            x = card(a, box.find('img')) if a else None
            if x and x['id'] not in seen:
                items.append(x)
                seen.add(x['id'])
        return jsonify(items=items, more=False)


def ident(s):
    if not re.fullmatch(r'[0-9]{1,12}', str(s)):
        raise ValueError('作品 ID 无效')
    return str(s)


def get(url, params=None, session=None, referer=None):
    global _next
    with _guard:
        now = time.monotonic()
        wait = max(0, _next - now)
        if wait > 15:
            raise ValueError('源站请求繁忙，请稍后重试')
        if wait:
            time.sleep(wait)
        _next = time.monotonic() + 0.35
    headers = dict(HEADERS)
    if referer:
        headers['Referer'] = referer
    try:
        r = (session or requests).get(
            url, params=params, headers=headers, timeout=(8, 25), allow_redirects=False
        )
        if r.status_code != 200:
            raise ValueError('源站返回 HTTP ' + str(r.status_code))
        return r
    except requests.RequestException as e:
        raise ValueError('源站网络请求失败') from e


def soup(text):
    return BeautifulSoup(text, 'html.parser')


def cover_path(url):
    u = urlparse(url or '')
    if (
        u.scheme != 'https'
        or u.hostname != 'cover.yymanhua.com'
        or u.username
        or u.password
        or u.port not in (None, 443)
    ):
        return ''
    return u.path if re.fullmatch(r'/[0-9]+/[0-9]+/[A-Za-z0-9_.-]+', u.path) else ''


def card(a, img=None):
    m = re.fullmatch(r'/(\d{1,12})yy/', a.get('href', ''))
    if not m:
        return None
    path = cover_path(img.get('src', '')) if img else ''
    return {
        'id': m[1],
        'title': a.get('title') or a.get_text(' ', strip=True),
        'source': 'yymanhua',
        'thumb': '/api/yy/cover' + path if path else '',
        'url': BASE + a['href'],
        'tags': [],
    }


@lru_cache(maxsize=128)
def detail_cached(id, bucket):
    id = ident(id)
    s = soup(get(BASE + '/' + id + 'yy/').text)
    title = s.select_one('.detail-info-title')
    if not title:
        raise ValueError('作品不存在或页面结构已变化')
    authors = [a.get_text(' ', strip=True) for a in s.select('.detail-info-tip a[href*="f=2"]')]
    chapters = []
    for a in s.select('a.detail-list-form-item[href]'):
        m = re.fullmatch(r'/m(\d{1,12})/', a.get('href', ''))
        if not m:
            continue
        span = a.select_one('span')
        pages = re.search(r'(\d+)\s*P', span.get_text() if span else '', re.I)
        if span:
            span.extract()
        chapters.append(
            {'id': m[1], 'title': a.get_text(' ', strip=True), 'pages': int(pages[1]) if pages else 0}
        )
    img = s.select_one('.detail-info-cover')
    return {
        'id': id,
        'title': title.get_text(' ', strip=True),
        'author': ', '.join(authors),
        'tags': [x.get_text(' ', strip=True) for x in s.select('.detail-info-tip .item')],
        'thumb': '/api/yy/cover' + cover_path(img.get('src')) if img and cover_path(img.get('src')) else '',
        'chapters': sort_chapters(chapters),
        'source': 'yymanhua',
        'url': BASE + '/' + id + 'yy/',
    }


def detail(id):
    return detail_cached(ident(id), int(time.time() // 300))


def unpack(text):
    if len(text) > 65536:
        raise ValueError('图片响应过大')
    m = re.search(r"}\('((?:\\.|[^'])*)',(\d+),(\d+),'((?:\\.|[^'])*)'\.split", text)
    if not m:
        raise ValueError('源站图片格式已变化')
    try:
        payload = ast.literal_eval("'" + m[1] + "'")
    except (ValueError, SyntaxError):
        raise ValueError('源站图片格式无效')
    base = int(m[2])
    count = int(m[3])
    keys = m[4].split('|')
    if not 2 <= base <= 62 or count > 4096 or len(keys) > 4096:
        raise ValueError('源站图片格式无效')
    chars = '0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ'

    def enc(n):
        return (enc(n // base) if n >= base else '') + chars[n % base]

    mapping = {enc(i): v for i, v in enumerate(keys) if v}
    return re.sub(r'\b\w+\b', lambda m: mapping.get(m[0], m[0]), payload)


def chapter(id):
    id = ident(id)
    with _cache_lock:
        entry = _cache.get(id)
        if entry and time.monotonic() - entry['time'] < 180:
            return entry
    sess = requests.Session()
    r = get(BASE + '/m' + id + '/', session=sess)
    t = r.text

    def var(name):
        m = re.search(r'\b' + name + r'\s*=\s*["\']?([^;"\']+)', t)
        if not m:
            raise ValueError('章节信息缺失')
        return m[1].strip()

    if var('YYMANHUA_CID') != id or re.search(r'\bisVip\s*=\s*["\']True', t, re.I):
        raise ValueError('章节不可公开读取')
    mid = ident(var('YYMANHUA_MID'))
    pages = int(var('YYMANHUA_IMAGE_COUNT'))
    if not 0 < pages <= 600:
        raise ValueError('章节页数无效')
    s = soup(t)
    crumb = s.select_one('.reader-title')
    links = crumb.select('a') if crumb else []
    title = links[-1].get_text(' ', strip=True) if links else '章节'
    work_title = links[-2].get_text(' ', strip=True) if len(links) >= 2 else ''
    entry = {
        'time': time.monotonic(),
        'session': sess,
        'lock': threading.Lock(),
        'id': id,
        'mid': mid,
        'pages': pages,
        'title': title,
        'workTitle': work_title,
        'dt': var('YYMANHUA_VIEWSIGN_DT'),
        'sign': var('YYMANHUA_VIEWSIGN'),
    }
    with _cache_lock:
        if len(_cache) >= 32:
            _cache.clear()
        _cache[id] = entry
    return entry


def image(id, page):
    e = chapter(id)
    if not 0 <= page < e['pages']:
        raise ValueError('页码无效')
    with e['lock']:
        params = {
            'cid': e['id'],
            'page': page + 1,
            'key': '',
            '_cid': e['id'],
            '_mid': e['mid'],
            '_dt': e['dt'],
            '_sign': e['sign'],
        }
        script = get(
            BASE + '/m' + e['id'] + '/chapterimage.ashx', params, e['session'], BASE + '/m' + e['id'] + '/'
        ).text
        decoded = unpack(script)
        pix = re.search(r'var pix="(https://image\.yymanhua\.com/[0-9]+/[0-9]+/[0-9]+)"', decoded)
        files = re.search(r'var pvalue=(\[[^\]]+\])', decoded)
        key = re.search(r"var key='([a-fA-F0-9]+)'", decoded)
        cid = re.search(r'var cid=(\d+)', decoded)
        suffix = re.search(r"\?cid=(\d+)&key=([a-fA-F0-9]+)&(uk|m)=", decoded)
        if (
            not all((pix, files, key, cid, suffix))
            or cid[1] != e['id']
            or suffix[1] != e['id']
            or suffix[2] != key[1]
        ):
            raise ValueError('源站图片格式已变化')
        paths = json.loads(files[1])
        if not paths or not re.fullmatch(r'/[A-Za-z0-9_]+\.(?:jpg|jpeg|png|webp)', paths[0], re.I):
            raise ValueError('图片地址无效')
        url = pix[1] + paths[0] + '?cid=' + cid[1] + '&key=' + key[1] + '&' + suffix[3] + '='
    r = get(url, referer=BASE + '/m' + e['id'] + '/')
    mime = r.headers.get('Content-Type', '').split(';')[0]
    if (
        mime not in ('image/jpeg', 'image/png', 'image/webp', 'image/gif')
        or len(r.content) > 50 * 1024 * 1024
    ):
        raise ValueError('源站图片不可用')
    return r.content, mime
