"""Authenticated Lezhin viewer. The publisher must grant each episode."""

import io
import os
import re
import threading
import time
from functools import lru_cache
from urllib.parse import urlencode
import requests
from flask import jsonify, Response
from PIL import Image
from lezhin import API, SITE, HEADERS, detail, ident

_guard = threading.RLock()
_session = requests.Session()
_token = ''
_token_time = 0


def register(app, root, db, seal, seal_image, jobs, active, job_lock, shutil, json):
    @app.get('/api/lezhin/chapter/<mid>/<cid>')
    def lezhin_chapter(mid, cid):
        return jsonify(pages=len(manifest(mid, cid)[0]))

    @app.get('/api/lezhin/page/<mid>/<cid>/<int:index>')
    def lezhin_page(mid, cid, index):
        data, mime = page_image(mid, cid, index)
        return Response(data, mimetype=mime, headers={'Cache-Control': 'private, no-store'})

    @app.post('/api/lezhin/import/<mid>/<cid>')
    def lezhin_import(mid, cid):
        paths, _, eid, _, _, _ = manifest(mid, cid)
        key = 'lz' + eid
        with job_lock:
            with db() as c:
                if c.execute('SELECT 1 FROM works WHERE id=?', (key,)).fetchone():
                    return jsonify(error='章节已在图库中'), 409
            if key in active:
                return jsonify(id=key), 202
            if active:
                return jsonify(error='已有下载任务'), 409
            active.add(key)
            jobs[key] = {'status': 'saving', 'done': 0, 'total': len(paths)}

        def save():
            temp = root / ('.pending-' + key)
            try:
                if temp.exists():
                    shutil.rmtree(temp)
                temp.mkdir(mode=0o700)
                w = detail(mid)
                ch = next(c for c in w['chapters'] if c['id'] == cid)
                meta = {
                    'id': key,
                    'source': 'lezhin',
                    'workId': mid,
                    'chapterId': cid,
                    'title': w['title'] + ' · ' + ch['title'],
                    'author': w['author'],
                    'pages': len(paths),
                    'mime': [],
                }
                for i in range(len(paths)):
                    if shutil.disk_usage(root).free < 2 * 1024**3:
                        raise ValueError('服务器空间不足')
                    data, mime = page_image(mid, cid, i)
                    (temp / str(i)).write_bytes(seal_image(data, key, i))
                    meta['mime'].append(mime)
                    jobs[key] = {'status': 'saving', 'done': i + 1, 'total': len(paths)}
                temp.rename(root / key)
                with db() as c:
                    c.execute(
                        'INSERT INTO works VALUES (?,?)',
                        (key, seal(json.dumps(meta, ensure_ascii=False).encode())),
                    )
                jobs[key] = {'status': 'done', 'done': len(paths), 'total': len(paths)}
            except Exception as e:
                if temp.exists():
                    shutil.rmtree(temp)
                jobs[key] = {
                    'status': 'error',
                    'error': str(e) if isinstance(e, ValueError) else '下载失败',
                }
            finally:
                with job_lock:
                    active.discard(key)

        threading.Thread(target=save, daemon=True).start()
        return jsonify(id=key), 202


def auth(force=False):
    global _token, _token_time, _session
    with _guard:
        if _token and not force and time.time() - _token_time < 900:
            return _token
        email = os.environ.get('LEZHIN_EMAIL')
        password = os.environ.get('LEZHIN_PASSWORD')
        if not email or not password:
            raise ValueError('尚未配置 Lezhin 账号')
        s = requests.Session()
        h = {'Origin': SITE, 'Referer': SITE + '/en/login', 'User-Agent': 'Mozilla/5.0'}
        r = s.post(
            SITE + '/api/authentication/login',
            json={
                'email': email,
                'password': password,
                'remember': True,
                'language': 'en',
                'provider': 'email',
            },
            headers=h,
            timeout=25,
        )
        if not r.ok:
            raise ValueError('Lezhin 登录失败')
        r = s.post(SITE + '/api/authentication/refresh-token', headers=h, timeout=25)
        if not r.ok:
            raise ValueError('Lezhin 会话刷新失败')
        token = (r.json().get('tokens') or {}).get('accessToken')
        if not token:
            raise ValueError('Lezhin 会话无效')
        _session = s
        _token = token
        _token_time = time.time()
        return token


def authorized(path, params=None):
    for attempt in range(2):
        h = dict(HEADERS, Authorization='Bearer ' + auth(bool(attempt)))
        r = requests.get(API + path, params=params, headers=h, timeout=25)
        if r.status_code == 401 and not attempt:
            continue
        if not r.ok:
            raise ValueError('Lezhin 请求失败，HTTP ' + str(r.status_code))
        j = r.json()
        if j.get('code') != 0:
            raise ValueError('账号无此章节权限或章节不可用')
        return j['data']
    raise ValueError('Lezhin 登录失效')


def episode_name(cid):
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}', cid) or cid in ('.', '..'):
        raise ValueError('章节名称无效')
    return cid


@lru_cache(maxsize=128)
def _manifest(mid, cid, bucket):
    w = detail(mid)
    alias = w['alias']
    episode_name(cid)
    if not any(c['id'] == cid for c in w['chapters']):
        raise ValueError('章节不属于该作品')
    permission = authorized(
        '/contents/v3/' + alias + '/episodes/' + cid, {'referrerViewType': 'DIRECT', 'objectType': 'comic'}
    )
    ep = permission.get('episode') or {}
    if str(permission.get('id')) != mid or not ep.get('id'):
        raise ValueError('章节权限验证失败')
    data = authorized('/v2/viewer/comics/' + alias + '/episodes/' + cid + '/metadata')
    media = data.get('media') or {}
    paths = [v.get('path', '') for v in (media.get('scrollView') or media.get('pageView') or [])]
    prefix = '/comics/' + mid + '/episodes/' + str(ep['id']) + '/contents/'
    if not paths or any(
        not p.startswith(prefix) or not re.fullmatch(r'/[A-Za-z0-9_/-]+', p) for p in paths
    ):
        raise ValueError('章节图片列表不可用')
    sig = authorized(
        '/v2/cloudfront/signed-url/generate',
        {
            'contentId': mid,
            'episodeId': str(ep['id']),
            'firstCheckType': ep.get('firstCheckType') or '',
            'q': 40,
            'purchased': str(bool(ep.get('isCollected'))).lower(),
        },
    )
    if not all(sig.get(k) for k in ('Policy', 'Signature', 'Key-Pair-Id')):
        raise ValueError('图片签名不可用')
    return (
        tuple(paths),
        dict(sig),
        str(ep['id']),
        bool(media.get('imageShuffle')),
        bool(ep.get('isCollected')),
        str(permission.get('updateAt') or ''),
    )


def manifest(mid, cid):
    return _manifest(ident(mid), episode_name(cid), int(time.time() // 120))


def restore_image(raw, seed):
    # Reassemble the tiles delivered by the publisher's authorized viewer.
    image = Image.open(io.BytesIO(raw))
    image.load()
    width, height = image.size
    tw, th = width // 5, height // 5
    if not tw or not th:
        raise ValueError('图片尺寸无效')
    order = list(range(25))
    x = int(seed)
    mask = (1 << 64) - 1
    for i in range(25):
        x ^= x >> 12
        x ^= (x << 25) & mask
        x ^= x >> 27
        x &= mask
        j = (x >> 32) % 25
        order[i], order[j] = order[j], order[i]
    out = image.copy()
    for dest, src in enumerate(order):
        sx, sy = (src % 5) * tw, (src // 5) * th
        out.paste(image.crop((sx, sy, sx + tw, sy + th)), ((dest % 5) * tw, (dest // 5) * th))
    buf = io.BytesIO()
    out.save(buf, 'WEBP', lossless=True)
    return buf.getvalue(), 'image/webp'


def page_image(mid, cid, index):
    paths, sig, eid, shuffle, purchased, updated = manifest(mid, cid)
    if index < 0 or index >= len(paths):
        raise ValueError('页码无效')
    params = {k: sig[k] for k in ('Policy', 'Signature', 'Key-Pair-Id')}
    params.update(purchased=str(purchased).lower(), q='40', updated=updated)
    r = requests.get(
        'https://rcdn.lezhin.com/v2' + paths[index] + '.webp',
        params=params,
        headers={'Referer': SITE + '/'},
        timeout=30,
        allow_redirects=False,
    )
    mime = r.headers.get('Content-Type', '').split(';')[0]
    if r.status_code != 200 or not mime.startswith('image/'):
        raise ValueError('图片访问失败，HTTP ' + str(r.status_code))
    return restore_image(r.content, eid) if shuffle else (r.content, mime)
