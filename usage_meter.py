"""Per-account resource receipts. No request bodies or external credentials."""

import logging
import os
import sqlite3
import time
from pathlib import Path
from contextlib import closing
from flask import request, session, has_request_context, jsonify, abort

DATA = Path(os.getenv('DATA_DIR', '/data'))
DB = DATA / 'usage.sqlite'
LABELS = {
    'color': '新生成彩页',
    'color_cache': '队列复用彩页',
    'ticket': 'Komiic 图片票据',
    'quota_block': 'Komiic 额度拦截',
    'translate': '即时翻译新页',
    'tr_cache': '翻译缓存命中',
    'summary': 'AI 总结',
    'recognize': '识图',
    'chat': 'AI 对话',
    'search': '联合搜索',
    'site': '单站搜索与翻页',
    'enqueue': '提交上色',
    'imports': '导入请求',
    'detail': '作品详情',
    'relations': '关系树',
    'favorite': '添加收藏',
    'color_read': '彩页请求',
    'gemini': 'Gemini 成功响应',
    'fallback': '备用模型成功响应',
    'tokens': '已报告 Token',
    'unknown': '未报告用量的响应',
    'in': '输入 Token',
    'out': '输出 Token',
    'gemini_tokens': 'Gemini Token',
    'fallback_tokens': '备用模型 Token',
}
PATHS = {
    '/api/search/grok': 'search',
    '/api/search/site-page': 'site',
    '/api/ai/summary': 'summary',
    '/api/ai/chat': 'chat',
    '/api/recognize-image': 'recognize',
    '/api/work/detail': 'detail',
    '/api/work/relations': 'relations',
}


def register(app):
    import auth_admin
    import render_queue as rq
    import vector_engine as ve
    from flask import g

    @app.before_request
    def account_usage_start():
        g.meter_user = actor()

    @app.after_request
    def account_usage_end(response):
        if response.status_code not in (200, 201, 202, 204) or getattr(g, 'meter_user', None) is None:
            return response
        metric = _request_metric(request.path, request.method)
        if metric:
            record(metric, g.meter_user)
        return response

    @app.get('/api/admin/activity/<int:owner>')
    def activity(owner):
        auth_admin._require_admin()
        if owner:
            with closing(auth_admin._db()) as users:
                if not users.execute('SELECT 1 FROM users WHERE id=?', (owner,)).fetchone():
                    abort(404)
        period = request.args.get('period', 'today')
        if period not in ('today', 'week', 'month', 'all'):
            abort(400)
        start = {'today': day(), 'week': day() - 6, 'month': day() - 29, 'all': 0}[period]
        offset = max(0, request.args.get('offset', 0, type=int))
        since, metrics = _account_metrics(owner, start)
        jobs = _account_jobs(rq, owner)
        books = _reading_history(ve, owner, offset)
        return jsonify(
            since=time.strftime("%Y-%m-%d", time.gmtime(since * 86400)) if since is not None else None,
            metrics=metrics,
            labels=LABELS,
            jobs=jobs,
            history=books[:25] if books is not None else None,
            more=bool(books and len(books) > 25),
            offset=offset,
        )


def actor():
    if not has_request_context() or not session.get('logged'):
        return None
    if session.get('csrf') == 'rq-internal':
        return session.get('meter_uid')
    return int(session.get('uid') or 0)


def database():
    c = sqlite3.connect(DB, timeout=3)
    c.row_factory = sqlite3.Row
    c.execute("""CREATE TABLE IF NOT EXISTS daily(
      uid INTEGER, day INTEGER, metric TEXT, amount INTEGER, updated REAL,
      PRIMARY KEY(uid,day,metric))""")
    return c


def day():
    return int((time.time() + 28800) // 86400)


def record(metrics, owner=None):
    try:
        owner = actor() if owner is None else owner
        if owner is None:
            return
        if isinstance(metrics, str):
            metrics = {metrics: 1}
        now = time.time()
        with closing(database()) as c, c:
            c.executemany(
                """INSERT INTO daily VALUES(?,?,?,?,?)
              ON CONFLICT(uid,day,metric) DO UPDATE SET amount=amount+excluded.amount,updated=excluded.updated""",
                [
                    (owner, day(), k, int(v), now)
                    for k, v in metrics.items()
                    if k in LABELS and v is not None
                ],
            )
    except Exception:
        logging.warning('Usage counters unavailable')


def ai(provider, data):
    usage = data.get('usageMetadata') or data.get('usage') or {}
    if not isinstance(usage, dict):
        usage = {}
    metrics = {
        provider: 1,
        'in': usage.get('promptTokenCount', usage.get('prompt_tokens')),
        'out': usage.get('candidatesTokenCount', usage.get('completion_tokens')),
    }
    total = usage.get('totalTokenCount', usage.get('total_tokens'))
    if total is None:
        metrics['unknown'] = 1
    else:
        metrics.update(tokens=total, **{provider + '_tokens': total})
    record(metrics)


def _request_metric(path, method):
    metric = PATHS.get(path)
    if method == 'POST':
        if path == '/api/render-queue':
            metric = 'enqueue'
        elif path.startswith('/api/work-favorites/'):
            metric = 'favorite'
        elif '/import/' in path or '/import-' in path or path.startswith('/api/jm-import/'):
            metric = 'imports'
    if path.startswith('/api/colorized/'):
        metric = 'color_read'
    return metric


def _account_metrics(owner, start):
    with closing(database()) as c:
        since = c.execute('SELECT min(day) FROM daily').fetchone()[0]
        metrics = [
            dict(r)
            for r in c.execute(
                """SELECT metric,sum(amount) amount,max(updated) updated
            FROM daily WHERE uid=? AND day>=? GROUP BY metric ORDER BY updated DESC""",
                (owner, start),
            )
        ]
    return since, metrics


def _account_jobs(rq, owner):
    with closing(rq._db()) as c:
        jobs = [
            dict(r)
            for r in c.execute(
                """SELECT title,status,source,cur_chapter_title,
            cur_page_done,cur_page_total,done_chapters,total_chapters,updated_at
            FROM render_tasks WHERE owner=? AND kind='color' ORDER BY updated_at DESC""",
                (owner,),
            )
        ]
    return jobs


def _reading_history(ve, owner, offset):
    try:
        with ve.connect() as conn:
            with conn.cursor(cursor_factory=ve.psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    """SELECT title,source,chapter_title,page,total_pages,updated_at
                  FROM account_reading_history WHERE uid=%s ORDER BY updated_at DESC
                  LIMIT 26 OFFSET %s""",
                    (str(owner), offset),
                )
                books = [dict(r) for r in cur.fetchall()]
    except Exception:
        books = None
    return books
