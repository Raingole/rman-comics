import re
import time
import threading
from functools import lru_cache
from urllib.parse import urlparse
import requests
from flask import jsonify, request, Response

HEADERS = {'User-Agent': 'Rman/1.0 (+https://comics.ragole.live)'}

SITES = {
    'danbooru': {
        'name': 'Danbooru',
        'kind': 'danbooru',
        'api': 'https://danbooru.donmai.us',
        'hosts': ('donmai.us',),
    },
    'yandere': {
        'name': 'Yande.re',
        'kind': 'moebooru',
        'api': 'https://yande.re',
        'hosts': ('yande.re',),
    },
    'safebooru': {
        'name': 'Safebooru',
        'kind': 'gelbooru',
        'api': 'https://safebooru.org',
        'hosts': ('safebooru.org',),
    },
}

_locks = {k: threading.Lock() for k in SITES}
_next = {k: 0.0 for k in SITES}


def register(app):
    @app.get('/api/booru/<site>/rank')
    def booru_rank(site):
        valid_site(site)
        order = request.args.get('order', 'popular')
        allow_r18 = request.args.get('r18') == '1'
        try:
            page = max(1, min(100, int(request.args.get('page', 1))))
        except ValueError:
            raise ValueError('页码无效')
        kind = SITES[site]['kind']
        if kind == 'danbooru':
            if allow_r18:
                tags = {'popular': 'order:score', 'rating': 'order:favcount', 'updated': ''}.get(
                    order, 'order:score'
                )
            else:
                tags = {
                    'popular': 'rating:general order:score',
                    'rating': 'rating:general order:favcount',
                    'updated': 'rating:general',
                }.get(order, 'rating:general order:score')
        elif kind == 'moebooru':
            if allow_r18:
                tags = {'popular': 'order:score', 'rating': 'order:vote', 'updated': ''}.get(
                    order, 'order:score'
                )
            else:
                tags = {
                    'popular': 'rating:safe order:score',
                    'rating': 'rating:safe order:vote',
                    'updated': 'rating:safe',
                }.get(order, 'rating:safe order:score')
        else:
            tags = {'popular': 'sort:score:desc', 'rating': 'sort:score:desc', 'updated': ''}.get(
                order, 'sort:score:desc'
            )
        items, more = fetch_list(site, tags=tags, page=page, limit=20, allow_r18=allow_r18)
        return jsonify(items=items, more=more)

    @app.get('/api/booru/<site>/search')
    def booru_search(site):
        valid_site(site)
        q = request.args.get('q', '').strip()[:120]
        mode = request.args.get('mode', 'tag')
        try:
            page = max(1, min(100, int(request.args.get('page', 1))))
        except ValueError:
            raise ValueError('页码无效')
        if not q:
            return jsonify(items=[], more=False)
        if mode == 'id':
            item = get_post(site, q)
            if item.get('r18') and request.args.get('r18') != '1':
                raise ValueError('R18 内容已隐藏')
            return jsonify(items=[_public_item(item)], more=False)
        if mode != 'tag':
            raise ValueError('搜索类型无效')
        allow_r18 = request.args.get('r18') == '1'
        kind = SITES[site]['kind']
        parts = q.split()
        if not allow_r18:
            if kind == 'danbooru' and len(parts) < 2 and not any(t.startswith('rating:') for t in parts):
                q = 'rating:general ' + q
            elif kind == 'moebooru' and not any(t.startswith('rating:') for t in parts):
                q = 'rating:safe ' + q
        items, more = fetch_list(site, tags=q, page=page, limit=20, allow_r18=allow_r18)
        return jsonify(items=items, more=more)

    @app.get('/api/booru/<site>/image/<pid>')
    def booru_image(site, pid):
        kind = request.args.get('kind', 'file')
        if kind not in ('preview', 'file'):
            kind = 'file'
        item = get_post(site, pid)
        if item.get('r18') and request.args.get('r18') != '1':
            raise ValueError('R18 内容已隐藏')
        data, mime = fetch_image_bytes(site, pid, kind=kind)
        out = Response(data, mimetype=mime)
        out.headers['Cache-Control'] = 'private, max-age=86400'
        return out


def valid_site(site):
    if site not in SITES:
        raise ValueError('不支持的图站来源')
    return SITES[site]


def valid_id(value):
    s = str(value or '').strip()
    if not re.fullmatch(r'\d{1,12}', s):
        raise ValueError('作品 ID 无效')
    return s


def _call_json(site, path, params=None):
    cfg = valid_site(site)
    with _locks[site]:
        now = time.monotonic()
        wait = max(0.0, _next[site] - now)
        if wait > 8:
            raise ValueError(f'{cfg["name"]} 请求队列繁忙，请稍后重试')
        if wait:
            time.sleep(wait)
        _next[site] = time.monotonic() + 0.35
    try:
        r = requests.get(
            cfg['api'] + path, params=params, headers=HEADERS, timeout=(8, 20), allow_redirects=False
        )
        if r.status_code == 429:
            raise ValueError(f'{cfg["name"]} 请求过于频繁，请稍后重试')
        if r.status_code == 404:
            raise ValueError(f'{cfg["name"]} 内容不存在')
        if r.status_code != 200:
            raise ValueError(f'{cfg["name"]} 暂时无法访问 ({r.status_code})')
        text = r.text.strip()
        if not text:
            return []
        return r.json()
    except (requests.RequestException, ValueError) as e:
        if isinstance(e, ValueError) and not isinstance(e, requests.exceptions.JSONDecodeError):
            raise
        raise ValueError(f'{cfg["name"]} 网络请求失败') from e


def _allowed_host(site, host):
    if not host:
        return False
    h = host.lower()
    return any(h == d or h.endswith('.' + d) for d in SITES[site]['hosts'])


def _normalize_post(site, x, allow_r18=False):
    if not isinstance(x, dict) or not x.get('id'):
        return None
    pid = str(x['id'])
    kind = SITES[site]['kind']
    if kind == 'danbooru':
        if not allow_r18 and x.get('rating') not in ('g', 's'):
            return None
        preview = x.get('preview_file_url') or x.get('large_file_url') or x.get('file_url') or ''
        file_url = x.get('large_file_url') or x.get('file_url') or preview
        if not file_url or file_url.endswith(('.mp4', '.webm', '.zip')):
            return None
        artist = (x.get('tag_string_artist') or '').strip().replace(' ', ', ')
        chars = (x.get('tag_string_character') or '').strip()
        copyrights = (x.get('tag_string_copyright') or '').strip()
        raw_tags = (x.get('tag_string_general') or x.get('tag_string') or '').split()
        title_parts = [p.replace('_', ' ') for p in (chars.split()[:2] or copyrights.split()[:2])]
        title = ' / '.join(title_parts) if title_parts else f'Danbooru #{pid}'
        page_url = f'https://danbooru.donmai.us/posts/{pid}'
    elif kind == 'moebooru':
        if not allow_r18 and x.get('rating') != 's':
            return None
        preview = x.get('preview_url') or x.get('sample_url') or x.get('file_url') or ''
        file_url = x.get('sample_url') or x.get('file_url') or preview
        if not file_url:
            return None
        raw_tags = (x.get('tags') or '').split()
        artist = x.get('author') or '未知画师'
        title = ' '.join(t.replace('_', ' ') for t in raw_tags[:3]) if raw_tags else f'Yande.re #{pid}'
        page_url = f'https://yande.re/post/show/{pid}'
    else:  # gelbooru / safebooru
        preview = x.get('preview_url') or ''
        file_url = x.get('sample_url') or x.get('file_url') or ''
        if not file_url and x.get('directory') and x.get('image'):
            file_url = f'https://safebooru.org/images/{x["directory"]}/{x["image"]}'
        if not preview and file_url:
            preview = file_url
        if not file_url:
            return None
        raw_tags = (x.get('tags') or '').split()
        artist = x.get('owner') or 'Safebooru'
        title = ' '.join(t.replace('_', ' ') for t in raw_tags[:3]) if raw_tags else f'Safebooru #{pid}'
        page_url = f'https://safebooru.org/index.php?page=post&s=view&id={pid}'

    return {
        'id': pid,
        'title': title[:80],
        'author': artist[:60] or SITES[site]['name'],
        'tags': [t.replace('_', ' ') for t in raw_tags[:12]],
        'thumb': f'/api/booru/{site}/image/{pid}?kind=preview',
        'url': page_url,
        'source': site,
        'pages': 1,
        'r18': (
            x.get('rating') not in ('g', 's')
            if kind == 'danbooru'
            else x.get('rating') != 's' if kind == 'moebooru' else False
        ),
        '_preview_url': preview,
        '_file_url': file_url,
    }


_post_cache = {}
_cache_lock = threading.Lock()


def _cache_put(site, item):
    with _cache_lock:
        if len(_post_cache) > 2000:
            _post_cache.clear()
        _post_cache[(site, item['id'])] = item


def _public_item(item):
    return {k: v for k, v in item.items() if not k.startswith('_')}


def get_post(site, pid):
    valid_site(site)
    pid = valid_id(pid)
    with _cache_lock:
        cached = _post_cache.get((site, pid))
    if cached:
        return cached
    kind = SITES[site]['kind']
    if kind == 'danbooru':
        raw = _call_json(site, f'/posts/{pid}.json')
    elif kind == 'moebooru':
        res = _call_json(site, '/post.json', {'tags': f'id:{pid}', 'limit': 1})
        raw = res[0] if isinstance(res, list) and res else None
    else:
        res = _call_json(
            site, '/index.php', {'page': 'dapi', 's': 'post', 'q': 'index', 'json': 1, 'id': pid}
        )
        raw = res[0] if isinstance(res, list) and res else None
    item = _normalize_post(site, raw, allow_r18=True) if raw else None
    if not item:
        raise ValueError(f'{SITES[site]["name"]} 作品不存在或无可用图片')
    _cache_put(site, item)
    return item


def fetch_list(site, tags='', page=1, limit=20, allow_r18=False):
    valid_site(site)
    kind = SITES[site]['kind']
    if kind == 'danbooru':
        params = {'limit': limit, 'page': page}
        if tags:
            params['tags'] = tags
        raw = _call_json(site, '/posts.json', params)
    elif kind == 'moebooru':
        params = {'limit': limit, 'page': page}
        if tags:
            params['tags'] = tags
        raw = _call_json(site, '/post.json', params)
    else:
        params = {
            'page': 'dapi',
            's': 'post',
            'q': 'index',
            'json': 1,
            'limit': limit,
            'pid': max(0, page - 1),
        }
        if tags:
            params['tags'] = tags
        raw = _call_json(site, '/index.php', params)
    if not isinstance(raw, list):
        return [], False
    items = []
    for x in raw:
        n = _normalize_post(site, x, allow_r18=allow_r18)
        if n:
            _cache_put(site, n)
            items.append(_public_item(n))
    return items, len(raw) >= limit


def fetch_image_bytes(site, pid, kind='file'):
    item = get_post(site, pid)
    url = item['_preview_url'] if kind == 'preview' else item['_file_url']
    if url.startswith('//'):
        url = 'https:' + url
    u = urlparse(url)
    if u.scheme not in ('https', 'http') or not _allowed_host(site, u.hostname):
        raise ValueError('图片地址无效')
    try:
        with requests.get(url, headers=HEADERS, timeout=(8, 30), stream=True, allow_redirects=False) as r:
            mime = r.headers.get('Content-Type', '').split(';')[0].lower()
            if r.status_code != 200 or not mime.startswith('image/'):
                raise ValueError('图片暂时无法获取')
            data = bytearray()
            for chunk in r.iter_content(65536):
                data.extend(chunk)
                if len(data) > 50 * 1024 * 1024:
                    raise ValueError('图片超过大小限制')
        return bytes(data), mime
    except requests.RequestException as e:
        raise ValueError('图片下载失败') from e
