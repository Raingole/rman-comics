"""Authenticated device continuation and a dedicated, static offline reader shell."""

from contextlib import closing
import hmac
import json
from pathlib import Path
import re
import secrets
import sqlite3
import time

from flask import jsonify, request, send_from_directory, session

TTL = 300
MAX_ISSUES = 5
MAX_GUESSES = 8
MAX_PAGES = 300
WORK_ID = re.compile(r"(?:[a-z][a-z0-9-]{0,10})?[0-9a-f][a-z0-9-]{0,59}", re.ASCII)
PIN = re.compile(r"[0-9]{8}", re.ASCII)
SCHEMA = """
CREATE TABLE IF NOT EXISTS continuation (
    account TEXT PRIMARY KEY, digest TEXT NOT NULL,
    work TEXT NOT NULL, page INTEGER NOT NULL, expires REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS reading_rate (
    account TEXT NOT NULL, kind TEXT NOT NULL, happened REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS reading_rate_lookup ON reading_rate(account,kind,happened);
CREATE INDEX IF NOT EXISTS reading_rate_expiry ON reading_rate(happened);
"""
SHELL = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex,nofollow"><title>R漫 · 离线阅读</title>
<link rel="stylesheet" href="/static/rman_reading_tools.css?v=1">
<script defer src="/static/rman_reading_tools.js?v=1"></script>
</head><body class="rman-offline">
<main id="rman-offline"><a href="/">返回 R漫</a><h1>离线阅读</h1>
<p id="rman-offline-status" role="status">正在读取此设备上的章节…</p>
<div id="rman-offline-content"></div></main></body></html>"""


def register(app, *, data_dir, db, unseal, clock=time.time):
    data_dir = Path(data_dir)
    status_db = data_dir / 'users.sqlite'
    path = data_dir / 'rman_reading.sqlite'
    static = Path(app.static_folder)

    def connect():
        return sqlite3.connect(path, timeout=10)

    def sign(value):
        key = app.secret_key
        if isinstance(key, str):
            key = key.encode()
        return hmac.digest(key, value.encode(), 'sha256').hex()

    def account():
        if not session.get('logged') or session.get('role') == 'guest':
            return None
        # Legacy /login and current master login are the same administrator.
        uid = session.get('uid', 0 if session.get('role') is None else None)
        if type(uid) is not int or uid < 0:
            return None
        if uid:
            if not status_db.is_file():
                return None
            with closing(sqlite3.connect(status_db, timeout=10)) as conn:
                if not conn.execute(
                    "SELECT 1 FROM users WHERE id=? AND status='active'", (uid,)
                ).fetchone():
                    return None
        elif session.get('role') not in (None, 'admin'):
            return None
        return sign(f"rman-reading/account/v1/{uid}")

    def user(write=False):
        scope = account()
        if scope is None:
            from flask import abort

            abort(401)
        if write:
            from flask import abort

            csrf = session.get('csrf')
            if not csrf or not hmac.compare_digest(
                str(csrf).encode(), request.headers.get('X-CSRF-Token', '').encode()
            ):
                abort(403)
        return scope

    def read_work(work):
        if not isinstance(work, str) or not WORK_ID.fullmatch(work):
            return None
        with closing(db()) as conn:
            row = conn.execute('SELECT metadata FROM works WHERE id=?', (work,)).fetchone()
        if row is None:
            return None
        value = json.loads(unseal(row[0]))
        # Reuse the authenticated library's existing visibility model. No browser URL
        # or metadata blob is accepted from the client.
        return value if type(value.get('pages')) is int and value['pages'] > 0 else None

    def payload():
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else {}

    def fail(message, status):
        return jsonify(error=message), status

    def rate(conn, scope, kind, now, limit):
        conn.execute('DELETE FROM continuation WHERE expires<=?', (now,))
        conn.execute('DELETE FROM reading_rate WHERE happened<=?', (now - TTL,))
        count = conn.execute(
            'SELECT count(*) FROM reading_rate WHERE account=? AND kind=?', (scope, kind)
        ).fetchone()[0]
        if count >= limit:
            return False
        conn.execute('INSERT INTO reading_rate VALUES(?,?,?)', (scope, kind, now))
        return True

    with closing(connect()) as conn, conn:
        conn.executescript(SCHEMA)

    @app.before_request
    def rman_offline_image_scope():
        expected = request.headers.get('X-RMan-Offline-Scope')
        if request.path.startswith('/api/image/') and expected is not None:
            scope = account()
            if (
                len(expected) != 64
                or scope is None
                or not hmac.compare_digest(scope.encode(), expected.encode())
            ):
                return fail('账号已变更，请重新保存', 403)

    @app.get('/api/rman-reading/scope')
    def rman_reading_scope():
        return jsonify(scope=user())

    @app.post('/api/rman-reading/pin')
    def rman_reading_issue():
        scope = user(write=True)
        data = payload()
        work, page = data.get('work'), data.get('page')
        if type(page) is not int or page < 0:
            return fail('页码无效', 400)
        meta = read_work(work)
        if meta is None or page >= meta['pages']:
            return fail('作品或页码不可用', 404)
        pin = f'{secrets.randbelow(100_000_000):08d}'
        digest = sign(f'rman-reading/pin/v1/{scope}/{pin}')
        with closing(connect()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            now = clock()
            if not rate(conn, scope, 'issue', now, MAX_ISSUES):
                return fail('请求次数过多，请五分钟后重试', 429)
            conn.execute(
                'INSERT OR REPLACE INTO continuation VALUES(?,?,?,?,?)',
                (scope, digest, work, page, now + TTL),
            )
        return jsonify(pin=pin, expiresIn=TTL)

    @app.post('/api/rman-reading/redeem')
    def rman_reading_redeem():
        scope = user(write=True)
        pin = payload().get('pin')
        if not isinstance(pin, str) or not PIN.fullmatch(pin):
            return fail('请输入八位数字 PIN', 400)
        digest = sign(f'rman-reading/pin/v1/{scope}/{pin}')
        with closing(connect()) as conn, conn:
            conn.execute('BEGIN IMMEDIATE')
            now = clock()
            if not rate(conn, scope, 'redeem', now, MAX_GUESSES):
                return fail('尝试次数过多，请五分钟后重试', 429)
            row = conn.execute(
                'SELECT digest,work,page FROM continuation WHERE account=?', (scope,)
            ).fetchone()
            if not row or not hmac.compare_digest(row[0], digest):
                return fail('PIN 无效、已过期或已使用', 404)
            conn.execute('DELETE FROM continuation WHERE account=?', (scope,))
        _, work, page = row
        meta = read_work(work)
        if meta is None or not 0 <= page < meta['pages']:
            return fail('此作品或页码已不可用', 404)
        return jsonify(work=work, page=page)

    @app.post('/api/rman-reading/offline-manifest')
    def rman_reading_manifest():
        scope = user(write=True)
        data = payload()
        work, page = data.get('work'), data.get('page')
        meta = read_work(work)
        if meta is None:
            return fail('作品不可离线保存', 404)
        if type(page) is not int or not 0 <= page < meta['pages']:
            return fail('页码无效', 400)
        start, end, title = 0, meta['pages'], str(meta.get('title') or '漫画')
        raw_chapters = meta.get('chapters')
        if isinstance(raw_chapters, list) and raw_chapters:
            chapters = {}
            for part in raw_chapters:
                s = part.get('start') if isinstance(part, dict) else None
                if type(s) is int and 0 <= s < end:
                    chapters[s] = part
            points = sorted({0, end, *chapters})
            start = max(s for s in points if s <= page)
            end = min(s for s in points if s > page)
            part = chapters.get(start, {})
            if part.get('title'):
                title += ' · ' + str(part['title'])
        if end - start > MAX_PAGES:
            return fail(f'本章超过 {MAX_PAGES} 页，不能离线保存', 413)
        return jsonify(
            scope=scope,
            key=f'{work}:{start}',
            title=title[:180],
            urls=[f'/api/image/{work}/{n}' for n in range(start, end)],
        )

    @app.get('/rman-offline/')
    def rman_offline_shell():
        return SHELL, 200, {'Content-Type': 'text/html; charset=utf-8'}

    @app.get('/rman-offline/sw.js')
    def rman_offline_worker():
        return send_from_directory(static, 'rman_offline_sw.js', mimetype='application/javascript')
