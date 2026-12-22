import os
import re
import time
import secrets
import sqlite3
from pathlib import Path
from flask import jsonify, request, session
from werkzeug.security import generate_password_hash, check_password_hash

DATA_DIR = Path(os.environ.get('DATA_DIR', '/data'))
DB_PATH = DATA_DIR / 'users.sqlite'
USERNAME_RE = re.compile(r'^[A-Za-z0-9_\u4e00-\u9fa5-]{2,24}$')


def register(app, admin_password_hash=''):
    @app.errorhandler(PermissionError)
    def forbidden(e):
        return jsonify(error=str(e)), 403

    @app.get('/auth/me')
    def auth_me():
        logged = bool(session.get('logged'))
        role = session.get('role') or ('admin' if logged else '')
        username = session.get('username') or ('admin' if logged else '')
        return jsonify(
            logged=logged,
            csrf=session.get('csrf', ''),
            user={'username': username, 'role': role} if logged else None,
            allow_register=_get_setting('allow_register', '1') == '1',
            invite_required=bool(_get_setting('invite_code', '').strip()),
        )

    @app.before_request
    def _enforce_active_user():
        uid = session.get('uid')
        if not uid:
            return
        try:
            c = _db()
            try:
                row = c.execute('SELECT status FROM users WHERE id=?', (uid,)).fetchone()
            finally:
                c.close()
            if row is None or str(row[0] or '') != 'active':
                session.clear()
                if (request.path or '').startswith('/api/'):
                    return jsonify(error='账号已被禁用或删除，请重新登录'), 401
        except Exception:
            pass

    @app.post('/auth/login')
    def auth_login():
        if not _check_auth_rate(request.remote_addr or '0.0.0.0'):
            return jsonify(error='登录尝试过于频繁，请 5 分钟后再试'), 429
        data = request.get_json(silent=True) or {}
        username = str(data.get('username') or '').strip()
        password = str(data.get('password') or '')
        if not password:
            return jsonify(error='请输入密码'), 400

        # 1. Master admin password compatibility (username empty or 'admin')
        if (not username or username.lower() == 'admin') and admin_password_hash:
            if check_password_hash(admin_password_hash, password):
                session.clear()
                session['logged'] = True
                session['csrf'] = secrets.token_urlsafe(32)
                session['uid'] = 0
                session['username'] = 'admin'
                session['role'] = 'admin'
                return jsonify(csrf=session['csrf'], user={'username': 'admin', 'role': 'admin'})

        if not username:
            return jsonify(error='密码错误，或请输入用户名登录'), 403

        with _db() as c:
            row = c.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
            if not row or not check_password_hash(row['password_hash'], password):
                return jsonify(error='用户名或密码错误'), 403
            if row['status'] != 'active':
                return jsonify(error='该账号已被管理员禁用'), 403
            c.execute('UPDATE users SET last_login=? WHERE id=?', (time.time(), row['id']))

        session.clear()
        session['logged'] = True
        session['csrf'] = secrets.token_urlsafe(32)
        session['uid'] = row['id']
        session['username'] = row['username']
        session['role'] = row['role']
        return jsonify(csrf=session['csrf'], user={'username': row['username'], 'role': row['role']})

    @app.post('/auth/register')
    def auth_register():
        if not _check_auth_rate(request.remote_addr or '0.0.0.0', limit=8):
            return jsonify(error='注册过于频繁，请稍后再试'), 429
        if _get_setting('allow_register', '1') != '1':
            return jsonify(error='管理员已关闭新用户注册'), 403
        data = request.get_json(silent=True) or {}
        username = str(data.get('username') or '').strip()
        password = str(data.get('password') or '')
        invite = str(data.get('invite_code') or '').strip()

        req_invite = _get_setting('invite_code', '').strip()
        if req_invite and not secrets.compare_digest(invite, req_invite):
            return jsonify(error='邀请码不正确'), 403
        if not USERNAME_RE.fullmatch(username) or username.lower() == 'admin':
            return jsonify(error='用户名需为 2-24 位中英文、数字或下划线（不可为 admin）'), 400
        if len(password) < 6 or len(password) > 128:
            return jsonify(error='密码长度需为 6-128 位'), 400

        now = time.time()
        try:
            with _db() as c:
                cur = c.execute(
                    'INSERT INTO users (username, password_hash, role, status, created_at, last_login) VALUES (?,?,?,?,?,?)',
                    (username, generate_password_hash(password), 'user', 'active', now, now),
                )
                uid = cur.lastrowid
        except sqlite3.IntegrityError:
            return jsonify(error='该用户名已被注册'), 409

        session.clear()
        session['logged'] = True
        session['csrf'] = secrets.token_urlsafe(32)
        session['uid'] = uid
        session['username'] = username
        session['role'] = 'user'
        return jsonify(csrf=session['csrf'], user={'username': username, 'role': 'user'}), 201

    @app.get('/api/admin/overview')
    def admin_overview():
        _require_admin()
        with _db() as c:
            rows = c.execute(
                'SELECT id, username, role, status, created_at, last_login FROM users ORDER BY id DESC'
            ).fetchall()
        users = [dict(r) for r in rows]
        return jsonify(
            users=users,
            stats={
                'total_users': len(users),
                'active_users': sum(1 for u in users if u['status'] == 'active'),
                'translated_pages': _count_table('translations.sqlite', 'page_translations'),
                'summaries': _count_table('summaries.sqlite', 'work_summaries'),
            },
            settings={
                'allow_register': _get_setting('allow_register', '1') == '1',
                'invite_code': _get_setting('invite_code', ''),
            },
        )

    @app.post('/api/admin/users')
    def admin_create_user():
        _require_admin()
        data = request.get_json(silent=True) or {}
        username = str(data.get('username') or '').strip()
        password = str(data.get('password') or '')
        role = str(data.get('role') or 'user').strip()
        if role not in ('user', 'admin'):
            raise ValueError('角色无效')
        if not USERNAME_RE.fullmatch(username) or username.lower() == 'admin':
            raise ValueError('用户名无效（2-24 位且不可为 admin）')
        if len(password) < 6:
            raise ValueError('密码至少 6 位')
        try:
            with _db() as c:
                c.execute(
                    'INSERT INTO users (username, password_hash, role, status, created_at, last_login) VALUES (?,?,?,?,?,0)',
                    (username, generate_password_hash(password), role, 'active', time.time()),
                )
        except sqlite3.IntegrityError:
            return jsonify(error='用户名已存在'), 409
        return jsonify(ok=True), 201

    @app.patch('/api/admin/users/<int:uid>')
    def admin_update_user(uid):
        _require_admin()
        data = request.get_json(silent=True) or {}
        with _db() as c:
            row = c.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
            if not row:
                return jsonify(error='用户不存在'), 404
            if 'status' in data:
                st = str(data['status'])
                if st not in ('active', 'disabled'):
                    raise ValueError('状态无效')
                if uid == session.get('uid') and st != 'active':
                    raise ValueError('不能禁用当前登录的管理员账号')
                c.execute('UPDATE users SET status=? WHERE id=?', (st, uid))
            if 'role' in data:
                role = str(data['role'])
                if role not in ('user', 'admin'):
                    raise ValueError('角色无效')
                if uid == session.get('uid') and role != 'admin':
                    raise ValueError('不能取消自己的管理员权限')
                c.execute('UPDATE users SET role=? WHERE id=?', (role, uid))
            if data.get('password'):
                pw = str(data['password'])
                if len(pw) < 6:
                    raise ValueError('新密码至少 6 位')
                c.execute('UPDATE users SET password_hash=? WHERE id=?', (generate_password_hash(pw), uid))
        return jsonify(ok=True)

    @app.delete('/api/admin/users/<int:uid>')
    def admin_delete_user(uid):
        _require_admin()
        if uid == session.get('uid'):
            raise ValueError('不能删除当前登录账号')
        with _db() as c:
            c.execute('DELETE FROM users WHERE id=?', (uid,))
        return jsonify(ok=True)

    @app.post('/api/admin/settings')
    def admin_save_settings():
        _require_admin()
        data = request.get_json(silent=True) or {}
        if 'allow_register' in data:
            _set_setting('allow_register', '1' if data['allow_register'] else '0')
        if 'invite_code' in data:
            _set_setting('invite_code', str(data['invite_code'] or '').strip()[:64])
        return jsonify(ok=True)

    @app.get('/api/system/health')
    def system_health():
        _require_admin()
        import requests as _req

        pg_ok = False
        pg_works = 0
        try:
            import vector_engine as _ve

            with _ve.connect() as conn:
                with conn.cursor() as cur:
                    cur.execute('SELECT COUNT(*) FROM works')
                    pg_works = cur.fetchone()[0]
                    pg_ok = True
        except Exception:
            pass
        col_ok = False
        try:
            col_ok = _req.get('http://manga-colorizer:8090/health', timeout=3).status_code == 200
        except Exception:
            pass
        return jsonify(ok=pg_ok, postgres={'ok': pg_ok, 'works': pg_works}, colorizer={'ok': col_ok})


def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute(
        'CREATE TABLE IF NOT EXISTS users ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT,'
        'username TEXT UNIQUE NOT NULL,'
        'password_hash TEXT NOT NULL,'
        'role TEXT NOT NULL DEFAULT "user",'
        'status TEXT NOT NULL DEFAULT "active",'
        'created_at REAL NOT NULL,'
        'last_login REAL DEFAULT 0)'
    )
    c.execute('CREATE TABLE IF NOT EXISTS auth_settings (' 'k TEXT PRIMARY KEY, v TEXT NOT NULL)')
    c.execute('INSERT OR IGNORE INTO auth_settings (k, v) VALUES (?, ?)', ('allow_register', '1'))
    c.execute('INSERT OR IGNORE INTO auth_settings (k, v) VALUES (?, ?)', ('invite_code', ''))
    return c


def _get_setting(k, default=''):
    with _db() as c:
        row = c.execute('SELECT v FROM auth_settings WHERE k=?', (k,)).fetchone()
    return row['v'] if row else default


def _set_setting(k, v):
    with _db() as c:
        c.execute('INSERT OR REPLACE INTO auth_settings (k, v) VALUES (?, ?)', (k, str(v)))


def _is_admin():
    if not session.get('logged'):
        return False
    if session.get('csrf') == 'rq-internal':
        return False
    uid = session.get('uid')
    if not uid:
        return session.get('role') in (None, 'admin')
    from contextlib import closing

    with closing(_db()) as c:
        return bool(
            c.execute(
                "SELECT 1 FROM users WHERE id=? AND role='admin' AND status='active'", (uid,)
            ).fetchone()
        )


def _require_admin():
    if not _is_admin():
        raise PermissionError('仅管理员可访问后台')


def _count_table(db_file, table):
    p = DATA_DIR / db_file
    if not p.exists():
        return 0
    try:
        with sqlite3.connect(p, timeout=5) as c:
            return c.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
    except Exception:
        return 0


_AUTH_RATE = {}


def _check_auth_rate(ip, limit=15, window=300):
    now = time.time()
    arr = [t for t in _AUTH_RATE.get(ip, []) if now - t < window]
    if len(arr) >= limit:
        _AUTH_RATE[ip] = arr
        return False
    arr.append(now)
    _AUTH_RATE[ip] = arr
    return True
