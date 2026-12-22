"""Public Lezhin US catalogue. Reading links lead to the publisher's viewer."""

import re
import threading
import time
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from flask import jsonify, Response, request

API = 'https://api.lezhin.com'
SITE = 'https://www.lezhinus.com'
HEADERS = {
    'X-LZ-Locale': 'en-US',
    'X-LZ-Country': 'US',
    'X-LZ-Adult': '0',
    'X-LZ-AllowAdult': 'false',
    'User-Agent': 'Mozilla/5.0',
    'Referer': SITE + '/en',
}
_lock = threading.Lock()
_catalog = []
_updated = 0
_running = False
_error = False


def register(app):
    @app.get('/api/lezhin/home')
    def lezhin_home():
        return jsonify(items=[summary(x) for x in listing('rank')], more=False)

    @app.get('/api/lezhin/new')
    def lezhin_new():
        return jsonify(items=[summary(x) for x in listing('new')], more=False)

    @app.get('/api/lezhin/search')
    def lezhin_search():
        q = request.args.get('q', '').strip()[:120]
        if not q:
            return jsonify(items=[], more=False, pending=False)
        items, pending = search(q)
        return jsonify(items=items, more=False, pending=pending)

    @app.get('/api/lezhin/work/<id>')
    def lezhin_work(id):
        return jsonify(detail(id))

    @app.get('/api/lezhin/cover/<id>')
    def lezhin_cover(id):
        id = ident(id)
        r = requests.get(
            'https://ccdn.lezhin.com/v2/comics/' + id + '/images/square.jpg',
            headers=HEADERS,
            timeout=20,
            allow_redirects=False,
        )
        if r.status_code != 200 or not r.headers.get('Content-Type', '').startswith('image/'):
            r = requests.get(
                'https://ccdn.lezhin.com/v2/comics/' + id + '/images/square.jpg?updated=1',
                headers=HEADERS,
                timeout=20,
                allow_redirects=False,
            )
        if r.status_code != 200 or not r.headers.get('Content-Type', '').startswith('image/'):
            raise ValueError('Lezhin 封面不可用')
        return Response(
            r.content,
            mimetype=r.headers['Content-Type'].split(';')[0],
            headers={'Cache-Control': 'private, max-age=300'},
        )


def ident(value):
    if not re.fullmatch(r'[0-9]{10,18}', value):
        raise ValueError('作品 ID 无效')
    return value


def fetch(path, params=None):
    r = requests.get(API + path, params=params, headers=HEADERS, timeout=20)
    r.raise_for_status()
    data = r.json()
    if data.get('code') != 0:
        raise ValueError('Lezhin 查询失败')
    return data


def summary(x):
    id = str(x['id'])
    return {
        'id': id,
        'source': 'lezhin',
        'title': x.get('title') or '',
        'author': '、'.join(a.get('name', '') for a in x.get('artists') or [] if a.get('name')),
        'tags': x.get('genres') or [],
        'thumb': '/api/lezhin/cover/' + id,
    }


def listing(kind, offset=0, limit=30):
    if kind == 'new':
        return fetch('/v2/content-list/weekday', {'filter': 'original', 'limit': limit}).get('data') or []
    return (
        fetch(
            '/v2/content-list/ranking',
            {'rankType': 'realtime', 'filter': 'all', 'genres': '', 'limit': limit, 'offset': offset},
        ).get('data')
        or []
    )


def _refresh():
    global _catalog, _updated, _running, _error
    items = {}

    def load(genre):
        return (
            fetch(
                '/v2/content-list/ranking',
                {'rankType': 'realtime', 'filter': 'all', 'genres': genre, 'limit': 500},
            ).get('data')
            or []
        )

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            tasks = [
                pool.submit(load, g) for g in ('', 'romance', 'bl', 'gl', 'fantasy', 'action', 'drama')
            ]
            for task in as_completed(tasks):
                try:
                    for x in task.result():
                        items[str(x['id'])] = summary(x)
                except requests.RequestException:
                    continue
                with _lock:
                    _catalog = list(items.values())
        with _lock:
            _updated = time.time() if items else 0
            _error = not bool(items)
    except Exception:
        with _lock:
            _error = True
    finally:
        with _lock:
            _running = False


def search(q):
    global _running
    with _lock:
        if not _running and time.time() - _updated > 3600:
            _running = True
            threading.Thread(target=_refresh, daemon=True).start()
        items = [
            x
            for x in _catalog
            if any(q.casefold() in str(x.get(k, '')).casefold() for k in ('title', 'author', 'id'))
        ]
        if items:
            return items[:200], False
        if _running:
            return [], True
        if _error:
            raise ValueError('Lezhin 目录暂时不可用')
        return [], False


@lru_cache(maxsize=128)
def _detail(id, bucket):
    x = fetch('/v2/contents/' + id)['data']
    eps = fetch('/v2/contents/' + id + '/episodes')['data']
    alias = x.get('alias') or ''
    if not re.fullmatch(r'[A-Za-z0-9_-]+', alias):
        raise ValueError('作品链接无效')
    display = x.get('display') or {}
    return {
        'id': id,
        'source': 'lezhin',
        'title': display.get('title') or alias,
        'alias': alias,
        'author': '、'.join(a.get('name', '') for a in x.get('artists') or [] if a.get('name')),
        'chapters': [
            {
                'id': str(e.get('name') or ''),
                'title': (e.get('display') or {}).get('title') or str(e.get('name')),
                'free': bool(e.get('freedAt') and e['freedAt'] <= time.time() * 1000 or e.get('coin') == 0),
            }
            for e in eps
            if re.fullmatch(r'[A-Za-z0-9_.-]+', str(e.get('name') or ''))
        ],
    }


def detail(id):
    return _detail(ident(id), int(time.time() // 300))
