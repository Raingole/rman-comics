import render_policy
import usage_meter
from flask import session
import fcntl

_RQ_LEADER_FD = None
import os
import re
import json
import time
import hashlib
import sqlite3
import threading
from pathlib import Path
import requests
from flask import jsonify, request
from flask.sessions import SecureCookieSessionInterface

WEB_URL = os.environ.get('RMAN_WEB_URL', 'http://127.0.0.1:8080')
DATA_DIR = Path(os.environ.get('DATA_DIR', '/data'))
DB_PATH = DATA_DIR / 'render_queue.sqlite'
CACHE_DIR = DATA_DIR / 'colorized'
COLORIZER_URL = os.environ.get('COLORIZER_URL', 'http://manga-colorizer:8090/colorize')

_worker_started = False
_worker_lock = threading.Lock()
_stop_event = threading.Event()
_flask_app = None


def register(app):
    global _flask_app
    _flask_app = app
    if os.environ.get("RMAN_EXTERNAL_WORKER") != "1":
        ensure_worker()

    @app.get('/api/render-queue/linked')
    def render_queue_linked():
        c = _db()
        try:
            rows = c.execute(
                'SELECT id, title, source, work_id, library_id, status, cur_page_done, cur_page_total FROM render_tasks WHERE kind="color" AND owner=?',
                (uid(),),
            ).fetchall()
            _lib_cache = []
            if rows:
                import app as main

                with main.db() as lib:
                    _lib_cache = [
                        json.loads(main.unseal(r[0])) for r in lib.execute('SELECT metadata FROM works')
                    ]
            out = {}
            by_title = {}
            for r in rows:
                d = dict(r)
                lid = str(d.get('library_id') or '')
                if not lid:
                    lid = _match_library_id(d.get('source'), d.get('work_id'), d.get('title'), _lib_cache)
                    if lid:
                        c.execute('UPDATE render_tasks SET library_id=? WHERE id=?', (lid, d['id']))
                        c.commit()
                        d['library_id'] = lid
                if lid:
                    out[lid] = d
                t = str(d.get('title') or '').strip().lower()
                if t:
                    by_title[t] = d
            return jsonify(linked=out, by_title=by_title)
        finally:
            c.close()

    @app.get('/api/render-queue')
    def list_render_queue():
        owner = uid()
        with _db() as c:
            c.execute("BEGIN")
            rows = c.execute(
                "SELECT * FROM render_tasks WHERE kind='color' AND owner=? ORDER BY position,id", (owner,)
            ).fetchall()
            first = next((r for r in rows if r['status'] in ('queued', 'running')), None)
            ahead = None
            if first:
                ahead = c.execute(
                    """SELECT COUNT(DISTINCT owner) FROM render_tasks
                  WHERE kind='color' AND owner<>? AND status IN ('queued','running')
                  AND (position,id)<(?,?)""",
                    (owner, first['position'], first['id']),
                ).fetchone()[0]
        private = {'owner', 'position', 'work_key', 'chapters_json'}
        return jsonify(tasks=[{k: r[k] for k in r.keys() if k not in private} for r in rows], ahead=ahead)

    @app.post('/api/render-queue/chapters')
    def choices():
        source, wid, _, _ = render_policy.favorite(app, request.get_json(silent=True) or {})
        return jsonify(
            chapters=[dict(id=x['id'], title=x['title']) for x in _fetch_chapters_for_work(source, wid)]
        )

    @app.post('/api/render-queue')
    def enqueue_render_task():
        body = request.get_json(silent=True) or {}
        source, wid, title, cover = render_policy.favorite(app, body)
        if body.get('kinds', ['color']) != ['color'] or body.get('kind', 'color') != 'color':
            raise ValueError('仅支持预约上色')
        scope = body.get('chapters')
        selected, chapters = _selected_chapters(source, wid, scope)
        now = time.time()
        ids = []
        with _db() as c:
            c.execute("BEGIN IMMEDIATE")
            kind, owner = 'color', uid()
            identity = f'{owner}|{source}|{wid}'
            if scope:
                identity += '|' + json.dumps(sorted(selected))
            key = hashlib.sha256(identity.encode()).hexdigest()[:24]
            row = c.execute(
                'SELECT id,status FROM render_tasks WHERE work_key=? AND owner=?', (key, owner)
            ).fetchone()
            manifest = json.dumps(chapters, ensure_ascii=False)
            if row:
                tid = _requeue_existing(c, row, now, manifest, chapters)
            else:
                tid = c.execute(
                    'INSERT INTO render_tasks (work_key,work_id,title,source,cover,position,chapters_json,total_chapters,updated_at,kind,owner) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
                    (
                        key,
                        wid,
                        title,
                        source,
                        cover,
                        _next_pos(c),
                        manifest,
                        len(chapters),
                        now,
                        kind,
                        owner,
                    ),
                ).lastrowid
                # New jobs are already at the tail.
            ids.append(tid)
        return jsonify(ok=True, id=ids[0], ids=ids)

    @app.post('/api/render-queue/resume')
    def resume():
        body = request.get_json(silent=True) or {}
        source, wid, _, _ = render_policy.favorite(app, body)
        with _db() as c:
            c.execute("BEGIN IMMEDIATE")
            row = c.execute(
                "SELECT * FROM render_tasks WHERE id=? AND source=? AND work_id=? AND owner=? AND status IN ('paused','error','partial')",
                (body.get('id'), source, wid, uid()),
            ).fetchone()
            if not row or row['kind'] != 'color':
                raise ValueError('请刷新后重新确认任务')
            if row['status'] == 'partial':
                c.execute(
                    "UPDATE render_tasks SET cur_chapter_idx=0,cur_page_done=0,done_chapters=0 WHERE id=?",
                    (row['id'],),
                )
            c.execute(
                "UPDATE render_tasks SET status='queued',error='',position=?,updated_at=? WHERE id=?",
                (_next_pos(c), time.time(), row['id']),
            )
        return jsonify(ok=True)

    @app.post('/api/render-queue/reorder')
    def reorder_render_queue():
        body = request.get_json(silent=True) or {}
        ids = body.get('ids') or []
        if not isinstance(ids, list):
            raise ValueError('无效排序列表')
        with _db() as c:
            c.execute("BEGIN IMMEDIATE")
            slots = c.execute(
                "SELECT id,position,status FROM render_tasks WHERE kind='color' AND owner=? ORDER BY position,id",
                (uid(),),
            ).fetchall()
            if not all(type(i) is int for i in ids) or sorted(ids) != sorted(r['id'] for r in slots):
                raise ValueError('任务已变化，请刷新队列')
            # Preserve the global slots of waiting jobs, even across completed rows.
            for waiting in (True, False):
                group = {
                    r['id']: r['position']
                    for r in slots
                    if (r['status'] == 'queued') == waiting and r['status'] != 'running'
                }
                ordered = [i for i in ids if i in group]
                c.executemany(
                    'UPDATE render_tasks SET position=? WHERE id=? AND owner=?',
                    [(pos, i, uid()) for pos, i in zip(group.values(), ordered)],
                )
        return jsonify(ok=True)

    @app.patch('/api/render-queue/<int:tid>')
    def update_render_task(tid):
        body = request.get_json(silent=True) or {}
        st = str(body.get('status') or '').strip()
        if st not in ('queued', 'paused'):
            raise ValueError('状态无效')
        with _db() as c:
            if st != 'paused':
                raise ValueError('请从收藏页点击渲染继续')
            if not c.execute(
                "UPDATE render_tasks SET status='paused' WHERE id=? AND owner=? AND status IN ('queued','running')",
                (tid, uid()),
            ).rowcount:
                raise ValueError('任务不存在或已结束')
        return jsonify(ok=True)

    @app.delete('/api/render-queue/<int:tid>')
    def delete_render_task(tid):
        with _db() as c:
            c.execute('BEGIN IMMEDIATE')
            if not c.execute('SELECT 1 FROM render_tasks WHERE id=? AND owner=?', (tid, uid())).fetchone():
                raise ValueError('找不到任务')
            preserve_book(c, tid)
            c.execute('DELETE FROM render_failures WHERE task=?', (tid,))
            c.execute('DELETE FROM render_tasks WHERE id=? AND owner=?', (tid, uid()))
        return jsonify(ok=True)


def chapter_sort_key(label):
    s = str(label or '').strip()
    if re.search(r'序章|预告|prologue|第\s*0\b', s, re.I):
        return (0, 0.0, s)
    if re.search(r'番外|特典|extra|omake|后记', s, re.I):
        return (2, 99999.0, s)
    m = re.search(r'(\d+(?:\.\d+)?)', s)
    if m:
        return (1, float(m.group(1)), s)
    return (3, 999999.0, s)


def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute('PRAGMA journal_mode=WAL')
    c.execute('PRAGMA synchronous=NORMAL')
    c.execute(
        'CREATE TABLE IF NOT EXISTS render_tasks ('
        'id INTEGER PRIMARY KEY AUTOINCREMENT,'
        'work_key TEXT UNIQUE NOT NULL,'
        'work_id TEXT DEFAULT "",'
        'title TEXT NOT NULL,'
        'source TEXT NOT NULL,'
        'cover TEXT DEFAULT "",'
        'position INTEGER NOT NULL,'
        'status TEXT NOT NULL DEFAULT "queued",'
        'chapters_json TEXT NOT NULL DEFAULT "[]",'
        'cur_chapter_idx INTEGER NOT NULL DEFAULT 0,'
        'cur_chapter_title TEXT DEFAULT "",'
        'cur_page_done INTEGER NOT NULL DEFAULT 0,'
        'cur_page_total INTEGER NOT NULL DEFAULT 0,'
        'total_chapters INTEGER NOT NULL DEFAULT 0,'
        'done_chapters INTEGER NOT NULL DEFAULT 0,'
        'error TEXT DEFAULT "",'
        'updated_at REAL NOT NULL)'
    )
    with (DATA_DIR / '.task-schema').open('a') as schema:
        fcntl.flock(schema, fcntl.LOCK_EX)
        fields = {r['name'] for r in c.execute('PRAGMA table_info(render_tasks)')}
        if 'kind' not in fields:
            c.execute("ALTER TABLE render_tasks ADD COLUMN kind TEXT DEFAULT 'color'")
        if 'owner' not in fields:
            c.execute("ALTER TABLE render_tasks ADD COLUMN owner INTEGER DEFAULT 0")
    # Ensure work_id column exists on older DBs
    cols = {r['name'] for r in c.execute('PRAGMA table_info(render_tasks)').fetchall()}
    if 'work_id' not in cols:
        c.execute('ALTER TABLE render_tasks ADD COLUMN work_id TEXT DEFAULT ""')
    try:
        if 'library_id' not in cols:
            c.execute('ALTER TABLE render_tasks ADD COLUMN library_id TEXT DEFAULT ""')
    except Exception:
        pass
    c.execute(
        "CREATE TABLE IF NOT EXISTS render_failures(task INTEGER, chapter INTEGER, page INTEGER, PRIMARY KEY(task,chapter,page))"
    )
    c.execute(
        "CREATE TABLE IF NOT EXISTS render_archives(id INTEGER PRIMARY KEY,source TEXT,work_id TEXT,metadata TEXT NOT NULL)"
    )
    return c


def preserve_book(c, tid):
    row = c.execute(
        "SELECT * FROM render_tasks WHERE id=? AND chapters_json!='[]' AND (done_chapters>0 OR cur_page_done>0)",
        (tid,),
    ).fetchone()
    if row and row["kind"] == "color":
        c.execute(
            "INSERT OR REPLACE INTO render_archives VALUES(?,?,?,?)",
            (tid, row['source'], row['work_id'], json.dumps(dict(row), ensure_ascii=False)),
        )


def _next_pos(c):
    row = c.execute('SELECT COALESCE(MAX(position), 0) AS m FROM render_tasks').fetchone()
    return (row['m'] or 0) + 1


def _internal_cookie(owner=None):
    s_iface = SecureCookieSessionInterface()
    ser = s_iface.get_signing_serializer(_flask_app)
    data = {'logged': True, 'csrf': 'rq-internal', 'role': 'admin', 'username': 'admin'}
    if owner is not None:
        data['meter_uid'] = owner
    val = ser.dumps(data)
    return f'session={val}'


def _internal_get_json(path):
    r = requests.get(WEB_URL + path, headers={'Cookie': _internal_cookie()}, timeout=(8, 25))
    if r.status_code != 200:
        raise ValueError(f'内部接口 {path} 返回 {r.status_code}')
    return r.json()


def _fetch_chapters_for_work(source, work_id):
    """Returns list of {'id': cid, 'title': title, 'page_url_tpl': '/api/.../{i}', 'info_url': '/api/...'}"""
    out = []
    if source == 'komiic':
        d = _internal_get_json(f'/api/komiic/work/{work_id}')
        for ch in d.get('chapters') or []:
            cid = str(ch.get('id') or '')
            if not cid:
                continue
            out.append(
                {
                    'id': cid,
                    'title': str(ch.get('title') or ch.get('serial') or f'第 {cid} 话'),
                    'info_url': f'/api/komiic/chapter/{work_id}/{cid}',
                    'page_url_tpl': f'/api/komiic/page/{work_id}/{cid}/{{i}}',
                }
            )
    elif source == 'yymanhua':
        d = _internal_get_json(f'/api/yy/work/{work_id}')
        for ch in d.get('chapters') or []:
            cid = str(ch.get('id') or '')
            if not cid:
                continue
            out.append(
                {
                    'id': cid,
                    'title': str(ch.get('title') or f'第 {cid} 话'),
                    'info_url': f'/api/yy/chapter/{cid}',
                    'page_url_tpl': f'/api/yy/chapter/{cid}/page/{{i}}',
                }
            )
    elif source == 'mangadex':
        rows = []
        for page in range(100):
            d = _internal_get_json(f'/api/mangadex/manga/{work_id}/chapters?lang=all&page={page}')
            rows.extend(d.get('items') or [])
            if not d.get('more'):
                break
        else:
            raise ValueError('来源章节超过分页上限，请分批处理')
        for ch in rows:
            cid = str(ch.get('id') or '')
            if not cid:
                continue
            num = ch.get('number') or ''
            t = f'第 {num} 话' if num else (ch.get('title') or '章节')
            out.append(
                {
                    'id': cid,
                    'title': t,
                    'info_url': f'/api/mangadex/chapter/{cid}',
                    'page_url_tpl': f'/api/mangadex/chapter/{cid}/page/{{i}}',
                }
            )
    elif source in ('dongman', 'dm5'):
        pfx = '/api/dm5' if source == 'dm5' else '/api/dong'
        d = _internal_get_json(f'{pfx}/work/{work_id}')
        for ch in d.get('chapters') or []:
            cid = str(ch.get('id') or '')
            if not cid:
                continue
            out.append(
                {
                    'id': cid,
                    'title': str(ch.get('title') or f'第 {cid} 话'),
                    'info_url': f'{pfx}/chapter/{work_id}/{cid}',
                    'page_url_tpl': f'{pfx}/page/{work_id}/{cid}/{{i}}',
                }
            )
    elif source == 'baozimh':
        d = _internal_get_json(f'/api/bao/work/{work_id}')
        for ch in d.get('chapters') or []:
            cid = str(ch.get('id') or '')
            slug = str(ch.get('slug') or work_id)
            if not cid:
                continue
            out.append(
                {
                    'id': cid,
                    'title': str(ch.get('title') or f'第 {cid} 话'),
                    'info_url': f'/api/bao/chapter/{slug}/{cid}',
                    'page_url_tpl': f'/api/bao/page/{slug}/{cid}/{{i}}',
                }
            )
    out.sort(key=lambda ch: chapter_sort_key(ch.get('title') or ''))
    return out


class QuotaExceeded(Exception):
    pass


_global_cooldown_until = 0.0
QUOTA_COOLDOWN = 1800


class Deferred(Exception):
    pass


def _gate(tid):
    ready = render_policy.idle()
    with _db() as c:
        if not ready:
            c.execute(
                "UPDATE render_tasks SET status='queued',error='等待服务器空闲' WHERE id=? AND status='running'",
                (tid,),
            )
            c.commit()
            raise Deferred()
        if not c.execute("SELECT 1 FROM render_tasks WHERE id=? AND status='running'", (tid,)).fetchone():
            raise Deferred()


def _colorize_src(src, tid, owner):
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    fname = hashlib.sha256(src.encode('utf-8')).hexdigest() + '.jpg'
    out_path = CACHE_DIR / fname
    if out_path.is_file() and out_path.stat().st_size > 0:
        usage_meter.record('color_cache', owner)
        return True
    r = requests.get(WEB_URL + src, headers={'Cookie': _internal_cookie(owner)}, timeout=(8, 30))
    if r.status_code != 200 or not r.content:
        msg = ''
        try:
            msg = str((r.json() or {}).get('error') or '')
        except Exception:
            pass
        if '额度' in msg or 'quota' in msg.lower():
            raise QuotaExceeded(msg)
        return False
    _gate(tid)
    cr = requests.post(
        COLORIZER_URL,
        data=r.content,
        headers={'Content-Type': 'application/octet-stream'},
        timeout=(10, 120),
    )
    if cr.status_code != 200 or not cr.content.startswith(b'\xff\xd8'):
        return False
    tmp = out_path.with_suffix('.part')
    tmp.write_bytes(cr.content)
    tmp.replace(out_path)
    usage_meter.record('color', owner)
    return True


def _match_library_id(source, work_id, title, lib_items=None):
    try:
        items = lib_items or []
        if isinstance(items, dict):
            items = items.get("items") or []
        if not isinstance(items, list):
            return ""
        t_low = str(title or "").strip().lower()
        for it in items:
            if not isinstance(it, dict):
                continue
            lid = str(it.get("id") or "")
            if work_id and (
                lid == str(work_id) or lid == f"{source}{work_id}" or lid.endswith(str(work_id))
            ):
                return lid
            if t_low and str(it.get("title") or "").strip().lower() == t_low:
                return lid
    except Exception:
        pass
    return ""


def _worker_loop():
    global _global_cooldown_until
    time.sleep(2.0)
    with _db() as c:
        c.execute("UPDATE render_tasks SET status='partial' WHERE status='done' AND error LIKE '%已跳过%'")

    while not _stop_event.is_set():
        if time.time() < _global_cooldown_until:
            time.sleep(5)
            continue
        task = None
        try:
            task = _claim_next_task()
        except Exception:
            time.sleep(3)
            continue

        if not task:
            time.sleep(2.5)
            continue

        try:
            _gate(task['id'])
            chapters = _load_task_chapters(task)
            if not chapters:
                with _db() as c:
                    c.execute(
                        'UPDATE render_tasks SET status="error", error="未获取到该作品的章节列表", updated_at=? WHERE id=?',
                        (time.time(), task['id']),
                    )
                continue

            _run_chapters(task, chapters)
        except Deferred:
            time.sleep(5)
        except QuotaExceeded:
            _global_cooldown_until = time.time() + QUOTA_COOLDOWN
            with _db() as c:
                c.execute(
                    "UPDATE render_tasks SET status='queued',error='来源限额，稍后重试' WHERE id=? AND status='running'",
                    (task['id'],),
                )
        except Exception as e:
            with _db() as c:
                c.execute(
                    "UPDATE render_tasks SET status='error',error=?,updated_at=? WHERE id=? AND status='running'",
                    (str(e)[:200], time.time(), task['id']),
                )
        time.sleep(0.5)


def _claim_next_task():
    task = None
    with _db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute(
            'SELECT * FROM render_tasks WHERE kind="color" AND status IN ("queued","running") ORDER BY position ASC, id ASC LIMIT 1'
        ).fetchone()
        if row:
            task = dict(row)
            if task['status'] != 'running':
                c.execute(
                    'UPDATE render_tasks SET status="running", error="", updated_at=? WHERE id=?',
                    (time.time(), task['id']),
                )
    return task


def _run_chapters(task, chapters):
    chapters.sort(key=lambda chapter: chapter_sort_key(chapter.get('title') or ''))
    chapter_count = len(chapters)
    first_chapter = max(0, int(task['cur_chapter_idx'] or 0))

    for chapter_index in range(first_chapter, chapter_count):
        if not _still_first(task):
            return
        chapter = chapters[chapter_index]
        chapter_title = chapter.get('title') or f'第 {chapter_index + 1} 话'
        pages = _chapter_pages(chapter)
        if not pages:
            raise ValueError(f'{chapter_title} 没有可处理的页面')
        page_count = len(pages)
        chapter['page_count'] = page_count
        with _db() as c:
            c.execute(
                "UPDATE render_tasks SET chapters_json=? WHERE id=? AND status='running'",
                (json.dumps(chapters, ensure_ascii=False), task['id']),
            )
        first_page = int(task['cur_page_done'] or 0) if chapter_index == first_chapter else 0

        with _db() as c:
            c.execute(
                'UPDATE render_tasks SET cur_chapter_idx=?, cur_chapter_title=?, cur_page_done=?, cur_page_total=?, total_chapters=?, done_chapters=?, updated_at=? WHERE id=?',
                (
                    chapter_index,
                    chapter_title,
                    first_page,
                    page_count,
                    chapter_count,
                    chapter_index,
                    time.time(),
                    task['id'],
                ),
            )

        if not _render_chapter_pages(task, chapter_index, pages, first_page, page_count):
            return
        with _db() as c:
            c.execute(
                'UPDATE render_tasks SET cur_chapter_idx=?, cur_page_done=0, done_chapters=?, updated_at=? WHERE id=?',
                (chapter_index + 1, chapter_index + 1, time.time(), task['id']),
            )
    _finish_task(task, chapter_count)


def _still_first(task):
    with _db() as c:
        cur = c.execute('SELECT status FROM render_tasks WHERE id=?', (task['id'],)).fetchone()
        if not cur or cur['status'] != 'running':
            return False
        top = c.execute(
            'SELECT id FROM render_tasks WHERE kind="color" AND status IN ("queued","running") ORDER BY position ASC, id ASC LIMIT 1'
        ).fetchone()
        if top and top['id'] != task['id']:
            c.execute(
                'UPDATE render_tasks SET status="queued", updated_at=? WHERE id=?',
                (time.time(), task['id']),
            )
            return False

    return True


def _finish_task(task, total_ch):
    with _db() as c:
        count = c.execute('SELECT count(*) FROM render_failures WHERE task=?', (task['id'],)).fetchone()[0]
        c.execute(
            "UPDATE render_tasks SET status=?,error=?,done_chapters=?,total_chapters=?,updated_at=? WHERE id=? AND status='running'",
            (
                'partial' if count else 'done',
                f'{count} 页失败，请在收藏中重新点击渲染' if count else '',
                total_ch,
                total_ch,
                time.time(),
                task['id'],
            ),
        )


def _supervise():
    # If a Gunicorn worker is recycled, the next process takes over the file lock.
    DATA_DIR.mkdir(exist_ok=True, parents=True)
    while not _stop_event.is_set():
        try:
            with (DATA_DIR / '.leader_render_queue.lock').open('a') as leader:
                fcntl.flock(leader, fcntl.LOCK_EX)
                _worker_loop()
        except Exception:
            _flask_app.logger.exception('render worker restart')
            _stop_event.wait(10)


def ensure_worker():
    global _worker_started
    with _worker_lock:
        if not _worker_started:
            threading.Thread(target=_supervise, name='render-leader', daemon=True).start()
            _worker_started = True


def uid():
    if not session.get('logged') or session.get('csrf') == 'rq-internal':
        raise PermissionError('请登录')
    return int(session.get('uid') or 0)


def _load_task_chapters(task):
    chapters = json.loads(task['chapters_json'] or '[]')
    work_id = (task.get('work_id') or '').strip()
    source = (task.get('source') or '').strip()

    if not chapters:
        if not work_id or source in ('', 'favorite', 'unknown'):
            raise ValueError('请在收藏页重新选择作品')
        if work_id and source:
            chapters = _fetch_chapters_for_work(source, work_id)
            with _db() as c:
                c.execute(
                    'UPDATE render_tasks SET work_id=?, source=?, chapters_json=?, total_chapters=?, updated_at=? WHERE id=?',
                    (
                        work_id,
                        source,
                        json.dumps(chapters, ensure_ascii=False),
                        len(chapters),
                        time.time(),
                        task['id'],
                    ),
                )
    return chapters


def _chapter_pages(ch):
    # Resolve page list dynamically if using info_url + page_url_tpl
    pages = ch.get('pages') or []
    if not pages and ch.get('info_url') and ch.get('page_url_tpl'):
        info = _internal_get_json(ch['info_url'])
        page_count = (
            len(info['pages']) if isinstance(info.get('pages'), list) else int(info.get('pages') or 0)
        )
        pages = [ch['page_url_tpl'].format(i=i) for i in range(page_count)]

    return pages


def _render_chapter_pages(task, chapter_index, pages, first_page, page_count):
    for page_index in range(first_page, page_count):
        with _db() as c:
            cur = c.execute('SELECT status FROM render_tasks WHERE id=?', (task['id'],)).fetchone()
            if not cur or cur['status'] != 'running':
                return False
        ok = _render_page_with_retry(pages[page_index], task)
        with _db() as c:
            if not c.execute(
                "UPDATE render_tasks SET cur_page_done=?,updated_at=? WHERE id=? AND status='running'",
                (page_index + 1, time.time(), task['id']),
            ).rowcount:
                raise Deferred()
            if not ok:
                c.execute(
                    'INSERT OR IGNORE INTO render_failures VALUES(?,?,?)',
                    (task['id'], chapter_index, page_index),
                )
            else:
                c.execute(
                    'DELETE FROM render_failures WHERE task=? AND chapter=? AND page=?',
                    (task['id'], chapter_index, page_index),
                )
    return True


def _render_page_with_retry(src, task):
    if not isinstance(src, str) or not src.startswith('/api/'):
        raise ValueError('无法识别该页来源')
    for attempt in range(3):
        try:
            ok = _colorize_src(src, task['id'], task['owner'])
        except (Deferred, QuotaExceeded):
            raise
        except requests.RequestException:
            ok = False
        if ok:
            break
        if attempt < 2:
            time.sleep(2)
    return ok


def _selected_chapters(source, wid, scope):
    if scope is None:
        return set(), []
    if not isinstance(scope, list) or not scope or not all(isinstance(i, str) for i in scope):
        raise ValueError('请选择章节')
    selected = set(scope)
    chapters = [ch for ch in _fetch_chapters_for_work(source, wid) if ch['id'] in selected]
    if len(chapters) != len(selected):
        raise ValueError('章节已变化，请重新选择')
    return selected, chapters


def _requeue_existing(c, row, now, manifest, chapters):
    tid = row['id']
    if row['status'] in ('running', 'queued'):
        return tid
    if row['status'] in ('paused', 'error'):
        c.execute("UPDATE render_tasks SET status='queued',error='',updated_at=? WHERE id=?", (now, tid))
    else:
        preserve_book(c, tid)
        c.execute('DELETE FROM render_failures WHERE task=?', (tid,))
        c.execute(
            "UPDATE render_tasks SET status='queued',error='',cur_page_done=0,cur_chapter_idx=0,done_chapters=0,cur_page_total=0,cur_chapter_title='',chapters_json=?,total_chapters=?,updated_at=? WHERE id=?",
            (manifest, len(chapters), now, tid),
        )
    c.execute("UPDATE render_tasks SET position=? WHERE id=?", (_next_pos(c), tid))
    return tid
