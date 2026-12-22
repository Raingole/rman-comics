"""Per-account reading history stored in PostgreSQL (auto-migrates legacy SQLite)."""

import os
import time
import hashlib
import sqlite3
from pathlib import Path
from flask import jsonify, request, session
import vector_engine as ve

DATA_DIR = Path(os.environ.get('DATA_DIR', '/data'))
LEGACY_DB = DATA_DIR / 'reading_history.sqlite'


def register(app):
    try:
        _init_pg()
    except Exception as e:
        print('[reading_history] init deferred:', e)

    @app.get('/api/history')
    def list_history():
        uid = _uid()
        with ve.connect() as conn:
            with conn.cursor(cursor_factory=ve.psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    'SELECT * FROM account_reading_history WHERE uid=%s ORDER BY updated_at DESC LIMIT 100',
                    (uid,),
                )
                rows = [dict(r) for r in cur.fetchall()]
        return jsonify(items=rows, backend='postgresql')

    @app.post('/api/history')
    def save_history():
        uid = _uid()
        b = request.get_json(silent=True) or {}
        title = str(b.get('title') or '').strip()[:150]
        if not title:
            return jsonify(ok=False)
        source = str(b.get('source') or '').strip()[:40]
        work_id = str(b.get('work_id') or '').strip()[:80]
        work_key = hashlib.sha256(f'{source}|{work_id or title}'.encode('utf-8')).hexdigest()[:24]
        with ve.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    '''
                    INSERT INTO account_reading_history
                    (uid, work_key, title, source, work_id, cover, chapter_id, chapter_title, page, total_pages, updated_at)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (uid, work_key) DO UPDATE SET
                        title=EXCLUDED.title, source=EXCLUDED.source, work_id=EXCLUDED.work_id,
                        cover=CASE WHEN EXCLUDED.cover<>'' THEN EXCLUDED.cover ELSE account_reading_history.cover END,
                        chapter_id=EXCLUDED.chapter_id, chapter_title=EXCLUDED.chapter_title,
                        page=EXCLUDED.page, total_pages=EXCLUDED.total_pages, updated_at=EXCLUDED.updated_at
                ''',
                    (
                        uid,
                        work_key,
                        title,
                        source,
                        work_id,
                        str(b.get('cover') or '')[:300],
                        str(b.get('chapter_id') or '')[:80],
                        str(b.get('chapter_title') or '')[:120],
                        max(1, int(b.get('page') or 1)),
                        max(1, int(b.get('total_pages') or 1)),
                        time.time(),
                    ),
                )
            conn.commit()
        return jsonify(ok=True, work_key=work_key)

    @app.delete('/api/history/<work_key>')
    def delete_history_item(work_key):
        uid = _uid()
        with ve.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    'DELETE FROM account_reading_history WHERE uid=%s AND work_key=%s', (uid, work_key)
                )
            conn.commit()
        return jsonify(ok=True)

    @app.delete('/api/history')
    def clear_history():
        uid = _uid()
        with ve.connect() as conn:
            with conn.cursor() as cur:
                cur.execute('DELETE FROM account_reading_history WHERE uid=%s', (uid,))
            conn.commit()
        return jsonify(ok=True)


def _uid():
    return str(session.get('uid') if session.get('uid') is not None else '0')


def _init_pg():
    with ve.connect() as conn:
        with conn.cursor() as cur:
            cur.execute('''
                CREATE TABLE IF NOT EXISTS account_reading_history (
                    uid TEXT NOT NULL,
                    work_key TEXT NOT NULL,
                    title TEXT NOT NULL,
                    source TEXT DEFAULT '',
                    work_id TEXT DEFAULT '',
                    cover TEXT DEFAULT '',
                    chapter_id TEXT DEFAULT '',
                    chapter_title TEXT DEFAULT '',
                    page INTEGER NOT NULL DEFAULT 1,
                    total_pages INTEGER NOT NULL DEFAULT 1,
                    updated_at DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY (uid, work_key)
                );
                CREATE INDEX IF NOT EXISTS idx_rh_uid_time ON account_reading_history(uid, updated_at DESC);
            ''')
        conn.commit()
    # One-time non-destructive migration from legacy SQLite
    if LEGACY_DB.exists():
        try:
            with sqlite3.connect(LEGACY_DB, timeout=5) as sc:
                sc.row_factory = sqlite3.Row
                rows = sc.execute('SELECT * FROM reading_history').fetchall()
            if rows:
                with ve.connect() as conn:
                    with conn.cursor() as cur:
                        for r in rows:
                            cur.execute(
                                '''
                                INSERT INTO account_reading_history
                                (uid, work_key, title, source, work_id, cover, chapter_id, chapter_title, page, total_pages, updated_at)
                                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                                ON CONFLICT (uid, work_key) DO NOTHING
                            ''',
                                (
                                    r['uid'],
                                    r['work_key'],
                                    r['title'],
                                    r['source'],
                                    r['work_id'],
                                    r['cover'],
                                    r['chapter_id'],
                                    r['chapter_title'],
                                    r['page'],
                                    r['total_pages'],
                                    r['updated_at'],
                                ),
                            )
                    conn.commit()
        except Exception:
            pass
