import re
import os
import time
import threading
import queue
from collections import deque
from urllib.parse import quote, urlparse
from functools import lru_cache
import requests
from flask import jsonify, request, Response

API = 'https://api.mangadex.org'
HEADERS = {'User-Agent': 'Rman/1.0 (+https://comics.ragole.live)'}
UUID = r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}'
_guard = threading.Lock()
_next = 0.0
_cooldown = 0.0
_home = {}
_home_lock = threading.Lock()
_home_requests = deque()
_reports = queue.Queue(maxsize=256)
_report_lock = threading.Lock()
_report_started = False


def register(app):
    @app.get('/api/mangadex/rank')
    def md_rank():
        order = request.args.get('order', 'popular')
        field = {'popular': 'followedCount', 'rating': 'rating', 'updated': 'latestUploadedChapter'}.get(
            order
        )
        if not field:
            raise ValueError('排行类型无效')
        try:
            page = max(1, min(100, int(request.args.get('page', 1))))
        except ValueError:
            raise ValueError('页码无效')
        params = [
            ('limit', 20),
            ('offset', (page - 1) * 20),
            ('hasAvailableChapters', 'true'),
            ('order[' + field + ']', 'desc'),
        ]
        params.extend(('includes[]', v) for v in ('cover_art', 'author', 'artist'))
        d = call('/manga', params)
        return jsonify(
            items=[manga_summary(x) for x in d.get('data', [])], more=page * 20 < d.get('total', 0)
        )

    @app.get('/api/mangadex/search')
    def md_search():
        q = request.args.get('q', '').strip()[:120]
        mode = request.args.get('mode', 'title')
        try:
            page = max(1, min(100, int(request.args.get('page', 1))))
        except ValueError:
            raise ValueError('页码无效')
        if not q:
            return jsonify(items=[], more=False)
        params = [('limit', 20), ('offset', (page - 1) * 20), ('order[relevance]', 'desc')]
        params += [('includes[]', v) for v in ('cover_art', 'author', 'artist')]
        if mode == 'title':
            params.append(('title', q))
        elif mode == 'author':
            authors = call('/author', {'name': q, 'limit': 100}).get('data', [])
            if not authors:
                return jsonify(items=[], more=False)
            # Search authors individually because authorOrArtist accepts one UUID.
            ids = [a['id'] for a in authors]
            params.append(('authors[]', ids[0]))
            if len(ids) > 1:
                params = [p for p in params if p[0] != 'authors[]']
                params.extend(('authors[]', v) for v in ids)
        elif mode == 'tag':
            matches = [
                t['id']
                for t in tags()
                if q.casefold() in localized((t.get('attributes') or {}).get('name')).casefold()
            ]
            if not matches:
                return jsonify(items=[], more=False)
            params.extend(('includedTags[]', v) for v in matches)
            params.append(('includedTagsMode', 'OR'))
        elif mode == 'id':
            return jsonify(items=[manga_summary(manga(valid_id(q)))], more=False)
        else:
            raise ValueError('搜索类型无效')
        result = call('/manga', params)
        return jsonify(
            items=[manga_summary(x) for x in result.get('data', [])],
            more=page * 20 < result.get('total', 0),
        )

    @app.get('/api/mangadex/cover/<id>/<name>')
    def md_cover(id, name):
        valid_id(id)
        if not re.fullmatch(r'[A-Za-z0-9_.-]+', name) or name.startswith('.'):
            raise ValueError('封面地址无效')
        return image_response(
            'https://uploads.mangadex.org/covers/' + id + '/' + name + '.256.jpg',
            lambda h: h == 'uploads.mangadex.org',
        )

    @app.get('/api/mangadex/manga/<id>/chapters')
    def md_chapters(id):
        valid_id(id)
        lang = request.args.get('lang', 'zh')
        if lang == 'zh-hans':
            lang = 'zh'
        if lang not in ('zh', 'zh-hk', 'en', 'ja', 'ko', 'all'):
            raise ValueError('语言无效')
        params = [
            ('limit', 100),
            ('order[chapter]', 'asc'),
            ('order[volume]', 'asc'),
            ('includes[]', 'scanlation_group'),
        ]
        if lang != 'all':
            params.append(('translatedLanguage[]', lang))
        try:
            page = max(0, min(99, int(request.args.get('page', 0))))
        except ValueError:
            raise ValueError('页码无效')
        params.append(('offset', page * 100))
        d = call('/manga/' + id + '/feed', params)
        items = []
        for c in d.get('data', []):
            a = c.get('attributes') or {}
            if not a.get('pages') or a.get('externalUrl') or not allowed_chapter(c):
                continue
            groups = [
                (r.get('attributes') or {}).get('name') or r.get('id')
                for r in c.get('relationships', [])
                if r.get('type') == 'scanlation_group'
            ]
            items.append(
                {
                    'id': c['id'],
                    'title': a.get('title') or '',
                    'number': a.get('chapter') or '',
                    'lang': a.get('translatedLanguage'),
                    'groups': groups,
                    'pages': a.get('pages'),
                }
            )
        total = d.get('total', 0)
        sample = len(d.get('data', []))
        estimated = sum(int(c.get('pages') or 0) for c in items)
        if sample and total > sample and page == 0:
            estimated = round(estimated * total / sample)
        observer = app.extensions.get('rman_notifications')
        if observer and lang != 'all':
            observer.observe_mangadex_page(id, lang, page, d, items)
        return jsonify(
            items=items, more=(page + 1) * 100 < total, estimatedPages=estimated if page == 0 else None
        )

    @app.get('/api/mangadex/chapter/<id>')
    def md_chapter(id):
        c = home(id).get('chapter') or {}
        return jsonify(pages=len(c.get('dataSaver') or c.get('data') or []))

    @app.get('/api/mangadex/chapter/<id>/page/<int:page>')
    def md_page(id, page):
        return page_image(id, page)


def report_worker():
    while True:
        item = _reports.get()
        try:
            requests.post(
                'https://api.mangadex.network/report',
                json=item,
                headers=HEADERS,
                timeout=(4, 8),
                allow_redirects=False,
            )
        except requests.RequestException:
            pass
        finally:
            _reports.task_done()
            time.sleep(3.5)


def report(url, success, size, duration):
    global _report_started
    with _report_lock:
        if not _report_started:
            threading.Thread(target=report_worker, daemon=True).start()
            _report_started = True
    try:
        _reports.put_nowait(
            {'url': url, 'success': success, 'bytes': size, 'duration': duration, 'cached': False}
        )
    except queue.Full:
        pass


def valid_id(value):
    if not re.fullmatch(UUID, value or ''):
        raise ValueError('MangaDex ID 无效')
    return value


def call(path, params=None):
    global _next, _cooldown
    with _guard:
        now = time.monotonic()
        if now < _cooldown:
            raise ValueError('MangaDex 请求过于频繁，请稍后重试')
        wait = max(0, _next - now)
        if wait > 8:
            raise ValueError('MangaDex 请求队列繁忙，请稍后重试')
        if wait:
            time.sleep(wait)
        _next = time.monotonic() + 0.27
    try:
        r = requests.get(API + path, params=params, headers=HEADERS, timeout=(8, 20), allow_redirects=False)
        if r.status_code == 429:
            try:
                delay = min(300, max(5, int(r.headers.get('Retry-After', '30'))))
            except ValueError:
                delay = 30
            with _guard:
                _cooldown = time.monotonic() + delay
            raise ValueError('MangaDex 已限流，请稍后重试')
        if r.status_code == 404:
            raise ValueError('MangaDex 内容不存在或已下架')
        if r.status_code != 200:
            raise ValueError('MangaDex 暂时无法访问')
        return r.json()
    except (requests.RequestException, ValueError) as e:
        if isinstance(e, ValueError) and not isinstance(e, requests.exceptions.JSONDecodeError):
            raise
        raise ValueError('MangaDex 网络请求失败') from e


def localized(values):
    if not isinstance(values, dict):
        return ''
    return next(
        (values[k] for k in ('zh-hans', 'zh', 'zh-hk', 'en', 'ja-ro', 'ja') if values.get(k)),
        next(iter(values.values()), ''),
    )


def manga_summary(x):
    a = x.get('attributes') or {}
    rel = x.get('relationships') or []
    authors = [
        (r.get('attributes') or {}).get('name') for r in rel if r.get('type') in ('author', 'artist')
    ]
    cover = next(
        ((r.get('attributes') or {}).get('fileName') for r in rel if r.get('type') == 'cover_art'), None
    )
    tags = [localized((t.get('attributes') or {}).get('name')) for t in a.get('tags', [])]
    return {
        'id': x['id'],
        'title': localized(a.get('title')),
        'author': ', '.join(dict.fromkeys(v for v in authors if v)) or '未知作者',
        'contentRating': a.get('contentRating', ''),
        'tags': [t for t in tags if t],
        'thumb': (
            '/api/mangadex/cover/' + x['id'] + '/' + quote(cover, safe='')
            if cover and re.fullmatch(r'[A-Za-z0-9_.-]+', cover)
            else ''
        ),
        'url': 'https://mangadex.org/title/' + x['id'],
        'source': 'mangadex',
    }


@lru_cache(maxsize=256)
def manga(id):
    return call('/manga/' + valid_id(id), [('includes[]', v) for v in ('cover_art', 'author', 'artist')])[
        'data'
    ]


@lru_cache(maxsize=1)
def tags():
    return call('/manga/tag').get('data', [])


def image_response(url, allowed, track=False):
    u = urlparse(url)
    if u.scheme != 'https' or not u.hostname or u.username or u.password or not allowed(u.hostname):
        raise ValueError('MangaDex 图片地址无效')
    started = time.monotonic()
    size = 0
    success = False
    try:
        with requests.get(url, headers=HEADERS, timeout=(8, 30), stream=True, allow_redirects=False) as r:
            mime = r.headers.get('Content-Type', '').split(';')[0].lower()
            if r.status_code != 200 or mime not in (
                'image/jpeg',
                'image/png',
                'image/webp',
                'image/avif',
                'image/gif',
            ):
                raise ValueError('MangaDex 图片暂时无法获取')
            data = bytearray()
            for chunk in r.iter_content(65536):
                data.extend(chunk)
                if len(data) > 50 * 1024 * 1024:
                    raise ValueError('图片超过大小限制')
        size = len(data)
        success = True
        out = Response(bytes(data), mimetype=mime)
        out.headers['Cache-Control'] = 'private, no-store'
        return out
    except requests.RequestException as e:
        raise ValueError('MangaDex 图片网络请求失败') from e
    finally:
        if track:
            report(url, success, size, round((time.monotonic() - started) * 1000))


def allowed_chapter(c):
    blocked = set(filter(None, os.environ.get('MANGADEX_BLOCKED_GROUPS', '').split(',')))
    blocked_chapters = set(filter(None, os.environ.get('MANGADEX_BLOCKED_CHAPTERS', '').split(',')))
    return c.get('id') not in blocked_chapters and not any(
        r.get('type') == 'scanlation_group' and r.get('id') in blocked for r in c.get('relationships', [])
    )


@lru_cache(maxsize=512)
def chapter_info_cached(id, bucket):
    c = call('/chapter/' + valid_id(id), [('includes[]', 'scanlation_group')])['data']
    if not allowed_chapter(c):
        raise ValueError('该章节已按下架请求屏蔽')
    return c


def home(id):
    valid_id(id)
    chapter_info_cached(id, int(time.time() // 300))
    with _home_lock:
        item = _home.get(id)
        if item and time.monotonic() - item[0] < 600:
            return item[1]
    with _home_lock:
        now = time.monotonic()
        while _home_requests and now - _home_requests[0] > 60:
            _home_requests.popleft()
        if len(_home_requests) >= 35:
            raise ValueError('MangaDex 章节请求过于频繁，请稍后重试')
        _home_requests.append(now)
    data = call('/at-home/server/' + id, {'forcePort443': 'true'})
    u = urlparse(data.get('baseUrl', ''))
    if (
        u.scheme != 'https'
        or not u.hostname
        or not u.hostname.endswith('.mangadex.network')
        or u.port not in (None, 443)
        or u.username
        or u.password
    ):
        raise ValueError('MangaDex 图片节点无效')
    with _home_lock:
        if len(_home) > 200:
            _home.clear()
        _home[id] = (time.monotonic(), data)
    return data


def page_url(id, page, original=False):
    d = home(id)
    c = d.get('chapter') or {}
    files = (c.get('data') if original else c.get('dataSaver')) or c.get('data') or []
    if page < 0 or page >= len(files):
        raise ValueError('页码无效')
    filename = files[page]
    h = c.get('hash', '')
    if not re.fullmatch(r'[a-fA-F0-9]+', h) or not re.fullmatch(r'[A-Za-z0-9_.-]+', filename):
        raise ValueError('图片信息无效')
    kind = 'data-saver' if not original and c.get('dataSaver') else 'data'
    return d['baseUrl'].rstrip('/') + '/' + kind + '/' + h + '/' + quote(filename, safe='')


def page_image(id, page, original=False):
    return image_response(
        page_url(id, page, original), lambda h: h.endswith('.mangadex.network'), track=True
    )
