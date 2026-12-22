"""Only explicit favorite actions may create jobs. Only a quiet host may infer."""

import time, os, json
from pathlib import Path
from flask import session
from itsdangerous import URLSafeTimedSerializer, BadSignature

SUPPORTED = {'komiic', 'yymanhua', 'mangadex', 'dongman', 'dm5', 'baozimh'}


def signer(app):
    return URLSafeTimedSerializer(app.secret_key, salt='favorite-render-v2')


def ticket(app, item):
    if item.get('source') not in SUPPORTED:
        return ''
    return signer(app).dumps([session.get('csrf'), item['source'], str(item['id'])])


def favorite(app, body):
    import app as main

    try:
        token, source, wid = signer(app).loads(body.get('favorite_ticket') or '', max_age=86400)
    except (BadSignature, TypeError, ValueError):
        raise ValueError('请刷新收藏页后点击渲染')
    if not token or token != session.get('csrf') or source not in SUPPORTED:
        raise ValueError('请从当前账号的收藏页提交')
    with main.db() as db:
        row = db.execute(
            'SELECT metadata FROM work_favorites WHERE source=? AND id=?', (source, wid)
        ).fetchone()
    if not row:
        raise ValueError('作品已不在收藏中')
    meta = json.loads(main.unseal(row[0]))
    return source, wid, str(meta.get('title') or '未命名')[:300], str(meta.get('thumb') or '')


def counters():
    vals = list(map(int, Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    return sum(vals), vals[3]


def idle():
    try:
        a, b = counters()
        time.sleep(0.65)
        c, d = counters()
        mem = int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])
        return c > a and (d - b) / (c - a) >= float(os.getenv('RMan_MIN_IDLE', '0.75')) and mem >= 2621440
    except (OSError, IndexError, ValueError):
        return False
