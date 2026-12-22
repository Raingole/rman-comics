import usage_meter
from chapter_sort import sort_chapters

"""Komiic GraphQL catalogue and authenticated image access."""
import os
import re
import threading
from functools import lru_cache
from time import time
from urllib.parse import urlsplit
import requests
from flask import jsonify, Response, request

BASE = 'https://komiic.com'
lock = threading.RLock()
session = requests.Session()
logged_at = 0
COVERS = {}
FIELDS = 'id title description status imageUrl authors { name } categories { name } warnings'


def register(app, root, db, seal, seal_image, jobs, active, job_lock, shutil, json):
    @app.get('/api/komiic/home')
    def komiic_home():
        return jsonify(items=home(), more=False)

    @app.get('/api/komiic/search')
    def komiic_search():
        q = request.args.get('q', '').strip()[:120]
        return jsonify(items=search(q) if q else [], more=False)

    @app.get('/api/komiic/work/<id>')
    def komiic_work(id):
        return jsonify(detail(id))

    @app.get('/api/komiic/chapter/<mid>/<cid>')
    def komiic_chapter(mid, cid):
        return jsonify(pages=len(pages(mid, cid)))

    @app.get('/api/komiic/page/<mid>/<cid>/<int:page>')
    def komiic_page(mid, cid, page):
        images = pages(mid, cid)
        if page >= len(images):
            raise ValueError('页码无效')
        data, mime = image(images[page], BASE + '/comic/' + mid + '/chapter/' + cid + '/images/all')
        return Response(data, mimetype=mime, headers={'Cache-Control': 'private, no-store'})

    @app.get('/api/komiic/cover/<id>')
    def komiic_cover(id):
        detail(id)
        url = COVERS.get(id, '')
        # Covers are fetched only from the public Komiic image host.
        if not url:
            raise ValueError('封面不可用')
        response = requests.get(url, timeout=15, allow_redirects=False)
        mime = response.headers.get('Content-Type', '').split(';')[0]
        if response.status_code != 200 or not mime.startswith('image/'):
            raise ValueError('封面不可用')
        return Response(response.content, mimetype=mime)

    @app.post('/api/komiic/import/<mid>/<cid>')
    def komiic_import(mid, cid):
        mid, cid = ident(mid), ident(cid)
        key = 'komiic' + cid
        with job_lock:
            with db() as connection:
                if connection.execute('SELECT 1 FROM works WHERE id=?', (key,)).fetchone():
                    return jsonify(error='章节已在图库中'), 409
            if key in active:
                return jsonify(id=key), 202
            if active:
                return jsonify(error='已有下载任务'), 409
            active.add(key)
            jobs[key] = {'status': 'saving', 'done': 0, 'total': 0}
        owner = usage_meter.actor()

        def save():
            temp = root / ('.pending-' + key)
            try:
                work = detail(mid)
                chapter = next(c for c in work['chapters'] if c['id'] == cid)
                images = pages(mid, cid)
                if not images:
                    raise ValueError('章节暂无图片')
                if temp.exists():
                    shutil.rmtree(temp)
                temp.mkdir(mode=0o700)
                metadata = {
                    'id': key,
                    'source': 'komiic',
                    'workId': mid,
                    'chapterId': cid,
                    'title': work['title'] + ' · ' + chapter['title'],
                    'author': work['author'],
                    'tags': work['tags'],
                    'pages': len(images),
                    'mime': [],
                }
                for index, kid in enumerate(images):
                    if shutil.disk_usage(root).free < 2 * 1024**3:
                        raise ValueError('服务器空间不足')
                    data, mime = image(
                        kid, BASE + '/comic/' + mid + '/chapter/' + cid + '/images/all', owner
                    )
                    (temp / str(index)).write_bytes(seal_image(data, key, index))
                    metadata['mime'].append(mime)
                    jobs[key] = {'status': 'saving', 'done': index + 1, 'total': len(images)}
                temp.rename(root / key)
                with db() as connection:
                    connection.execute(
                        'INSERT INTO works VALUES (?,?)',
                        (key, seal(json.dumps(metadata, ensure_ascii=False).encode())),
                    )
                jobs[key] = {'status': 'done', 'done': len(images), 'total': len(images)}
            except Exception as error:
                if temp.exists():
                    shutil.rmtree(temp)
                jobs[key] = {
                    'status': 'error',
                    'error': str(error) if isinstance(error, ValueError) else '下载失败',
                }
            finally:
                with job_lock:
                    active.discard(key)

        threading.Thread(target=save, daemon=True).start()
        return jsonify(id=key), 202


def ident(value):
    if not re.fullmatch(r'[0-9]{1,12}', value):
        raise ValueError('Komiic ID 无效')
    return value


def login(force=False):
    global logged_at
    with lock:
        if not force and time() - logged_at < 1800:
            return
        email, password = os.getenv('KOMIIC_EMAIL'), os.getenv('KOMIIC_PASSWORD')
        if not email or not password:
            raise ValueError('尚未配置 Komiic 账号')
        response = session.post(
            BASE + '/api/login', json={'email': email, 'password': password}, timeout=15
        )
        if not response.ok or not session.cookies.get('komiic-access-token'):
            raise ValueError('Komiic 登录失败')
        logged_at = time()


def query(operation, document, variables):
    response = requests.post(
        BASE + '/api/query',
        json={'operationName': operation, 'query': document, 'variables': variables},
        timeout=20,
    )
    response.raise_for_status()
    result = response.json()
    if result.get('errors'):
        raise ValueError('Komiic 查询失败')
    return result['data']


def summary(item):
    return {
        'id': item['id'],
        'source': 'komiic',
        'title': item['title'],
        'author': '、'.join(a['name'] for a in item.get('authors') or []),
        'r18': any(
            any(t in str(w) for t in ('性描寫', '性描写', '性暗示', '色情', '成人', '18+'))
            for w in item.get('warnings') or []
        ),
        'tags': [c['name'] for c in item.get('categories') or []],
        'thumb': '/api/komiic/cover/' + item['id'],
    }


def search(q):
    data = query(
        'searchComicsAndAuthors',
        'query searchComicsAndAuthors($keyword:String!){searchComicsAndAuthors(keyword:$keyword){comics{'
        + FIELDS
        + '}}}',
        {'keyword': q},
    )
    return [summary(x) for x in data['searchComicsAndAuthors']['comics']]


def home():
    data = query(
        'hotComics',
        'query hotComics($pagination:Pagination!){comics:hotComics(pagination:$pagination){'
        + FIELDS
        + '}}',
        {'pagination': {'offset': 0, 'limit': 20, 'orderBy': 'MONTH_VIEWS', 'asc': False}},
    )
    return [summary(x) for x in data['comics']]


@lru_cache(maxsize=128)
def _detail(id, bucket):
    data = query(
        'mangaQuery',
        'query mangaQuery($comicId:ID!){comicById(comicId:$comicId){'
        + FIELDS
        + '} chaptersByComicId(comicId:$comicId){id serial type size dateCreated}}',
        {'comicId': id},
    )
    if not data.get('comicById'):
        raise ValueError('作品不存在')
    work = summary(data['comicById'])
    work['description'] = data['comicById'].get('description') or ''
    url = data['comicById'].get('imageUrl') or ''
    parts = urlsplit(url)
    if (
        parts.scheme == 'https'
        and parts.hostname == 'public.komiic.com'
        and re.fullmatch(r'/comics/[a-f0-9]+/cover\.(jpg|png|webp)', parts.path)
    ):
        COVERS[id] = url
    chapters = data.get('chaptersByComicId') or []
    chapters.sort(key=lambda c: (c.get('type') or '', float(c.get('serial') or 0)), reverse=False)
    work['chapters'] = sort_chapters(
        [
            {'id': c['id'], 'title': (str(c.get('type') or '') + ' ' + str(c.get('serial') or '')).strip()}
            for c in chapters
        ]
    )
    return work


def detail(id):
    return _detail(ident(id), int(time() // 300))


@lru_cache(maxsize=128)
def _pages(id, bucket):
    data = query(
        'imagesByChapterId',
        'query imagesByChapterId($chapterId:ID!){imagesByChapterId(chapterId:$chapterId){kid}}',
        {'chapterId': id},
    )
    return tuple(
        x['kid'] for x in data['imagesByChapterId'] if re.fullmatch(r'[A-Za-z0-9_-]{1,100}', x['kid'] or '')
    )


def pages(mid, cid):
    if not any(c['id'] == ident(cid) for c in detail(mid)['chapters']):
        raise ValueError('章节不属于该作品')
    return _pages(cid, int(time() // 300))


def _image_fetch(kid, referer, owner=None):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', kid):
        raise ValueError('图片 ID 无效')
    with lock:
        login()
        for attempt in range(2):
            document = (
                'query getImageTicket($kid:String!){getImageTicket(kid:$kid){url ticket kid expiresAt}}'
            )
            result = session.post(
                BASE + '/api/query',
                json={'operationName': 'getImageTicket', 'query': document, 'variables': {'kid': kid}},
                timeout=20,
            )
            result.raise_for_status()
            ticket = (result.json().get('data') or {}).get('getImageTicket')
            if not ticket or not ticket.get('ticket'):
                errs = result.json().get('errors') or []
                if any((e.get('extensions') or {}).get('code') == 'QUOTA_EXCEEDED' for e in errs):
                    usage_meter.record('quota_block', owner)
                    raise ValueError('Komiic 今日图片额度已用完（官方每日上限），次日自动恢复')
                raise ValueError('Komiic 图片票据不可用')
            usage_meter.record('ticket', owner)
            url = urlsplit(ticket['url'])
            if (
                url.scheme != 'https'
                or url.hostname != 'img.komiic.com'
                or url.username
                or url.password
                or url.port not in (None, 443)
            ):
                raise ValueError('图片地址无效')
            response = requests.get(
                ticket['url'],
                headers={'X-Image-Ticket': ticket['ticket']},
                timeout=20,
                allow_redirects=False,
            )
            if response.status_code != 403:
                break
            login(True)
    mime = response.headers.get('Content-Type', '').split(';')[0]
    if response.status_code != 200 or mime not in ('image/jpeg', 'image/png', 'image/webp', 'image/avif'):
        raise ValueError('Komiic 图片不可用，HTTP ' + str(response.status_code))
    return response.content, mime


_IMG_CACHE = {}
_IMG_CACHE_LOCK = threading.Lock()
IMG_TTL = 1800
IMG_MAX = 120


def image(kid, referer, owner=None):
    """Cached wrapper: one Komiic ticket serves reader, AI colorize, translate and render queue."""
    now = time()
    with _IMG_CACHE_LOCK:
        hit = _IMG_CACHE.get(kid)
        if hit and now - hit[0] < IMG_TTL:
            return hit[1], hit[2]
    data, mime = _image_fetch(kid, referer, owner)
    with _IMG_CACHE_LOCK:
        _IMG_CACHE[kid] = (now, data, mime)
        extra = len(_IMG_CACHE) - IMG_MAX
        if extra > 0:
            for old in sorted(_IMG_CACHE, key=lambda x: _IMG_CACHE[x][0])[:extra]:
                _IMG_CACHE.pop(old, None)
    return data, mime
