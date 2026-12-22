# Gunicorn entry app:app. Routes register in source order. See SERVICE.md for the request and worker flows.
import perf_boost
import library_schema
import pixiv_ranking
import os, json, re, time, secrets, sqlite3, threading, shutil, io, hmac, hashlib, base64, mimetypes
from functools import lru_cache
from concurrent.futures import ThreadPoolExecutor
from collections import deque
from pathlib import Path
from urllib.parse import quote, urlparse
import requests
from flask import Flask, request, jsonify, session, send_from_directory, Response
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from werkzeug.security import check_password_hash

root = Path(os.environ.get('DATA_DIR', '/data'))
mimetypes.add_type('font/woff2', '.woff2')
root.mkdir(parents=True, exist_ok=True)
key = bytes.fromhex(os.environ['LIBRARY_KEY'])
cipher = AESGCM(key)
app = Flask(__name__, static_folder='static')
app.secret_key = os.environ['SESSION_KEY']
app.config.update(
    SESSION_COOKIE_SECURE=True,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Strict',
    MAX_CONTENT_LENGTH=8 * 1024 * 1024,
)
password_hash = os.environ['PASSWORD_HASH']
lock = threading.Lock()
jobs = {}
active = set()
login_attempts = deque()
headers = {'User-Agent': 'Mozilla/5.0', 'Referer': 'https://www.pixiv.net/'}


# Library encryption, media URLs and account database selection
def seal(data):
    nonce = secrets.token_bytes(12)
    return nonce + cipher.encrypt(nonce, data, None)


def unseal(data):
    return cipher.decrypt(data[:12], data[12:], None)


# Image envelopes bind ciphertext to its work and page. Legacy images remain readable.
IMAGE_MAGIC = b'RMI1'


def image_context(work, page):
    return ('rman/image/v1/' + work + '/' + str(page)).encode('ascii')


def seal_image(data, work, page):
    context = image_context(work, page)
    image_key = hmac.new(key, context, hashlib.sha256).digest()
    nonce = secrets.token_bytes(12)
    return IMAGE_MAGIC + nonce + AESGCM(image_key).encrypt(nonce, data, context)


def unseal_image(data, work, page):
    if not data.startswith(IMAGE_MAGIC):
        return unseal(data)
    context = image_context(work, page)
    image_key = hmac.new(key, context, hashlib.sha256).digest()
    return AESGCM(image_key).decrypt(data[4:16], data[16:], context)


def media_url(url):
    if not isinstance(url, str) or not url:
        return ''
    if url.startswith('/api/pixiv-media/'):
        return url
    u = urlparse(url)
    if (
        u.scheme != 'https'
        or u.hostname != 'i.pximg.net'
        or u.port not in (None, 443)
        or u.username
        or u.password
    ):
        return ''
    token = base64.urlsafe_b64encode(seal(url.encode())).decode().rstrip('=')
    return '/api/pixiv-media/' + token


_INIT_USER_DBS = set()


def _user_db_path():
    try:
        uid = session.get('uid')
        if uid and int(uid) > 1:
            udir = root / 'users_db'
            udir.mkdir(parents=True, exist_ok=True)
            return udir / f'user_{int(uid)}.db'
    except Exception:
        pass
    return root / 'library.db'


def db():
    path = _user_db_path()
    c = sqlite3.connect(path, timeout=20)
    key = str(path)
    if key not in _INIT_USER_DBS:
        library_schema.initialize_library(c)
        c.commit()
        _INIT_USER_DBS.add(key)
    return c


with db():
    pass
with db() as c:
    library_schema.ensure_personal_tables(c)


@app.route('/api/search-history', methods=['GET', 'POST', 'DELETE'])
def search_history():
    if request.method == 'GET':
        with db() as c:
            rows = c.execute(
                'SELECT id,metadata FROM search_history ORDER BY updated DESC LIMIT 100'
            ).fetchall()
        return jsonify(items=[dict(json.loads(unseal(m)), id=id) for id, m in rows])
    if request.method == 'DELETE':
        with db() as c:
            c.execute('DELETE FROM search_history')
        return jsonify(ok=True)
    d = request.get_json(silent=True) or {}
    q = str(d.get('q', '')).strip()[:120]
    source = d.get('source')
    mode = d.get('mode')
    tab = d.get('tab', 'art')
    modes = {
        'jm': ('site', 'id', 'work', 'author', 'tag', 'actor'),
        'pixiv': ('title', 'author', 'authorId', 'id', 'tag'),
        'mangadex': ('title', 'author', 'tag', 'id'),
        'danbooru': ('tag', 'id'),
        'yandere': ('tag', 'id'),
        'safebooru': ('tag', 'id'),
        'yymanhua': ('title', 'author', 'id'),
        'baozimh': ('title',),
        'dongman': ('title',),
    }
    if not q or source not in modes or mode not in modes[source] or tab not in ('art', 'novel', 'author'):
        raise ValueError('搜索历史参数无效')
    entry = {'q': q, 'source': source, 'mode': mode, 'tab': tab, 'time': time.time()}
    id = hmac.new(
        key, json.dumps([q, source, mode, tab], ensure_ascii=False).encode(), hashlib.sha256
    ).hexdigest()
    with db() as c:
        c.execute(
            'INSERT OR REPLACE INTO search_history VALUES (?,?,?)',
            (id, seal(json.dumps(entry, ensure_ascii=False).encode()), entry['time']),
        )
        c.execute(
            'DELETE FROM search_history WHERE id NOT IN (SELECT id FROM search_history ORDER BY updated DESC LIMIT 100)'
        )
    return jsonify(ok=True)


@app.route('/api/search-history/<id>', methods=['DELETE'])
def delete_history(id):
    if not re.fullmatch('[a-f0-9]{64}', id):
        raise ValueError('历史记录无效')
    with db() as c:
        c.execute('DELETE FROM search_history WHERE id=?', (id,))
    return jsonify(ok=True)


@app.route('/api/following', methods=['GET'])
def following():
    with db() as c:
        rows = c.execute('SELECT metadata FROM following ORDER BY updated DESC').fetchall()
    items = [json.loads(unseal(r[0])) for r in rows]
    for item in items:
        item['thumb'] = media_url(item.get('thumb'))
    return jsonify(items=items)


@app.route('/api/following/<id>', methods=['POST', 'DELETE'])
def follow_author(id):
    id = work_id(id)
    if request.method == 'DELETE':
        with db() as c:
            c.execute('DELETE FROM following WHERE id=?', (id,))
        return jsonify(ok=True)
    u = pixjson('/ajax/user/' + id)
    item = {'id': id, 'name': u.get('name', ''), 'thumb': u.get('imageBig') or u.get('image', '')}
    with db() as c:
        c.execute(
            'INSERT OR REPLACE INTO following VALUES (?,?,?)',
            (id, seal(json.dumps(item, ensure_ascii=False).encode()), time.time()),
        )
    return jsonify(ok=True)


# Pixiv requests and account feeds
def pixiv_cookie():
    f = root / 'pixiv-session.enc'
    return unseal(f.read_bytes()).decode() if f.exists() else ''


def pixjson(path, params=None):
    obj = pixraw(path, params)
    if obj.get('error'):
        raise ValueError('Pixiv 拒绝请求，请稍后重试')
    return obj['body']


def pixraw(path, params):
    cookie = pixiv_cookie()
    r = requests.get(
        'https://www.pixiv.net' + path,
        params=params,
        headers=headers,
        cookies={'PHPSESSID': cookie} if cookie else {},
        timeout=25,
        allow_redirects=False,
    )
    r.raise_for_status()
    if r.status_code != 200:
        raise ValueError('Pixiv 请求未完成')
    return r.json()


def novel_summary(n):
    return {
        'id': str(n['id']),
        'title': n.get('title', ''),
        'author': n.get('userName') or n.get('user_name', ''),
        'authorId': str(n.get('userId') or n.get('user_id', '')),
        'thumb': media_url(n.get('url') or n.get('coverUrl', '')),
        'kind': 'novel',
        'xRestrict': n.get('xRestrict') or n.get('x_restrict') or 0,
        'bookmarks': n.get('bookmarkCount') or n.get('bookmark_count', 0),
        'tags': source_tags(n.get('tags') or n.get('tag_a') or []),
    }


def source_tags(value):
    if isinstance(value, dict):
        value = value.get('tags', [])
    if not isinstance(value, list):
        return []
    tags = []
    for t in value:
        name = t.get('tag', '') if isinstance(t, dict) else t
        if isinstance(name, str) and name.strip() and name.strip() not in tags:
            tags.append(name.strip())
    return tags[:200]


@app.route('/api/pixiv-novels')
def pixiv_novels():
    q = request.args.get('q', '').strip()[:120]
    mode = request.args.get('mode', 'title')
    try:
        page = max(1, min(100, int(request.args.get('page', 1))))
    except ValueError:
        raise ValueError('页码无效')
    if not q:
        return jsonify(items=[], more=False)
    if mode == 'id':
        n = pixjson('/ajax/novel/' + work_id(q))
        if n.get('xRestrict') and not pixiv_cookie():
            raise ValueError('需要登录 Pixiv')
        return jsonify(items=[novel_summary(n)], more=False)
    if mode not in ('title', 'tag'):
        raise ValueError('搜索方式无效')
    b = pixjson(
        '/ajax/search/novels/' + quote(q, safe=''),
        {
            'word': q,
            'order': 'date_d',
            'mode': 'all' if pixiv_cookie() else 'safe',
            'p': page,
            's_mode': 's_tag' if mode == 'tag' else 's_tc',
        },
    )
    g = b.get('novel') or {}
    return jsonify(
        items=[novel_summary(n) for n in g.get('data', []) if n.get('id')],
        more=page < int(g.get('lastPage') or 1),
    )


@app.route('/api/pixiv-novel/<id>')
def pixiv_novel(id):
    n = pixjson('/ajax/novel/' + work_id(id))
    if n.get('xRestrict') and not pixiv_cookie():
        raise ValueError('需要登录 Pixiv')
    return jsonify(title=n.get('title', ''), author=n.get('userName', ''), content=n.get('content', ''))


@app.route('/api/pixiv-author-novels/<id>')
def pixiv_author_novels(id):
    uid = work_id(id)
    try:
        page = max(1, min(1000, int(request.args.get('page', 1))))
    except ValueError:
        raise ValueError('页码无效')
    profile = pixjson('/ajax/user/' + uid + '/profile/all')
    ids = sorted((profile.get('novels') or {}).keys(), key=int, reverse=True)
    selected = ids[(page - 1) * 20 : page * 20]
    if not selected:
        return jsonify(items=[], more=False)
    b = pixjson('/ajax/user/' + uid + '/profile/novels', {'ids[]': selected})
    works = b.get('works') or {}
    return jsonify(
        items=[novel_summary(works[i]) for i in selected if i in works], more=page * 20 < len(ids)
    )


@app.route('/api/pixiv-author/<id>')
def pixiv_author_profile(id):
    uid = work_id(id)
    user = pixjson('/ajax/user/' + uid, {'full': 1})
    all_ids = pixjson('/ajax/user/' + uid + '/profile/all')
    top = pixjson('/ajax/user/' + uid + '/profile/top')
    return jsonify(
        id=uid,
        name=user.get('name', ''),
        thumb=media_url(user.get('imageBig') or user.get('image', '')),
        comment=user.get('comment', ''),
        premium=bool(user.get('premium')),
        counts={k: len(all_ids.get(k) or {}) for k in ('illusts', 'manga', 'novels')},
        art=[
            summary(v)
            for k in ('illusts', 'manga')
            for v in list((top.get(k) or {}).values())[:6]
            if v and v.get('id')
        ],
        novels=[
            novel_summary(v) for v in list((top.get('novels') or {}).values())[:6] if v and v.get('id')
        ],
    )


@app.route('/api/pixiv-author-works/<id>')
def pixiv_author_works(id):
    uid = work_id(id)
    kind = request.args.get('kind', 'illust')
    if kind not in ('illust', 'manga'):
        raise ValueError('作品类型无效')
    try:
        page = max(1, min(1000, int(request.args.get('page', 1))))
    except ValueError:
        raise ValueError('页码无效')
    profile = pixjson('/ajax/user/' + uid + '/profile/all')
    ids = sorted(
        (profile.get('illusts' if kind == 'illust' else 'manga') or {}).keys(), key=int, reverse=True
    )
    selected = ids[(page - 1) * 20 : page * 20]
    if not selected:
        return jsonify(items=[], more=False)
    data = pixjson(
        '/ajax/user/' + uid + '/profile/illusts',
        {'ids[]': selected, 'work_category': kind, 'is_first_page': 0},
    )
    works = data.get('works') or {}
    return jsonify(
        items=[summary(works[i]) for i in selected if i in works and works[i]], more=page * 20 < len(ids)
    )


@app.route('/api/pixiv-author-bookmarks/<id>')
def pixiv_author_bookmarks(id):
    uid = work_id(id)
    kind = request.args.get('kind', 'art')
    if kind not in ('art', 'novel'):
        raise ValueError('收藏类型无效')
    try:
        page = max(1, min(1000, int(request.args.get('page', 1))))
    except ValueError:
        raise ValueError('页码无效')
    path = '/ajax/user/' + uid + ('/illusts/bookmarks' if kind == 'art' else '/novels/bookmarks')
    b = pixjson(path, {'tag': '', 'offset': (page - 1) * 30, 'limit': 30, 'rest': 'show'})
    rows = b.get('works') or []
    return jsonify(
        items=[
            dict(summary(n), kind='art') if kind == 'art' else novel_summary(n) for n in rows if n.get('id')
        ],
        more=page * 30 < int(b.get('total') or 0),
    )


@app.route('/api/pixiv-art-pages/<id>')
def pixiv_art_pages(id):
    detail(work_id(id))
    pages = pixjson('/ajax/illust/' + id + '/pages')
    return jsonify(urls=[media_url(p['urls']['regular']) for p in pages])


@app.route('/api/pixiv-bookmarks')
def pixiv_bookmarks():
    if not pixiv_cookie():
        raise ValueError('请先连接 Pixiv 账号')
    kind = request.args.get('kind', 'art')
    visibility = request.args.get('visibility', 'show')
    if kind not in ('art', 'novel') or visibility not in ('show', 'hide'):
        raise ValueError('收藏参数无效')
    try:
        page = max(1, min(100, int(request.args.get('page', 1))))
    except ValueError:
        raise ValueError('页码无效')
    me = pixraw('/ajax/user/self', {}).get('userData') or {}
    uid = work_id(me.get('id', ''))
    path = '/ajax/user/' + uid + ('/illusts/bookmarks' if kind == 'art' else '/novels/bookmarks')
    b = pixjson(path, {'tag': '', 'offset': (page - 1) * 30, 'limit': 30, 'rest': visibility})
    rows = b.get('works') or []
    return jsonify(
        items=[
            dict(summary(n), kind='art') if kind == 'art' else novel_summary(n) for n in rows if n.get('id')
        ],
        more=page * 30 < int(b.get('total') or 0),
    )


@app.route('/api/pixiv-rank')
def pixiv_rank():
    # The same viewer-safe periods used before; no adult/auth-only modes.
    kind = request.args.get('kind', 'illust')
    period = request.args.get('period', 'daily')
    if kind not in ('illust', 'manga', 'novel') or period not in ('daily', 'weekly', 'monthly', 'rookie'):
        raise ValueError('排行榜参数无效')
    # A defensive request ceiling, not a claimed Pixiv ranking limit.
    max_page = 100
    try:
        page = int(request.args.get('page', 1))
    except (ValueError, TypeError):
        raise ValueError('页码无效')
    if not 1 <= page <= max_page:
        raise ValueError('页码须在 1 到 100 之间')

    rows, explicit, next_page, status = _fetch_pixiv_rank(page, kind, period, max_page)
    if kind == 'novel' and rows and not explicit and page < max_page:
        # The novel response may not advertise a next page. Check at most
        # one real successor and stop on an empty or silently repeated page.
        try:
            next_rows, _, _, _ = _fetch_pixiv_rank(page + 1, kind, period, max_page)
        except (ValueError, requests.RequestException):
            status = 'next_unavailable'
        else:
            old_ids = {str(n['id']) for n in rows}
            if any(str(n['id']) not in old_ids for n in next_rows):
                next_page = page + 1
    if rows and page == max_page:
        status = 'safety_limit'

    items = _pixiv_rank_items(rows, kind)
    result = {'items': items, 'more': next_page is not None, 'page': page, 'next_page': next_page}
    if status:
        result['pagination_status'] = status
    return jsonify(result)


def _fetch_pixiv_rank(number, kind, period, max_page):
    if kind == 'novel':
        payload = pixjson('/ajax/ranking/novel', {'mode': period, 'p': number})
        display = payload.get('display_a') or {}
        metadata = (display, payload)
        rows = display.get('rank_a')
    else:
        payload = pixraw('/ranking.php', {'mode': period, 'content': kind, 'format': 'json', 'p': number})
        metadata = (payload,)
        rows = payload.get('contents')

    return pixiv_ranking.parse_page(metadata, rows, number, kind, period, max_page)


def _pixiv_rank_items(rows, kind):
    items = []
    seen = set()
    for n in rows:
        ident = str(n['id'] if kind == 'novel' else n['illust_id'])
        if ident in seen:
            continue
        seen.add(ident)
        if kind == 'novel':
            items.append(dict(novel_summary(n), rank=n.get('rank')))
            continue
        url = n.get('url', '') or ''
        if url.startswith('/'):
            url = 'https://i.pximg.net' + url
        items.append(
            {
                'id': ident,
                'title': n.get('title', ''),
                'author': n.get('user_name', ''),
                'authorId': str(n.get('user_id', '')),
                'pages': int(n.get('illust_page_count') or 1),
                'thumb': media_url(url),
                'rank': n.get('rank'),
                'xRestrict': n.get('x_restrict') or n.get('xRestrict') or 0,
                'kind': 'art',
                'tags': source_tags(n.get('tags', [])),
            }
        )
    return items


@app.route('/api/pixiv-favorites', methods=['GET', 'POST', 'DELETE'])
def pixiv_favorites():
    if request.method == 'GET':
        with db() as c:
            rows = c.execute('SELECT metadata FROM favorites ORDER BY rowid DESC').fetchall()
            progress = {
                id: dict(json.loads(unseal(blob)), updated=updated)
                for id, blob, updated in c.execute(
                    "SELECT id,metadata,updated FROM reading_progress WHERE id LIKE 'fav-art-%'"
                )
            }
        items = [json.loads(unseal(r[0])) for r in rows]
        for item in items:
            item['thumb'] = media_url(item.get('thumb'))
            if item['kind'] == 'art':
                item['progress'] = progress.get('fav-art-' + item['id'])
        return jsonify(items=items)
    data = request.get_json(silent=True) or {}
    kind = data.get('kind')
    id = work_id(data.get('id', ''))
    if kind not in ('author', 'art', 'novel'):
        raise ValueError('收藏类型无效')
    if request.method == 'DELETE':
        with db() as c:
            c.execute('DELETE FROM favorites WHERE kind=? AND id=?', (kind, id))
            if kind == 'art':
                c.execute('DELETE FROM reading_progress WHERE id=?', ('fav-art-' + id,))
                c.execute("DELETE FROM work_favorites WHERE source='pixiv' AND id=?", (id,))
        return jsonify(ok=True)
    item = {
        'kind': kind,
        'id': id,
        'title': str(data.get('title', ''))[:300],
        'author': str(data.get('author', ''))[:150],
        'authorId': str(data.get('authorId', ''))[:15],
        'thumb': str(data.get('thumb', ''))[:1000],
        'xRestrict': int(bool(data.get('xRestrict'))),
        'pages': max(1, min(10000, int(data.get('pages', 1)))),
    }
    with db() as c:
        c.execute(
            'INSERT OR REPLACE INTO favorites VALUES (?,?,?)',
            (kind, id, seal(json.dumps(item, ensure_ascii=False).encode())),
        )
    return jsonify(ok=True)


def image_bytes(url):
    u = urlparse(url)
    if (
        u.scheme != 'https'
        or u.hostname != 'i.pximg.net'
        or u.port not in (None, 443)
        or u.username
        or u.password
    ):
        raise ValueError('无效的图片地址')
    with requests.get(url, headers=headers, stream=True, timeout=(15, 45), allow_redirects=False) as r:
        r.raise_for_status()
        if r.status_code != 200 or not r.headers.get('Content-Type', '').startswith('image/'):
            raise ValueError('图片无法获取')
        mime = r.headers['Content-Type'].split(';')[0]
        if mime not in ('image/jpeg', 'image/png', 'image/webp', 'image/gif', 'image/avif'):
            raise ValueError('不支持的图片格式')
        buf = bytearray()
        for chunk in r.iter_content(65536):
            buf.extend(chunk)
            if len(buf) > 50 * 1024 * 1024:
                raise ValueError('单张图片超过 50 MB')
        return bytes(buf), mime


def work_id(s):
    if not re.fullmatch(r'[0-9]{1,15}', str(s)):
        raise ValueError('作品 ID 无效')
    return str(s)


def detail(id):
    item = pixjson('/ajax/illust/' + work_id(id), {'full': 1})
    if (item.get('xRestrict', 0) and not pixiv_cookie()) or item.get('illustType') not in (0, 1):
        raise ValueError('仅支持公开全年龄静态图片及漫画')
    return item


def summary(x):
    return {
        'id': str(x['id']),
        'title': x.get('title', ''),
        'author': x.get('userName', ''),
        'authorId': str(x.get('userId', '')),
        'pages': x.get('pageCount', 1),
        'xRestrict': x.get('xRestrict', 0),
        'kind': x.get('illustType', 0),
        'thumb': media_url((x.get('urls') or {}).get('small', '') or x.get('url', '')),
        'tags': source_tags(x.get('tags') or []),
    }


# Request guards, response headers and session endpoints
@app.before_request
def protect():
    if request.path.startswith('/api/'):
        if not session.get('logged'):
            return jsonify(error='请先登录'), 401
        ensure_jm_monitor()
        if request.method not in ('GET', 'HEAD') and not secrets.compare_digest(
            request.headers.get('X-CSRF-Token', ''), session.get('csrf', '!')
        ):
            return jsonify(error='请求验证失败'), 403


@app.after_request
def secure(r):
    r.headers['X-Content-Type-Options'] = 'nosniff'
    r.headers['X-Frame-Options'] = 'DENY'
    r.headers['Referrer-Policy'] = 'no-referrer'
    r.headers['Content-Security-Policy'] = (
        "default-src 'self'; connect-src 'self'; img-src 'self' blob: https://lain.bgm.tv; style-src 'self'; script-src 'self'; media-src 'self' blob:; object-src 'none'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    if not (request.path.startswith('/static/') or (r.content_type or '').startswith('image/')):
        r.headers['Cache-Control'] = 'no-store'
    return r


@app.errorhandler(ValueError)
def bad(e):
    return jsonify(error=str(e)), 400


@app.errorhandler(requests.RequestException)
def upstream(e):
    return jsonify(error='无法访问 Pixiv，请稍后重试'), 502


@app.route('/')
def home():
    return send_from_directory('static', 'index.html')


@app.route('/<path:path>')
def static_file(path):
    return send_from_directory('static', path)


@app.route('/login', methods=['POST'])
def login():
    with lock:
        now = time.monotonic()
        while login_attempts and now - login_attempts[0] > 300:
            login_attempts.popleft()
        if len(login_attempts) >= 20:
            return jsonify(error='登录尝试过多，请五分钟后重试'), 429
        login_attempts.append(now)
    data = request.get_json(silent=True) or {}
    if not check_password_hash(password_hash, str(data.get('password', ''))):
        return jsonify(error='密码错误'), 403
    session.clear()
    session['logged'] = True
    session['csrf'] = secrets.token_urlsafe(32)
    return jsonify(csrf=session['csrf'])


@app.route('/session')
def state():
    return jsonify(logged=bool(session.get('logged')), csrf=session.get('csrf', ''))


@app.route('/api/logout', methods=['POST'])
def logout():
    session.clear()
    return jsonify(ok=True)


@app.route('/api/search')
def search():
    q = request.args.get('q', '').strip()[:120]
    mode = request.args.get('mode', 'title')
    try:
        page = max(1, min(100, int(request.args.get('page', 1))))
    except ValueError:
        raise ValueError('页码无效')
    if not q:
        return jsonify(items=[], more=False)
    if mode == 'author' and pixiv_cookie():
        body = pixjson(
            '/ajax/search/users', {'nick': q, 's_mode': 's_usr', 'i': 1, 'p': page, 'lang': 'zh'}
        )
        users = body.get('users', []) if isinstance(body, dict) else []
        return jsonify(
            items=[],
            authors=[
                {
                    'id': str(u.get('userId', '')),
                    'name': u.get('userName') or u.get('name', ''),
                    'thumb': media_url(u.get('image', '')),
                }
                for u in users
                if str(u.get('userId', '')).isdigit()
            ],
            more=False,
        )
    if mode == 'id':
        x = detail(q)
        return jsonify(items=[summary(x)], more=False)
    if mode == 'authorId':
        uid = work_id(q)
        profile = pixjson('/ajax/user/' + uid + '/profile/all')
        ids = list((profile.get('illusts') or {})) + list((profile.get('manga') or {}))
        ids = sorted(set(ids), key=int, reverse=True)
        items = []
        for id in ids[(page - 1) * 20 : page * 20]:
            try:
                items.append(summary(detail(id)))
            except (ValueError, requests.RequestException):
                continue
            time.sleep(0.15)
        return jsonify(items=items, more=page * 20 < len(ids))
    if mode not in ('title', 'author', 'tag'):
        raise ValueError('搜索类型无效')
    result = pixjson(
        '/ajax/search/artworks/' + quote(q, safe=''),
        {
            'word': q,
            'order': 'date_d',
            'mode': 'all' if pixiv_cookie() else 'safe',
            'p': page,
            's_mode': 's_tag' if mode == 'tag' else 's_tc',
            'type': 'all',
        },
    )
    group = result.get('illustManga') or {}
    items = [
        summary(x)
        for x in group.get('data', [])
        if x.get('id') and (not x.get('xRestrict') or pixiv_cookie()) and x.get('illustType') in (0, 1)
    ]
    if mode == 'author':
        items = [x for x in items if q.casefold() in x['author'].casefold()]
    return jsonify(items=items, more=page * 60 < int(group.get('total') or 0))


@app.route('/api/pixiv-session', methods=['GET', 'POST', 'DELETE'])
def pixiv_session():
    f = root / 'pixiv-session.enc'
    if request.method == 'GET':
        return jsonify(configured=f.exists())
    if request.method == 'DELETE':
        f.unlink(missing_ok=True)
        return jsonify(configured=False)
    value = str((request.get_json(silent=True) or {}).get('cookie', '')).strip()
    match = re.search(r'(?:^|;\s*)PHPSESSID=([^;\s]+)', value)
    if match:
        value = match.group(1)
    if not re.fullmatch(r'[A-Za-z0-9_%.-]{8,256}', value):
        raise ValueError('请输入有效的 PHPSESSID')
    tmp = root / '.pixiv-session.tmp'
    tmp.write_bytes(seal(value.encode()))
    tmp.chmod(0o600)
    tmp.replace(f)
    return jsonify(configured=True)


jm_search_guard = threading.Lock()
jm_search_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='jm-search')
jm_search_tasks = {}
JM_CHECK_INTERVAL = 300
jm_line_guard = threading.Lock()
jm_line_state = {'running': False, 'checked': 0, 'lines': []}
jm_monitor_started = False


# JM availability, search and previews
def check_jm_line(route):
    impl, host = route
    started = time.monotonic()
    try:
        client = make_jm_client(impl, [host], timeout=5, retries=0)
        result = client.search_site('test', page=1)
        # A parsed search response is required for a healthy route.
        if result.content is None:
            raise ValueError('搜索响应无效')
        return {'impl': impl, 'host': host, 'ok': True, 'ms': round((time.monotonic() - started) * 1000)}
    except Exception:
        return {'impl': impl, 'host': host, 'ok': False, 'ms': None}


def jm_line_monitor():
    global jm_line_state
    from jmcomic import JmModuleConfig

    while True:
        started = time.monotonic()
        with jm_line_guard:
            jm_line_state['running'] = True
        try:
            routes = [
                ('html', '18comic.vip'),
            ]
            routes += [
                ('api', h)
                for h in sorted(set([h for h in JmModuleConfig.DOMAIN_API_LIST if h != 'www.cdnutc.me']))
            ]
            with ThreadPoolExecutor(max_workers=len(routes), thread_name_prefix='jm-line') as pool:
                lines = list(pool.map(check_jm_line, routes))
            lines.sort(key=lambda x: (not x['ok'], x['ms'] or 0))
            with jm_line_guard:
                jm_line_state = {'running': False, 'checked': time.time(), 'lines': lines}
        except Exception:
            with jm_line_guard:
                jm_line_state['running'] = False
        time.sleep(max(1, JM_CHECK_INTERVAL - (time.monotonic() - started)))


_JM_MON_FD = None


def ensure_jm_monitor():
    global jm_monitor_started
    with jm_line_guard:
        if jm_monitor_started:
            return
        jm_monitor_started = True
        global _JM_MON_FD
        try:
            import fcntl

            _JM_MON_FD = open(str(root / '.leader_jm_monitor.lock'), 'w')
            fcntl.flock(_JM_MON_FD, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception:
            _JM_MON_FD = None
            return
        threading.Thread(target=jm_line_monitor, daemon=True, name='jm-line-monitor').start()


def ranked_jm_lines():
    with jm_line_guard:
        good = [(x['impl'], x['host']) for x in jm_line_state['lines'] if x['ok']]
    # Keep the known web route available while the first check is running.
    return list(dict.fromkeys(good + [('html', '18comic.vip')]))


@app.route('/api/jm-lines')
def jm_lines():
    ensure_jm_monitor()
    with jm_line_guard:
        return jsonify({**jm_line_state, 'interval': JM_CHECK_INTERVAL})


def run_jm_search(q, mode, page, order):
    from jmcomic import JmMagicConstants as C

    ensure_jm_monitor()
    order = {
        'latest': C.ORDER_BY_LATEST,
        'view': C.ORDER_BY_VIEW,
        'score': C.ORDER_BY_SCORE,
        'like': C.ORDER_BY_LIKE,
    }[order]
    match = re.fullmatch(r'(?:JM)?([0-9]{1,15})', q, re.I)
    if mode == 'id' or (mode in ('site', 'work') and match):
        if not match:
            raise ValueError('请输入数字车号，例如 JM350234')
    last_error = None
    for impl, host in ranked_jm_lines()[:3]:
        try:
            client = make_jm_client(impl, [host], timeout=7, retries=0)
            if mode == 'id' or (mode in ('site', 'work') and match):
                album = client.get_album_detail(match.group(1))
                return {
                    'items': [
                        {
                            'id': str(album.album_id),
                            'title': str(album.name),
                            'author': ', '.join(getattr(album, 'authors', None) or []),
                            'thumb': '/api/jm-cover/' + str(album.album_id),
                            'tags': source_tags(album.tags),
                        }
                    ],
                    'more': False,
                    'line': host,
                }
            result = getattr(client, 'search_' + mode)(q, page=page, order_by=order)
            break
        except Exception as e:
            last_error = e
    else:
        raise RuntimeError('JM 线路暂时不可用') from last_error
    items = [
        {'id': str(id), 'title': str(info.get('name', '')), 'tags': source_tags(info.get('tags') or [])}
        for id, info in result.content
        if str(id).isdigit()
    ]
    return {
        'items': items,
        'more': bool(
            result.has_next_page if result.has_next_page is not None else page < result.page_count
        ),
        'line': host,
    }


def run_jm_rank(period, page):
    from jmcomic import JmModuleConfig

    ensure_jm_monitor()
    method = {'daily': 'day_ranking', 'weekly': 'week_ranking', 'monthly': 'month_ranking'}[period]
    candidates = []
    for impl, host in ranked_jm_lines():
        if impl == 'api' and (impl, host) not in candidates:
            candidates.append((impl, host))
    for host in [h for h in JmModuleConfig.DOMAIN_API_LIST if h != 'www.cdnutc.me']:
        if ('api', host) not in candidates:
            candidates.append(('api', host))
    last_error = None
    for impl, host in candidates[:5]:
        try:
            client = make_jm_client(impl, [host], timeout=7, retries=0)
            result = getattr(client, method)(page=page)
            return {
                'items': [
                    {
                        'id': str(id),
                        'title': str(info.get('name', '')),
                        'tags': source_tags(info.get('tags', [])),
                        'rank': (page - 1) * result.page_size + i + 1,
                    }
                    for i, (id, info) in enumerate(result.content)
                    if str(id).isdigit()
                ],
                'more': bool(
                    result.has_next_page if result.has_next_page is not None else page < result.page_count
                ),
                'line': host,
            }
        except Exception as e:
            last_error = e
    raise RuntimeError('JM 线路暂时不可用') from last_error


def jm_task_result(key, fn, args):
    with jm_search_guard:
        now = time.monotonic()
        for k, (f, created) in list(jm_search_tasks.items()):
            if f.done() and now - created > 120:
                del jm_search_tasks[k]
        if key not in jm_search_tasks:
            if sum(not f.done() for f, _ in jm_search_tasks.values()) >= 12:
                return jsonify(error='JM 搜索队列繁忙，请稍后重试'), 429
            if len(jm_search_tasks) >= 64:
                for k, (f, _) in list(jm_search_tasks.items()):
                    if f.done():
                        del jm_search_tasks[k]
                        break
            jm_search_tasks[key] = (jm_search_pool.submit(fn, *args), now)
        future = jm_search_tasks[key][0]
    if not future.done():
        return jsonify(pending=True), 202
    try:
        return jsonify(future.result())
    except Exception as e:
        with jm_search_guard:
            if jm_search_tasks.get(key, (None,))[0] is future:
                del jm_search_tasks[key]
        if isinstance(e, ValueError):
            return jsonify(error=str(e)), 400
        return jsonify(error='JM 暂时无法获取数据，请稍后重试'), 502


@app.route('/api/jm-rank')
def jm_rank():
    period = request.args.get('period', 'daily')
    if period not in ('daily', 'weekly', 'monthly'):
        raise ValueError('排行周期无效')
    try:
        page = max(1, min(100, int(request.args.get('page', 1))))
    except ValueError:
        raise ValueError('页码无效')
    return jm_task_result(('rank', period, page), run_jm_rank, (period, page))


@app.route('/api/jm-search')
def jm_search():
    q = request.args.get('q', '').strip()[:120]
    mode = request.args.get('mode', 'site')
    if mode not in ('site', 'work', 'author', 'tag', 'actor', 'id'):
        raise ValueError('搜索类型无效')
    try:
        page = max(1, min(100, int(request.args.get('page', 1))))
    except ValueError:
        raise ValueError('页码无效')
    order = request.args.get('order', 'latest')
    if not q or order not in ('latest', 'view', 'score', 'like'):
        raise ValueError('搜索参数无效')
    return jm_task_result((q, mode, page, order), run_jm_search, (q, mode, page, order))


@app.route('/api/preview')
def preview():
    data, mime = image_bytes(request.args.get('url', ''))
    return Response(data, mimetype=mime)


@app.route('/api/pixiv-media/<token>')
def pixiv_media(token):
    try:
        if len(token) > 4096:
            raise ValueError()
        raw = base64.urlsafe_b64decode(token + '=' * (-len(token) % 4))
        url = unseal(raw).decode()
    except Exception:
        return jsonify(error='图片凭证无效'), 400
    data, mime = image_bytes(url)
    return Response(data, mimetype=mime)


def jm_id(value):
    return work_id(value)


def make_jm_client(impl='api', domain_list=None, timeout=8, retries=1):
    from jmcomic import JmOption, JmModuleConfig

    # Avoid a separate network request to refresh domains on every client creation.
    JmModuleConfig.FLAG_API_CLIENT_AUTO_UPDATE_DOMAIN = False
    if domain_list is None:
        domain_list = (
            list([h for h in JmModuleConfig.DOMAIN_API_LIST if h != 'www.cdnutc.me'])
            if impl == 'api'
            else ['18comic.vip']
        )
    option = JmOption.construct({'client': {'retry_times': 0}})
    client = option.new_jm_client(impl=impl, domain_list=domain_list, cache=False, timeout=timeout)
    client.retry_times = retries
    for method in ('get', 'post'):
        original = getattr(client.postman, method)

        def bounded(*args, _original=original, **kwargs):
            kwargs.setdefault('timeout', timeout)
            return _original(*args, **kwargs)

        setattr(client.postman, method, bounded)
    return client


def jm_client():
    return make_jm_client('api')


cover_slots = threading.BoundedSemaphore(6)


@lru_cache(maxsize=256)
def jm_cover_bytes(id):
    from jmcomic import JmOption, JmcomicText

    client = make_jm_client('html', ['18comic.vip'])
    url = JmcomicText.get_album_cover_url(id, size='_3x4')
    resp = client.get_jm_image(url)
    resp.require_success()
    im = resp.to_decoded_image(decode_image=False)
    try:
        im.thumbnail((400, 533))
        rgb = im.convert('RGB')
        out = io.BytesIO()
        try:
            rgb.save(out, format='JPEG', quality=85)
        finally:
            rgb.close()
        return out.getvalue()
    finally:
        im.close()


@app.route('/api/jm-cover/<id>')
def jm_cover(id):
    id = jm_id(id)
    if not cover_slots.acquire(timeout=12):
        return jsonify(error='封面加载繁忙'), 503
    try:
        return Response(jm_cover_bytes(id), mimetype='image/jpeg')
    except Exception:
        return jsonify(error='封面加载失败'), 502
    finally:
        cover_slots.release()


def encode_jm_image(client, image):
    im = client.get_decoded_image_by_detail(image)
    try:
        if im.width * im.height > 60_000_000:
            raise ValueError('图片尺寸过大')
        out = io.BytesIO()
        if im.mode in ('RGBA', 'LA') or 'transparency' in im.info:
            im.save(out, format='PNG')
            mime = 'image/png'
        else:
            rgb = im.convert('RGB')
            try:
                rgb.save(out, format='JPEG', quality=95)
            finally:
                rgb.close()
            mime = 'image/jpeg'
        return out.getvalue(), mime
    finally:
        im.close()


jm_previews = {}
preview_lock = threading.Lock()


def jm_preview_entry(id):
    with preview_lock:
        now = time.monotonic()
        for k in list(jm_previews):
            if now - jm_previews[k]['time'] > 300:
                del jm_previews[k]
        if id in jm_previews:
            return jm_previews[id]
    client = jm_client()
    album = client.get_album_detail(id)
    chapters = [{'id': str(ep[0]), 'title': str(ep[2])} for ep in album.episode_list]
    if not chapters:
        raise ValueError('作品没有章节')
    photo = client.get_photo_detail(chapters[0]['id'], fetch_album=False)
    entry = {
        'time': time.monotonic(),
        'client': client,
        'photos': {0: photo},
        'chapters': chapters,
        'title': album.name,
        'author': album.author,
        'pages': album.page_count,
        'lock': threading.Lock(),
    }
    with preview_lock:
        if id in jm_previews:
            return jm_previews[id]
        if len(jm_previews) >= 16:
            jm_previews.pop(next(iter(jm_previews)))
        jm_previews[id] = entry
        return entry


@app.route('/api/jm-preview/<id>')
def jm_preview_info(id):
    try:
        e = jm_preview_entry(jm_id(id))
        return jsonify(
            id=id,
            title=e['title'],
            author=e['author'],
            pages=len(e['photos'][0].page_arr),
            total=e['pages'],
            chapters=[{'title': c['title']} for c in e['chapters']],
        )
    except Exception:
        return jsonify(error='无法获取 JM 预览，请检查车号或稍后重试'), 502


def jm_preview_photo(entry, chapter):
    if chapter >= len(entry['chapters']):
        raise ValueError('章节不存在')
    if chapter not in entry['photos']:
        entry['photos'][chapter] = entry['client'].get_photo_detail(
            entry['chapters'][chapter]['id'], fetch_album=False
        )
    return entry['photos'][chapter]


@app.route('/api/jm-preview/<id>/chapter/<int:chapter>')
def jm_preview_chapter(id, chapter):
    try:
        e = jm_preview_entry(jm_id(id))
        with e['lock']:
            photo = jm_preview_photo(e, chapter)
        return jsonify(pages=len(photo.page_arr), title=e['chapters'][chapter]['title'])
    except Exception:
        return jsonify(error='无法加载章节'), 502


@app.route('/api/jm-preview/<id>/<int:page>')
@app.route('/api/jm-preview/<id>/<int:chapter>/<int:page>')
def jm_preview_image(id, page, chapter=0):
    try:
        e = jm_preview_entry(jm_id(id))
        with e['lock']:
            photo = jm_preview_photo(e, chapter)
            if page >= len(photo.page_arr):
                return jsonify(error='页码无效'), 404
            data, mime = encode_jm_image(e['client'], photo.create_image_detail(page))
        return Response(data, mimetype=mime)
    except Exception:
        return jsonify(error='JM 图片获取失败'), 502


# Library imports, jobs, tags and stored images
def save_jm_work(id):
    key_id = 'jm' + id
    temp = root / ('.pending-' + key_id)
    try:
        client = jm_client()
        album = client.get_album_detail(id)
        if not 0 < album.page_count <= 600:
            raise ValueError('作品页数超过 600 页或页数无效')
        if temp.exists():
            shutil.rmtree(temp)
        temp.mkdir(mode=0o700)
        meta = {
            'id': key_id,
            'source': 'jm',
            'title': album.name,
            'author': album.author,
            'authorId': '',
            'pages': 0,
            'mime': [],
            'chapters': [],
            'tags': source_tags(album.tags),
            'tagsUpdated': time.time(),
        }
        for episode in album.episode_list:
            photo = client.get_photo_detail(str(episode[0]), fetch_album=False)
            meta['chapters'].append(
                {'title': str(episode[2]), 'start': meta['pages'], 'pages': len(photo.page_arr)}
            )
            if meta['pages'] + len(photo.page_arr) > 600:
                raise ValueError('作品超过 600 页')
            for i in range(len(photo.page_arr)):
                if shutil.disk_usage(root).free < 2 * 1024**3:
                    raise ValueError('服务器空间不足 2 GB')
                data, mime = encode_jm_image(client, photo.create_image_detail(i))
                (temp / str(meta['pages'])).write_bytes(seal_image(data, key_id, meta['pages']))
                meta['mime'].append(mime)
                meta['pages'] += 1
                jobs[key_id] = {
                    'status': 'saving',
                    'done': meta['pages'],
                    'total': max(album.page_count, meta['pages']),
                }
                time.sleep(0.25)
        if not meta['pages']:
            raise ValueError('作品没有图片')
        dest = root / key_id
        if dest.exists():
            raise ValueError('作品已存在')
        temp.rename(dest)
        with db() as c:
            c.execute(
                'INSERT INTO works VALUES (?,?)',
                (key_id, seal(json.dumps(meta, ensure_ascii=False).encode())),
            )
        jobs[key_id] = {'status': 'done', 'done': meta['pages'], 'total': meta['pages']}
    except Exception as e:
        if temp.exists():
            shutil.rmtree(temp)
        jobs[key_id] = {
            'status': 'error',
            'error': str(e) if isinstance(e, ValueError) else 'JM 下载失败，请稍后重试',
        }
    finally:
        with lock:
            active.discard(key_id)


@app.route('/api/jm-import/<id>', methods=['POST'])
def jm_import(id):
    key_id = 'jm' + jm_id(id)
    with lock:
        with db() as c:
            if c.execute('SELECT 1 FROM works WHERE id=?', (key_id,)).fetchone():
                return jsonify(error='作品已在图库中'), 409
        if key_id in active:
            return jsonify(ok=True)
        if active:
            return jsonify(error='已有下载任务，请等待完成'), 409
        active.add(key_id)
        jobs[key_id] = {'status': 'saving', 'done': 0, 'total': 0}
    threading.Thread(target=save_jm_work, args=(id,), daemon=True).start()
    return jsonify(ok=True), 202


def save_work(id):
    temp = root / ('.pending-' + id)
    try:
        x = detail(id)
        pages = pixjson('/ajax/illust/' + id + '/pages')
        if not pages or len(pages) > 200:
            raise ValueError('作品页数超过限制')
        if shutil.disk_usage(root).free < 2 * 1024**3:
            raise ValueError('服务器剩余空间不足 2 GB')
        if temp.exists():
            shutil.rmtree(temp)
        temp.mkdir(mode=0o700)
        meta = summary(x)
        meta['source'] = 'pixiv'
        meta['tagsUpdated'] = time.time()
        meta.pop('thumb', None)
        meta['pages'] = len(pages)
        meta['mime'] = []
        for i, p in enumerate(pages):
            if shutil.disk_usage(root).free < 2 * 1024**3:
                raise ValueError('服务器空间不足')
            data, mime = image_bytes(p['urls']['original'])
            (temp / str(i)).write_bytes(seal_image(data, id, i))
            meta['mime'].append(mime)
            jobs[id] = {'status': 'saving', 'done': i + 1, 'total': len(pages)}
            time.sleep(0.25)
        thumb_url = (x.get('urls') or {}).get('small')
        if thumb_url:
            try:
                thumb, mime = image_bytes(thumb_url)
            except (ValueError, requests.RequestException):
                thumb, mime = None, None
        else:
            thumb, mime = None, None
        if thumb:
            (temp / 'cover').write_bytes(seal_image(thumb, id, 'cover'))
            meta['coverMime'] = mime
        dest = root / id
        if dest.exists():
            raise ValueError('作品已存在')
        temp.rename(dest)
        with db() as c:
            c.execute(
                'INSERT INTO works VALUES (?,?)', (id, seal(json.dumps(meta, ensure_ascii=False).encode()))
            )
        jobs[id] = {'status': 'done', 'done': len(pages), 'total': len(pages)}
    except Exception as e:
        if temp.exists():
            shutil.rmtree(temp)
        jobs[id] = {
            'status': 'error',
            'error': str(e) if isinstance(e, ValueError) else '下载失败，请稍后重试',
        }
    finally:
        with lock:
            active.discard(id)


@app.route('/api/import/<id>', methods=['POST'])
def import_work(id):
    id = work_id(id)
    with lock:
        with db() as c:
            if c.execute('SELECT 1 FROM works WHERE id=?', (id,)).fetchone():
                return jsonify(error='作品已在图库中'), 409
        if id in active:
            return jsonify(ok=True)
        if active:
            return jsonify(error='已有下载任务，请等待完成'), 409
        active.add(id)
        jobs[id] = {'status': 'saving', 'done': 0, 'total': 0}
    threading.Thread(target=save_work, args=(id,), daemon=True).start()
    return jsonify(ok=True), 202


@app.route('/api/jobs')
def get_jobs():
    return jsonify(jobs=jobs)


@app.route('/api/library')
def library():
    with db() as c:
        rows = c.execute('SELECT metadata FROM works ORDER BY rowid DESC').fetchall()
        progress = {
            id: dict(json.loads(unseal(blob)), updated=updated)
            for id, blob, updated in c.execute('SELECT id,metadata,updated FROM reading_progress')
        }
    items = [json.loads(unseal(row[0])) for row in rows]
    for item in items:
        item.setdefault('source', 'jm' if item['id'].startswith('jm') else 'pixiv')
        item.setdefault('tags', [])
        item['progress'] = progress.get(item['id'])
    start_tag_refresh(False)
    return jsonify(items=items)


tag_guard = threading.Lock()
tag_status = {'running': False, 'done': 0, 'total': 0, 'failed': 0, 'lastAttempt': 0}
TAG_TTL = 15 * 60


def refresh_library_tags(force):
    client = None
    try:
        with db() as c:
            rows = c.execute('SELECT id,metadata FROM works').fetchall()
        work = []
        for id, blob in rows:
            meta = json.loads(unseal(blob))
            if force or time.time() - float(meta.get('tagsUpdated') or 0) > TAG_TTL:
                work.append((id, meta))
        with tag_guard:
            tag_status['total'] = len(work)
        for id, meta in work:
            try:
                if meta.get('source') == 'yymanhua':
                    tags = yy.detail(meta['workId'])['tags']
                elif meta.get('source') in ('danbooru', 'yandere', 'safebooru'):
                    tags = meta.get('tags', [])
                elif id.startswith('md') and meta.get('source') == 'mangadex':
                    tags = md.manga_summary(md.manga(meta['mangaId']))['tags']
                elif id.startswith('jm'):
                    if client is None:
                        client = jm_client()
                        client.retry_times = 1
                    album = client.get_album_detail(id[2:])
                    tags = source_tags(album.tags)
                else:
                    tags = source_tags(detail(id).get('tags', []))
                meta['tags'] = tags
                meta['tagsUpdated'] = time.time()
                with db() as c:
                    c.execute(
                        'UPDATE works SET metadata=? WHERE id=?',
                        (seal(json.dumps(meta, ensure_ascii=False).encode()), id),
                    )
            except Exception:
                with tag_guard:
                    tag_status['failed'] += 1
            finally:
                with tag_guard:
                    tag_status['done'] += 1
            time.sleep(0.5)
    finally:
        with tag_guard:
            tag_status['running'] = False


def start_tag_refresh(force):
    with tag_guard:
        now = time.time()
        if tag_status['running'] or (not force and now - tag_status['lastAttempt'] < TAG_TTL):
            return
        tag_status.update(running=True, done=0, total=0, failed=0, lastAttempt=now)
    threading.Thread(target=refresh_library_tags, args=(force,), daemon=True).start()


@app.route('/api/library-tags', methods=['GET', 'POST'])
def library_tags():
    if request.method == 'POST':
        start_tag_refresh(True)
    with tag_guard:
        return jsonify(dict(tag_status))


@app.route('/api/image/<id>/<page>')
def stored_image(id, page):
    if not (
        re.fullmatch(r'(?:jm|yyc|danbooru|yandere|safebooru)?[0-9]{1,15}', id)
        or re.fullmatch('md' + md.UUID, id)
        or re.fullmatch(r'bao[0-9a-f]{32}', id)
        or re.fullmatch(r'dongc[0-9]{1,12}', id)
        or re.fullmatch(r'dm5c[0-9]{1,12}', id)
        or re.fullmatch(r'komiic[0-9]{1,12}', id)
        or re.fullmatch(r'lz[0-9]{10,18}', id)
    ):
        raise ValueError('作品 ID 无效')
    with db() as c:
        row = c.execute('SELECT metadata FROM works WHERE id=?', (id,)).fetchone()
    if not row:
        return jsonify(error='作品不存在'), 404
    meta = json.loads(unseal(row[0]))
    if page == 'cover' and meta.get('coverMime'):
        file = root / id / 'cover'
        mime = meta['coverMime']
    else:
        if page == 'cover':
            page = '0'
        if not page.isdigit() or int(page) >= meta['pages']:
            return jsonify(error='页码无效'), 404
        file = root / id / str(int(page))
        mime = meta['mime'][int(page)]
    try:
        data = unseal_image(file.read_bytes(), id, 'cover' if file.name == 'cover' else int(file.name))
    except (OSError, ValueError, InvalidTag):
        return jsonify(error='图片解密失败'), 500
    response = Response(data, mimetype=mime)
    response.headers['Cache-Control'] = 'private, no-store'
    return response


# MangaDex and Booru imports
from mangadex import register as register_mangadex

register_mangadex(app)

# MangaDex chapters are stored separately and encrypted with the existing library key.
import mangadex as md


def save_md_chapter(chapter_id):
    key_id = 'md' + chapter_id
    temp = root / ('.pending-' + key_id)
    try:
        chapter = md.chapter_info_cached(chapter_id, int(time.time() // 300))
        manga_id = next(
            (r['id'] for r in chapter.get('relationships', []) if r.get('type') == 'manga'), None
        )
        if not manga_id:
            raise ValueError('章节缺少作品信息')
        info = md.manga_summary(md.manga(manga_id))
        a = chapter.get('attributes') or {}
        groups = [
            (r.get('attributes') or {}).get('name') or r.get('id')
            for r in chapter.get('relationships', [])
            if r.get('type') == 'scanlation_group'
        ]
        files = md.home(chapter_id).get('chapter') or {}
        total = len(files.get('data') or files.get('dataSaver') or [])
        if not 0 < total <= 600:
            raise ValueError('章节页数无效或超过 600 页')
        if shutil.disk_usage(root).free < 2 * 1024**3:
            raise ValueError('服务器空间不足 2 GB')
        if temp.exists():
            shutil.rmtree(temp)
        temp.mkdir(mode=0o700)
        meta = {
            'id': key_id,
            'source': 'mangadex',
            'mangaId': manga_id,
            'chapterId': chapter_id,
            'title': info['title'] + ' · ' + (a.get('chapter') or a.get('title') or '章节'),
            'author': info['author'],
            'groups': groups,
            'tags': info['tags'],
            'tagsUpdated': time.time(),
            'pages': total,
            'mime': [],
        }
        for i in range(total):
            if shutil.disk_usage(root).free < 2 * 1024**3:
                raise ValueError('服务器空间不足 2 GB')
            response = md.page_image(chapter_id, i, original=True)
            data = response.get_data()
            (temp / str(i)).write_bytes(seal_image(data, key_id, i))
            meta['mime'].append(response.mimetype)
            jobs[key_id] = {'status': 'saving', 'done': i + 1, 'total': total}
        dest = root / key_id
        if dest.exists():
            raise ValueError('章节已存在')
        temp.rename(dest)
        with db() as c:
            c.execute(
                'INSERT INTO works VALUES (?,?)',
                (key_id, seal(json.dumps(meta, ensure_ascii=False).encode())),
            )
        jobs[key_id] = {'status': 'done', 'done': total, 'total': total}
    except Exception as e:
        if temp.exists():
            shutil.rmtree(temp)
        jobs[key_id] = {
            'status': 'error',
            'error': str(e) if isinstance(e, ValueError) else 'MangaDex 下载失败，请重试',
        }
    finally:
        with lock:
            active.discard(key_id)


@app.post('/api/mangadex/import/<chapter_id>')
def md_import(chapter_id):
    key_id = 'md' + md.valid_id(chapter_id)
    with lock:
        with db() as c:
            if c.execute('SELECT 1 FROM works WHERE id=?', (key_id,)).fetchone():
                return jsonify(error='章节已在图库中'), 409
        if key_id in active:
            return jsonify(ok=True)
        if active:
            return jsonify(error='已有下载任务，请等待完成'), 409
        active.add(key_id)
        jobs[key_id] = {'status': 'saving', 'done': 0, 'total': 0}
    threading.Thread(target=save_md_chapter, args=(chapter_id,), daemon=True).start()
    return jsonify(ok=True), 202


@app.post('/api/mangadex/import-manga/<manga_id>')
def md_import_manga(manga_id):
    md.valid_id(manga_id)
    lang = (request.get_json(silent=True) or {}).get('lang', 'zh')
    if lang == 'zh-hans':
        lang = 'zh'
    if lang not in ('zh', 'zh-hk', 'en', 'ja', 'ko', 'all'):
        raise ValueError('语言无效')
    batch_id = 'mdbatch' + manga_id
    with lock:
        if batch_id in active:
            return jsonify(id=batch_id), 202
        if active:
            return jsonify(error='已有下载任务，请等待完成'), 409
        active.add(batch_id)
        jobs[batch_id] = {'status': 'saving', 'done': 0, 'total': 0}

    def run():
        try:
            chapters = []
            for offset in range(0, 1001, 100):
                params = [
                    ('limit', 100),
                    ('offset', offset),
                    ('order[chapter]', 'asc'),
                    ('includes[]', 'scanlation_group'),
                ]
                if lang != 'all':
                    params.append(('translatedLanguage[]', lang))
                result = md.call('/manga/' + manga_id + '/feed', params)
                if result.get('total', 0) > 1000:
                    raise ValueError('章节超过 1000，请逐章下载或缩小语言范围')
                for chapter in result.get('data', []):
                    a = chapter.get('attributes') or {}
                    if a.get('pages') and not a.get('externalUrl') and md.allowed_chapter(chapter):
                        chapters.append(chapter['id'])
                if offset + 100 >= result.get('total', 0):
                    break
            chapters = list(dict.fromkeys(chapters))
            with db() as c:
                existing = {row[0] for row in c.execute('SELECT id FROM works')}
            chapters = [id for id in chapters if 'md' + id not in existing]
            total = len(chapters)
            failed = 0
            jobs[batch_id] = {'status': 'saving', 'done': 0, 'total': total}
            for i, id in enumerate(chapters):
                save_md_chapter(id)
                if jobs.get('md' + id, {}).get('status') != 'done':
                    failed += 1
                jobs[batch_id] = {'status': 'saving', 'done': i + 1, 'total': total}
            jobs[batch_id] = {
                'status': 'error' if failed else 'done',
                'done': total,
                'total': total,
                'error': f'{failed} 章下载失败，其余已保存' if failed else '',
            }
        except Exception as e:
            jobs[batch_id] = {
                'status': 'error',
                'error': str(e) if isinstance(e, ValueError) else '批量下载失败，请重试',
            }
        finally:
            with lock:
                active.discard(batch_id)

    threading.Thread(target=run, daemon=True).start()
    return jsonify(id=batch_id), 202


from booru import register as register_booru

register_booru(app)
import booru as br


def save_booru_post(site, pid):
    key_id = site + pid
    try:
        item = br.get_post(site, pid)
        jobs[key_id] = {'status': 'saving', 'done': 0, 'total': 1}
        data, mime = br.fetch_image_bytes(site, pid, kind='file')
        d = root / key_id
        d.mkdir(mode=0o700, exist_ok=True)
        (d / '0').write_bytes(seal_image(data, key_id, 0))
        meta = {
            'id': key_id,
            'source': site,
            'title': item['title'],
            'author': item['author'],
            'tags': item['tags'],
            'pages': 1,
            'mime': [mime],
            'r18': item.get('r18', False),
            'tagsUpdated': time.time(),
            'url': item['url'],
        }
        with db() as c:
            c.execute(
                'INSERT OR REPLACE INTO works VALUES (?,?)',
                (key_id, seal(json.dumps(meta, ensure_ascii=False).encode())),
            )
        jobs[key_id] = {'status': 'done', 'done': 1, 'total': 1}
    except Exception as e:
        jobs[key_id] = {
            'status': 'error',
            'error': str(e) if isinstance(e, ValueError) else '下载失败，请重试',
        }
    finally:
        with lock:
            active.discard(key_id)


@app.post('/api/booru/<site>/import/<pid>')
def booru_import(site, pid):
    br.valid_site(site)
    pid = br.valid_id(pid)
    key_id = site + pid
    if br.get_post(site, pid).get('r18') and request.args.get('r18') != '1':
        raise ValueError('R18 内容已隐藏')
    with lock:
        with db() as c:
            if c.execute('SELECT 1 FROM works WHERE id=?', (key_id,)).fetchone():
                return jsonify(error='作品已在图库中'), 409
        if key_id in active:
            return jsonify(ok=True)
        if active:
            return jsonify(error='已有下载任务，请等待完成'), 409
        active.add(key_id)
        jobs[key_id] = {'status': 'saving', 'done': 0, 'total': 1}
    threading.Thread(target=save_booru_post, args=(site, pid), daemon=True).start()
    return jsonify(ok=True), 202


from home_sources import register as register_home_sources

register_home_sources(app)


@app.post('/api/reading-progress/<id>')
def reading_progress(id):
    if not (
        re.fullmatch(r'(?:jm|yyc|fav-art-|danbooru|yandere|safebooru)?[0-9]{1,15}', id)
        or re.fullmatch('md' + md.UUID, id)
        or re.fullmatch(r'bao[0-9a-f]{32}', id)
        or re.fullmatch(r'dongc[0-9]{1,12}', id)
        or re.fullmatch(r'dm5c[0-9]{1,12}', id)
        or re.fullmatch(r'komiic[0-9]{1,12}', id)
        or re.fullmatch(r'lz[0-9]{10,18}', id)
    ):
        raise ValueError('作品 ID 无效')
    data = request.get_json(silent=True) or {}
    try:
        page = int(data.get('page', 0))
    except (ValueError, TypeError):
        raise ValueError('页码无效')
    with db() as c:
        if id.startswith('fav-art-'):
            row = c.execute(
                "SELECT metadata FROM favorites WHERE kind='art' AND id=?", (id[8:],)
            ).fetchone()
        else:
            row = c.execute('SELECT metadata FROM works WHERE id=?', (id,)).fetchone()
        if not row:
            return jsonify(error='作品不存在'), 404
        meta = json.loads(unseal(row[0]))
        limit = 10000 if id.startswith('fav-art-') else int(meta.get('pages', 0))
        if not 0 <= page < limit:
            raise ValueError('页码无效')
        now = time.time()
        blob = seal(json.dumps({'page': page}).encode())
        c.execute('INSERT OR REPLACE INTO reading_progress VALUES (?,?,?)', (id, blob, now))
    return jsonify(ok=True, updated=now)


@app.route('/api/reading-pace', methods=['GET', 'POST'])
def reading_pace():
    if request.method == 'GET':
        with db() as c:
            row = c.execute('SELECT metadata FROM reading_pace WHERE id=1').fetchone()
        return jsonify(samples=json.loads(unseal(row[0])) if row else [])
    data = request.get_json(silent=True) or {}
    incoming = data.get('samples', [])
    if not isinstance(incoming, list) or len(incoming) > 20:
        raise ValueError('阅读速度数据无效')
    samples = []
    for item in incoming:
        if not isinstance(item, dict):
            raise ValueError('阅读速度数据无效')
        id = str(item.get('id', ''))
        try:
            seconds = float(item.get('seconds', 0))
        except (ValueError, TypeError):
            raise ValueError('阅读速度数据无效')
        if not re.fullmatch(r'[a-f0-9]{32}', id) or not 1.5 <= seconds <= 180:
            raise ValueError('阅读速度数据无效')
        samples.append({'id': id, 'seconds': round(seconds, 2)})
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = c.execute('SELECT metadata FROM reading_pace WHERE id=1').fetchone()
        previous = json.loads(unseal(row[0])) if row else []
        seen = {s['id'] for s in previous}
        for sample in samples:
            if sample['id'] not in seen:
                previous.append(sample)
                seen.add(sample['id'])
        previous = previous[-120:]
        c.execute(
            'INSERT OR REPLACE INTO reading_pace VALUES (1,?)', (seal(json.dumps(previous).encode()),)
        )
    return jsonify(ok=True)


import yymanhua as yy

yy.register(app)


def save_yy_chapter(cid, mid):
    key_id = 'yyc' + cid
    temp = root / ('.pending-' + key_id)
    try:
        ch = yy.chapter(cid)
        if ch['mid'] != mid:
            raise ValueError('章节不属于该作品')
        work = yy.detail(mid)
        total = ch['pages']
        if shutil.disk_usage(root).free < 2 * 1024**3:
            raise ValueError('服务器空间不足 2 GB')
        if temp.exists():
            shutil.rmtree(temp)
        temp.mkdir(mode=0o700)
        meta = {
            'id': key_id,
            'source': 'yymanhua',
            'workId': mid,
            'chapterId': cid,
            'title': work['title'] + ' · ' + ch['title'],
            'author': work['author'],
            'tags': work['tags'],
            'tagsUpdated': time.time(),
            'pages': total,
            'mime': [],
        }
        for i in range(total):
            if shutil.disk_usage(root).free < 2 * 1024**3:
                raise ValueError('服务器空间不足 2 GB')
            data, mime = yy.image(cid, i)
            (temp / str(i)).write_bytes(seal_image(data, key_id, i))
            meta['mime'].append(mime)
            jobs[key_id] = {'status': 'saving', 'done': i + 1, 'total': total}
        dest = root / key_id
        if dest.exists():
            raise ValueError('章节已存在')
        temp.rename(dest)
        with db() as c:
            c.execute(
                'INSERT INTO works VALUES (?,?)',
                (key_id, seal(json.dumps(meta, ensure_ascii=False).encode())),
            )
        jobs[key_id] = {'status': 'done', 'done': total, 'total': total}
    except Exception as e:
        if temp.exists():
            shutil.rmtree(temp)
        jobs[key_id] = {
            'status': 'error',
            'error': str(e) if isinstance(e, ValueError) else '下载失败，请稍后重试',
        }
    finally:
        with lock:
            active.discard(key_id)


@app.post('/api/yy/import/<cid>')
def import_yy(cid):
    cid = yy.ident(cid)
    mid = yy.ident((request.get_json(silent=True) or {}).get('mid', ''))
    key_id = 'yyc' + cid
    with lock:
        with db() as c:
            if c.execute('SELECT 1 FROM works WHERE id=?', (key_id,)).fetchone():
                return jsonify(error='章节已在图库中'), 409
        if key_id in active:
            return jsonify(ok=True)
        if active:
            return jsonify(error='已有下载任务，请等待完成'), 409
        active.add(key_id)
        jobs[key_id] = {'status': 'saving', 'done': 0, 'total': 0}
    threading.Thread(target=save_yy_chapter, args=(cid, mid), daemon=True).start()
    return jsonify(ok=True), 202


@app.post('/api/yy/import-work/<mid>')
def import_yy_work(mid):
    mid = yy.ident(mid)
    batch = 'yybatch' + mid
    with lock:
        if batch in active:
            return jsonify(id=batch), 202
        if active:
            return jsonify(error='已有下载任务，请等待完成'), 409
        active.add(batch)
        jobs[batch] = {'status': 'saving', 'done': 0, 'total': 0}

    def run():
        try:
            chapters = yy.detail(mid)['chapters']
            if len(chapters) > 1000:
                raise ValueError('超过 1000 章，请逐章下载')
            with db() as c:
                existing = {r[0] for r in c.execute('SELECT id FROM works')}
            chapters = [c['id'] for c in chapters if 'yyc' + c['id'] not in existing]
            failed = 0
            total = len(chapters)
            for i, cid in enumerate(chapters):
                save_yy_chapter(cid, mid)
                if jobs.get('yyc' + cid, {}).get('status') != 'done':
                    failed += 1
                jobs[batch] = {'status': 'saving', 'done': i + 1, 'total': total}
            jobs[batch] = {
                'status': 'error' if failed else 'done',
                'done': total,
                'total': total,
                'error': f'{failed} 章下载失败，其余已保存' if failed else '',
            }
        except Exception as e:
            jobs[batch] = {'status': 'error', 'error': str(e) if isinstance(e, ValueError) else '下载失败'}
        finally:
            with lock:
                active.discard(batch)

    threading.Thread(target=run, daemon=True).start()
    return jsonify(id=batch), 202


# Cross-source bookmarks retain source references without downloading images.
FAVORITE_SOURCES = (
    'lezhin',
    'komiic',
    'jm',
    'pixiv',
    'mangadex',
    'baozimh',
    'dongman',
    'dm5',
    'yymanhua',
    'danbooru',
    'yandere',
    'safebooru',
)


# Favorites and render tickets
def favorite_identity(source, id):
    if source not in FAVORITE_SOURCES:
        raise ValueError('收藏来源无效')
    pattern = (
        r'[0-9]{10,18}'
        if source == 'lezhin'
        else (
            dm5.SLUG
            if source == 'dm5'
            else bao.SLUG if source == 'baozimh' else md.UUID if source == 'mangadex' else r'[0-9]{1,15}'
        )
    )
    if not re.fullmatch(pattern, id or ''):
        raise ValueError('作品 ID 无效')
    return source, id


def favorite_thumb(source, id, url):
    if source == 'lezhin':
        return '/api/lezhin/cover/' + id
    if source == 'komiic':
        return '/api/komiic/cover/' + id
    if source == 'jm':
        return '/api/jm-cover/' + id
    if source in ('danbooru', 'yandere', 'safebooru'):
        return '/api/booru/' + source + '/image/' + id + '?kind=preview'
    if source == 'pixiv':
        return url if re.fullmatch(r'/api/pixiv-media/[A-Za-z0-9_-]+', url or '') else ''
    if source == 'mangadex':
        return (
            url
            if re.fullmatch(r'/api/mangadex/cover/' + re.escape(id) + r'/[A-Za-z0-9_.-]+', url or '')
            else ''
        )
    if source == 'dm5':
        prefix = '/api/dm5/cover/'
        path = url.removeprefix(prefix)
        return dm5.cover_path('https://' + path) if url.startswith(prefix) else ''
    if source == 'dongman':
        return (
            url
            if re.fullmatch(
                r'/api/dong/cover/uploads/manhua/(?:cover|[0-9]{4}/[0-9]{2}/[0-9]{2})/[A-Za-z0-9_-]+\.(?:jpg|jpeg|png|webp)',
                url or '',
            )
            else ''
        )
    if source == 'baozimh':
        return (
            url
            if re.fullmatch(r'/api/bao/cover/baozimhapp/cover/[A-Za-z0-9_-]+\.(?:jpg|png|webp)', url or '')
            else ''
        )
    if source == 'yymanhua':
        return url if re.fullmatch(r'/api/yy/cover/[0-9]+/[0-9]+/[A-Za-z0-9_.-]+', url or '') else ''
    return ''


with db() as c:
    c.execute(
        'CREATE TABLE IF NOT EXISTS work_favorites (source TEXT, id TEXT, metadata BLOB NOT NULL, updated REAL NOT NULL, PRIMARY KEY(source,id))'
    )


@app.route('/api/work-favorites', methods=['GET'])
def work_favorites_list():
    with db() as c:
        rows = c.execute('SELECT metadata,updated FROM work_favorites ORDER BY updated DESC').fetchall()
        pix = c.execute("SELECT metadata FROM favorites WHERE kind='art' ORDER BY rowid DESC").fetchall()
    items = [dict(json.loads(unseal(blob)), updated=updated) for blob, updated in rows]
    seen = {(x['source'], x['id']) for x in items}
    for (blob,) in pix:
        x = json.loads(unseal(blob))
        if ('pixiv', x['id']) in seen:
            continue
        x.update(source='pixiv', thumb=media_url(x.get('thumb')))
        items.append(x)
    from render_policy import ticket
    from render_book import favorite_books

    rendered = favorite_books()
    for item in items:
        item['color_book_id'] = rendered.get((item.get('source'), str(item.get('id'))))
        item['render_ticket'] = ticket(app, item)
    return jsonify(items=items)


@app.route('/api/work-favorites/<source>/<id>', methods=['POST', 'DELETE'])
def work_favorite(source, id):
    favorite_identity(source, id)
    if request.method == 'DELETE':
        with db() as c:
            c.execute('DELETE FROM work_favorites WHERE source=? AND id=?', (source, id))
            if source == 'pixiv':
                c.execute("DELETE FROM favorites WHERE kind='art' AND id=?", (id,))
                c.execute('DELETE FROM reading_progress WHERE id=?', ('fav-art-' + id,))
        return jsonify(ok=True)
    data = request.get_json(silent=True) or {}
    item = {
        'source': source,
        'id': id,
        'title': str(data.get('title') or '未命名')[:300],
        'author': str(data.get('author') or '')[:150],
        'thumb': favorite_thumb(source, id, str(data.get('thumb') or '')[:2000]),
        'tags': source_tags(data.get('tags') or []),
        'r18': bool(data.get('r18')),
        'xRestrict': int(bool(data.get('xRestrict') or data.get('x_restrict'))),
        'contentRating': str(data.get('contentRating') or '')[:30],
        'pages': max(1, min(10000, int(data.get('pages') or 1))),
    }
    now = time.time()
    with db() as c:
        if source == 'pixiv':
            pix = dict(item, kind='art')
            c.execute(
                'INSERT OR REPLACE INTO favorites VALUES (?,?,?)',
                ('art', id, seal(json.dumps(pix, ensure_ascii=False).encode())),
            )
        c.execute(
            'INSERT OR REPLACE INTO work_favorites VALUES (?,?,?,?)',
            (source, id, seal(json.dumps(item, ensure_ascii=False).encode()), now),
        )
    return jsonify(ok=True, item=dict(item, updated=now))


# Chapter imports and Baozi verification
import baozimh as bao


@app.get('/api/bao/search')
def bao_search():
    q = request.args.get('q', '').strip()
    return jsonify(items=bao.search(q) if q else [], more=False)


@app.get('/api/bao/home')
def bao_home():
    return jsonify(items=bao.home(), more=False)


@app.get('/api/bao/work/<slug>')
def bao_work(slug):
    return jsonify(bao.detail(slug))


@app.get('/api/bao/chapter/<slug>/<cid>')
def bao_chapter(slug, cid):
    return jsonify(pages=len(bao.chapter(slug, cid)))


@app.get('/api/bao/page/<slug>/<cid>/<int:page>')
def bao_page(slug, cid, page):
    urls = bao.chapter(slug, cid)
    if page >= len(urls):
        raise ValueError('页码无效')
    data, mime = bao.get_image(urls[page])
    return Response(data, mimetype=mime, headers={'Cache-Control': 'private, no-store'})


@app.get('/api/bao/cover/<path:path>')
def bao_cover(path):
    url = 'https://s.baozicdn.com/' + path
    if not bao.cover_url(url):
        raise ValueError('封面地址无效')
    data, mime = bao.get_image(url)
    return Response(data, mimetype=mime, headers={'Cache-Control': 'private, max-age=300'})


def bao_storage_id(slug, cid):
    return 'bao' + hashlib.sha256((bao.ident(slug) + '/' + bao.chapter_id(cid)).encode()).hexdigest()[:32]


def _reserve_chapter_download(key_id):
    with lock:
        with db() as c:
            if c.execute('SELECT 1 FROM works WHERE id=?', (key_id,)).fetchone():
                return jsonify(error='章节已在图库中'), 409
        if key_id in active:
            return jsonify(id=key_id), 202
        if active:
            return jsonify(error='已有下载任务，请等待完成'), 409
        active.add(key_id)
        jobs[key_id] = {'status': 'saving', 'done': 0, 'total': 0}


def _store_chapter_pages(key_id, pending_dir, metadata, urls, fetch_page):
    for page_index, url in enumerate(urls):
        if shutil.disk_usage(root).free < 2 * 1024**3:
            raise ValueError('服务器空间不足 2 GB')
        image_bytes, mime = fetch_page(url)
        (pending_dir / str(page_index)).write_bytes(seal_image(image_bytes, key_id, page_index))
        metadata['mime'].append(mime)
        jobs[key_id] = {'status': 'saving', 'done': page_index + 1, 'total': len(urls)}
    destination = root / key_id
    if destination.exists():
        raise ValueError('章节已存在')
    pending_dir.rename(destination)
    with db() as c:
        c.execute(
            'INSERT INTO works VALUES (?,?)',
            (key_id, seal(json.dumps(metadata, ensure_ascii=False).encode())),
        )
    jobs[key_id] = {'status': 'done', 'done': len(urls), 'total': len(urls)}


def save_bao_chapter(slug, cid):
    key_id = bao_storage_id(slug, cid)
    temp = root / ('.pending-' + key_id)
    try:
        work = bao.detail(slug)
        chapter = next((c for c in work['chapters'] if c['id'] == cid), None)
        if not chapter:
            raise ValueError('章节不属于该作品')
        urls = bao.chapter(chapter['slug'], cid)
        if shutil.disk_usage(root).free < 2 * 1024**3:
            raise ValueError('服务器空间不足 2 GB')
        if temp.exists():
            shutil.rmtree(temp)
        temp.mkdir(mode=0o700)
        meta = {
            'id': key_id,
            'source': 'baozimh',
            'workId': slug,
            'chapterId': cid,
            'title': work['title'] + ' · ' + chapter['title'],
            'workTitle': work['title'],
            'author': work['author'],
            'tags': work['tags'],
            'pages': len(urls),
            'mime': [],
        }
        _store_chapter_pages(key_id, temp, meta, urls, lambda url: bao.get_image(url))
    except Exception as e:
        if temp.exists():
            shutil.rmtree(temp)
        jobs[key_id] = {'status': 'error', 'error': str(e) if isinstance(e, ValueError) else '下载失败'}
    finally:
        with lock:
            active.discard(key_id)


@app.post('/api/bao/import/<slug>/<cid>')
def bao_import(slug, cid):
    key_id = bao_storage_id(slug, cid)
    rejection = _reserve_chapter_download(key_id)
    if rejection is not None:
        return rejection
    threading.Thread(target=save_bao_chapter, args=(slug, cid), daemon=True).start()
    return jsonify(id=key_id), 202


# Require three independent confirmations over at least 24 hours. Failed or
# ambiguous checks never count. Only Baozi records can be removed.
with db() as c:
    c.execute(
        'CREATE TABLE IF NOT EXISTS bao_scan (slug TEXT PRIMARY KEY, misses INTEGER NOT NULL, first_missing REAL NOT NULL, last_check REAL NOT NULL, status TEXT NOT NULL)'
    )
bao_scan_lock = threading.Lock()
bao_scan_state = {'running': False, 'lastRun': 0, 'checked': 0, 'removed': 0, 'unknown': 0}


def bao_scan():
    if not bao_scan_lock.acquire(blocking=False):
        return
    bao_scan_state.update(running=True, checked=0, removed=0, unknown=0)
    try:
        with db() as c:
            favorites = c.execute(
                "SELECT id,metadata FROM work_favorites WHERE source='baozimh'"
            ).fetchall()
            rows = c.execute('SELECT id,metadata FROM works').fetchall()
        titles = {}
        for slug, blob in favorites:
            titles[slug] = json.loads(unseal(blob)).get('title', '')
        for key_id, blob in rows:
            item = json.loads(unseal(blob))
            if item.get('source') == 'baozimh' and item.get('workId'):
                titles.setdefault(item['workId'], item.get('workTitle', ''))
        for slug, title in titles.items():
            now = time.time()
            with db() as c:
                previous = c.execute(
                    'SELECT misses,first_missing,last_check FROM bao_scan WHERE slug=?', (slug,)
                ).fetchone()
            if previous and now - previous[2] < 12 * 3600:
                continue
            try:
                status = bao.check(slug, title)
            except (ValueError, requests.RequestException):
                status = 'unknown'
            bao_scan_state['checked'] += 1
            if status == 'unknown':
                bao_scan_state['unknown'] += 1
                continue
            if status == 'present':
                with db() as c:
                    c.execute('DELETE FROM bao_scan WHERE slug=?', (slug,))
                continue
            misses = (previous[0] + 1) if previous else 1
            first = previous[1] if previous else now
            with db() as c:
                c.execute(
                    'INSERT OR REPLACE INTO bao_scan VALUES (?,?,?,?,?)',
                    (slug, misses, first, now, 'absent'),
                )
            if misses < 3 or now - first < 24 * 3600:
                continue
            # Serialize against new downloads and recheck the upstream immediately.
            with lock:
                if active:
                    continue
                try:
                    confirmed = bao.check(slug, title) == 'absent'
                except (ValueError, requests.RequestException):
                    confirmed = False
                if not confirmed:
                    continue
                with db() as c:
                    current = c.execute('SELECT id,metadata FROM works').fetchall()
                    ids = [
                        kid
                        for kid, blob in current
                        if (lambda m: m.get('source') == 'baozimh' and m.get('workId') == slug)(
                            json.loads(unseal(blob))
                        )
                    ]
                    for kid in ids:
                        if re.fullmatch(r'bao[0-9a-f]{32}', kid):
                            folder = root / kid
                            if folder.exists():
                                shutil.rmtree(folder)
                        c.execute('DELETE FROM works WHERE id=?', (kid,))
                        c.execute('DELETE FROM reading_progress WHERE id=?', (kid,))
                    c.execute("DELETE FROM work_favorites WHERE source='baozimh' AND id=?", (slug,))
                    c.execute('DELETE FROM bao_scan WHERE slug=?', (slug,))
                bao_scan_state['removed'] += 1
    finally:
        bao_scan_state.update(running=False, lastRun=time.time())
        bao_scan_lock.release()


from task_locks import exclusive_task, start_singleton

bao_scan = exclusive_task('bao-scan-run')(bao_scan)


@app.get('/api/bao/scan')
def bao_scan_status():
    return jsonify(bao_scan_state)


@app.post('/api/bao/scan')
def bao_scan_start():
    threading.Thread(target=bao_scan, daemon=True).start()
    return jsonify(ok=True), 202


def bao_scan_loop():
    time.sleep(60)
    while True:
        try:
            bao_scan()
        except Exception:
            app.logger.exception('Baozi scan failed')
        time.sleep(3600)


start_singleton('bao-scan-scheduler', bao_scan_loop)

import dongman as dong


@app.get('/api/dong/search')
def dong_search():
    q = request.args.get('q', '').strip()
    try:
        page = max(1, min(100, int(request.args.get('page', 1))))
    except ValueError:
        raise ValueError('页码无效')
    items, more = dong.search(q, page) if q else ([], False)
    return jsonify(items=items, more=more)


@app.get('/api/dong/home')
def dong_home():
    return jsonify(items=dong.home(), more=False)


@app.get('/api/dong/work/<id>')
def dong_work(id):
    return jsonify(dong.detail(id))


@app.get('/api/dong/chapter/<mid>/<cid>')
def dong_chapter(mid, cid):
    return jsonify(pages=len(dong.chapter(mid, cid)))


@app.get('/api/dong/page/<mid>/<cid>/<int:page>')
def dong_page(mid, cid, page):
    urls = dong.chapter(mid, cid)
    if page >= len(urls):
        raise ValueError('页码无效')
    data, mime = dong.image(urls[page], 'page')
    return Response(data, mimetype=mime, headers={'Cache-Control': 'private, no-store'})


@app.get('/api/dong/cover/<path:path>')
def dong_cover(path):
    data, mime = dong.image('/' + path, 'cover')
    return Response(data, mimetype=mime, headers={'Cache-Control': 'private, max-age=300'})


def save_dong_chapter(mid, cid):
    key_id = 'dongc' + cid
    temp = root / ('.pending-' + key_id)
    try:
        work = dong.detail(mid)
        chapter = next((c for c in work['chapters'] if c['id'] == cid), None)
        if not chapter:
            raise ValueError('章节不属于该作品')
        urls = dong.chapter(mid, cid)
        if shutil.disk_usage(root).free < 2 * 1024**3:
            raise ValueError('服务器空间不足 2 GB')
        if temp.exists():
            shutil.rmtree(temp)
        temp.mkdir(mode=0o700)
        meta = {
            'id': key_id,
            'source': 'dongman',
            'workId': mid,
            'chapterId': cid,
            'title': work['title'] + ' · ' + chapter['title'],
            'author': work['author'],
            'tags': work['tags'],
            'pages': len(urls),
            'mime': [],
        }
        _store_chapter_pages(key_id, temp, meta, urls, lambda path: dong.image(path, 'page'))
    except Exception as e:
        if temp.exists():
            shutil.rmtree(temp)
        jobs[key_id] = {'status': 'error', 'error': str(e) if isinstance(e, ValueError) else '下载失败'}
    finally:
        with lock:
            active.discard(key_id)


@app.post('/api/dong/import/<mid>/<cid>')
def dong_import(mid, cid):
    mid = dong.ident(mid)
    cid = dong.ident(cid)
    key_id = 'dongc' + cid
    rejection = _reserve_chapter_download(key_id)
    if rejection is not None:
        return rejection
    threading.Thread(target=save_dong_chapter, args=(mid, cid), daemon=True).start()
    return jsonify(id=key_id), 202


import dm5


@app.get('/api/dm5/search')
def dm5_search():
    q = request.args.get('q', '').strip()
    page = max(1, min(100, int(request.args.get('page', 1))))
    items, more = dm5.search(q, page) if q else ([], False)
    return jsonify(items=items, more=more)


@app.get('/api/dm5/home')
def dm5_home():
    return jsonify(items=dm5.home(), more=False)


@app.get('/api/dm5/work/<slug>')
def dm5_work(slug):
    return jsonify(dm5.detail(slug))


@app.get('/api/dm5/chapter/<slug>/<cid>')
def dm5_chapter(slug, cid):
    return jsonify(pages=len(dm5.chapter(slug, cid)))


@app.get('/api/dm5/page/<slug>/<cid>/<int:page>')
def dm5_page(slug, cid, page):
    urls = dm5.chapter(slug, cid)
    if page >= len(urls):
        raise ValueError('页码无效')
    data, mime = dm5.image(urls[page], dm5.BASE + '/m' + cid + '/')
    return Response(data, mimetype=mime, headers={'Cache-Control': 'private, no-store'})


@app.get('/api/dm5/cover/<path:path>')
def dm5_cover(path):
    url = 'https://' + path
    if dm5.cover_path(url) != '/api/dm5/cover/' + path:
        raise ValueError('封面地址无效')
    data, mime = dm5.image(url)
    return Response(data, mimetype=mime, headers={'Cache-Control': 'private, max-age=300'})


def save_dm5_chapter(mid, cid):
    key_id = 'dm5c' + cid
    temp = root / ('.pending-' + key_id)
    try:
        work = dm5.detail(mid)
        chapter = next((c for c in work['chapters'] if c['id'] == cid), None)
        if not chapter:
            raise ValueError('章节不属于该作品')
        urls = dm5.chapter(mid, cid)
        if shutil.disk_usage(root).free < 2 * 1024**3:
            raise ValueError('服务器空间不足 2 GB')
        if temp.exists():
            shutil.rmtree(temp)
        temp.mkdir(mode=0o700)
        meta = {
            'id': key_id,
            'source': 'dm5',
            'workId': mid,
            'chapterId': cid,
            'title': work['title'] + ' · ' + chapter['title'],
            'author': work['author'],
            'tags': work['tags'],
            'pages': len(urls),
            'mime': [],
        }
        _store_chapter_pages(
            key_id, temp, meta, urls, lambda path: dm5.image(path, dm5.BASE + '/m' + cid + '/')
        )
    except Exception as e:
        if temp.exists():
            shutil.rmtree(temp)
        jobs[key_id] = {'status': 'error', 'error': str(e) if isinstance(e, ValueError) else '下载失败'}
    finally:
        with lock:
            active.discard(key_id)


@app.post('/api/dm5/import/<mid>/<cid>')
def dm5_import(mid, cid):
    mid = dm5.ident(mid)
    cid = dm5.cid(cid)
    key_id = 'dm5c' + cid
    rejection = _reserve_chapter_download(key_id)
    if rejection is not None:
        return rejection
    threading.Thread(target=save_dm5_chapter, args=(mid, cid), daemon=True).start()
    return jsonify(id=key_id), 202


# Extension registration. Keep imports interleaved with register calls.
from translator import register as register_translator

register_translator(app)

from ai_gateway import register as register_ai_gateway

register_ai_gateway(app)

import komiic

komiic.register(app, root, db, seal, seal_image, jobs, active, lock, shutil, json)

from summary import register as register_summary

register_summary(app)

import lezhin

lezhin.register(app)

import lezhin_viewer

lezhin_viewer.register(app, root, db, seal, seal_image, jobs, active, lock, shutil, json)

# Account checks, usage receipts and render queue
from auth_admin import register as register_auth_admin

register_auth_admin(app, password_hash)
import usage_meter

usage_meter.register(app)

from colorizer import register as register_colorizer

register_colorizer(app)

from render_queue import register as register_render_queue

register_render_queue(app)
from render_book import register as register_render_book

register_render_book(app)

from home_snapshot import register as register_home_snapshot

register_home_snapshot(app, root, seal, unseal)

from source_registry import register as register_source_registry

register_source_registry(app)

from work_center import register as register_work_center

register_work_center(app)

from image_recognition import register as register_image_recognition

register_image_recognition(app)

# Discovery and recommendations
from vector_engine import register as register_vector_engine

register_vector_engine(app)

from dedup_engine import register as register_dedup_engine

register_dedup_engine(app)

from recommendation import register as register_recommendation

register_recommendation(app)

from rank_vector import register as register_rank_vector

register_rank_vector(app)

# R漫 feature extensions
from rman_link_intake import register as register_rman_link_intake

register_rman_link_intake(app, db, seal, unseal)
from rman_reading_tools import register as register_rman_reading_tools

register_rman_reading_tools(app, data_dir=root, db=db, unseal=unseal)
from rman_catalog_extras import register as register_rman_catalog_extras

register_rman_catalog_extras(app, db, seal, unseal)
from rman_notifications import register as register_rman_notifications

register_rman_notifications(app, root, seal, unseal)

from rank_catalogue import register as register_rank_catalogue

register_rank_catalogue(app)

from grok_search import register as register_grok_search

register_grok_search(app)

from reading_history import register as register_reading_history

register_reading_history(app)

# Cache hooks and content filtering
from perf_boost import register as register_perf_boost

register_perf_boost(app)

from r18_guard import register as register_r18_guard

register_r18_guard(app)

from copymanga import register as register_copymanga

register_copymanga(app)
