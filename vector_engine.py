from contextlib import contextmanager

"""PostgreSQL + pgvector unified relational & vector manga database engine."""
import os
import re
import math
import json
import time
import hashlib
import sqlite3
from pathlib import Path
from flask import jsonify, request

try:
    import psycopg2
    import psycopg2.extras

    HAS_PG = True
except Exception:
    HAS_PG = False

DATA_DIR = Path(os.environ.get('DATA_DIR', '/data'))
DIM = 256  # Fast local character n-gram dense vector (zero API cost)


def register(app):
    try:
        init_schema()
    except Exception as e:
        print('[vector_engine] init deferred:', e)

    @app.get('/api/vector/status')
    def vector_status():
        with connect() as conn:
            with conn.cursor() as cur:
                cur.execute('SELECT COUNT(*) FROM works')
                works = cur.fetchone()[0]
                cur.execute('SELECT COUNT(*) FROM embeddings')
                embs = cur.fetchone()[0]
                cur.execute('SELECT COUNT(*) FROM source_works')
                srcs = cur.fetchone()[0]
                cur.execute('SELECT COUNT(*) FROM reading_events')
                evts = cur.fetchone()[0]
        return jsonify(ok=True, works=works, embeddings=embs, source_links=srcs, events=evts, dim=DIM)

    @app.post('/api/vector/sync')
    def vector_sync():
        from flask import session

        if session.get('role') not in (None, 'admin'):
            return jsonify(error='需要管理员权限'), 403
        return jsonify(ok=True, synced=sync_from_sqlite())

    @app.post('/api/vector/search')
    def vector_search():
        body = request.get_json(silent=True) or {}
        q = str(body.get('query') or '').strip()
        if not q:
            return jsonify(items=[])
        kind = str(body.get('kind') or 'plot')
        if kind not in ('identity', 'plot', 'tags'):
            kind = 'plot'
        allow_r18 = bool(body.get('r18'))
        return jsonify(items=semantic_search(q, kind=kind, limit=16, allow_r18=allow_r18))


def _pg_url():
    return os.environ.get('DATABASE_URL', '').strip()


@contextmanager
def connect():
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL not configured")
    conn = psycopg2.connect(url)
    try:
        yield conn
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    finally:
        try:
            conn.close()
        except Exception:
            pass


def normalize_title(text):
    s = str(text or '').strip().lower()
    s = re.sub(r'[（(][^）)]{0,24}[）)]', '', s)
    s = re.sub(r'[\s_\-·•:：!！?？,，.。/\\|「」『』【】\[\]"\'`]+', '', s)
    s = re.sub(r'(连载版|連載版|全彩版|彩漫版|officialcolor|colorized)', '', s)
    return s.strip() or str(text or '').strip().lower()


def embed_text(text, dim=DIM):
    """Deterministic L2-normalized local hashing embedding (CJK bigram + word tokens).
    Zero API cost, fast, works offline for identity, plot, and tag similarity."""
    s = str(text or '').lower().strip()
    vec = [0.0] * dim
    if not s:
        return vec
    # Word tokens (English/numbers/kanji runs)
    for tok in re.findall(r'[a-z0-9]+|[\u4e00-\u9fff\u3040-\u30ff]+', s):
        if len(tok) >= 2:
            h = int(hashlib.blake2b(tok.encode('utf-8'), digest_size=8).hexdigest(), 16)
            vec[h % dim] += 1.5
        # Character bigrams for CJK substring recall
        if re.search(r'[\u4e00-\u9fff\u3040-\u30ff]', tok):
            for i in range(max(1, len(tok) - 1)):
                bg = tok[i : i + 2]
                h = int(hashlib.blake2b(bg.encode('utf-8'), digest_size=8).hexdigest(), 16)
                vec[h % dim] += 1.0
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [round(v / norm, 6) for v in vec]


def vec_literal(vec):
    return '[' + ','.join(f'{float(x):.6f}' for x in vec) + ']'


def init_schema():
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute('CREATE EXTENSION IF NOT EXISTS vector;')
            cur.execute('''
                CREATE TABLE IF NOT EXISTS works (
                    id TEXT PRIMARY KEY,
                    canonical_title TEXT NOT NULL,
                    norm_title TEXT NOT NULL,
                    author TEXT DEFAULT '',
                    summary TEXT DEFAULT '',
                    tags_json TEXT DEFAULT '[]',
                    cover TEXT DEFAULT '',
                    status TEXT DEFAULT 'unknown',
                    total_eps INTEGER DEFAULT 0,
                    score DOUBLE PRECISION DEFAULT 0,
                    r18 BOOLEAN DEFAULT FALSE,
                    bgm_id INTEGER,
                    created_at DOUBLE PRECISION NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_works_norm_title ON works(norm_title);

                CREATE TABLE IF NOT EXISTS work_aliases (
                    work_id TEXT NOT NULL REFERENCES works(id) ON DELETE CASCADE,
                    alias TEXT NOT NULL,
                    norm_alias TEXT NOT NULL,
                    PRIMARY KEY (work_id, norm_alias)
                );

                CREATE TABLE IF NOT EXISTS source_works (
                    source TEXT NOT NULL,
                    external_id TEXT NOT NULL,
                    work_id TEXT NOT NULL REFERENCES works(id) ON DELETE CASCADE,
                    title TEXT DEFAULT '',
                    url TEXT DEFAULT '',
                    updated_at DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY (source, external_id)
                );

                CREATE TABLE IF NOT EXISTS embeddings (
                    work_id TEXT NOT NULL REFERENCES works(id) ON DELETE CASCADE,
                    kind TEXT NOT NULL,
                    model TEXT NOT NULL,
                    vec vector(256) NOT NULL,
                    content_hash TEXT NOT NULL,
                    updated_at DOUBLE PRECISION NOT NULL,
                    PRIMARY KEY (work_id, kind)
                );

                CREATE TABLE IF NOT EXISTS reading_events (
                    id SERIAL PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    work_id TEXT NOT NULL,
                    title TEXT DEFAULT '',
                    source TEXT DEFAULT '',
                    author TEXT DEFAULT '',
                    tags_json TEXT DEFAULT '[]',
                    event_type TEXT NOT NULL,
                    weight DOUBLE PRECISION NOT NULL DEFAULT 1.0,
                    r18 BOOLEAN DEFAULT FALSE,
                    created_at DOUBLE PRECISION NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_user ON reading_events(user_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS user_interests (
                    user_id TEXT PRIMARY KEY,
                    explore_ratio DOUBLE PRECISION DEFAULT 0.2,
                    preferred_tags_json TEXT DEFAULT '[]',
                    excluded_tags_json TEXT DEFAULT '[]',
                    blocked_works_json TEXT DEFAULT '[]',
                    short_vec vector(256),
                    long_vec vector(256),
                    updated_at DOUBLE PRECISION NOT NULL
                );

                CREATE TABLE IF NOT EXISTS merge_history (
                    id SERIAL PRIMARY KEY,
                    keep_work_id TEXT NOT NULL,
                    merged_work_id TEXT NOT NULL,
                    reason TEXT DEFAULT '',
                    score DOUBLE PRECISION DEFAULT 0,
                    snapshot_json TEXT NOT NULL,
                    undone BOOLEAN DEFAULT FALSE,
                    created_at DOUBLE PRECISION NOT NULL
                );

                ALTER TABLE works ADD COLUMN IF NOT EXISTS popularity DOUBLE PRECISION DEFAULT 0;

                CREATE TABLE IF NOT EXISTS ai_tasks (
                    id SERIAL PRIMARY KEY,
                    task_type TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'done',
                    payload_json TEXT DEFAULT '{}',
                    created_at DOUBLE PRECISION NOT NULL
                );
            ''')
        conn.commit()


def upsert_work(
    title,
    source='',
    external_id='',
    author='',
    summary='',
    tags=None,
    cover='',
    status='unknown',
    total_eps=0,
    score=0,
    r18=False,
    bgm_id=None,
    work_id=None,
):
    title = str(title or '').strip()
    if not title:
        return ''
    norm = normalize_title(title)
    wid = work_id or ('w_' + hashlib.sha256(norm.encode('utf-8')).hexdigest()[:16])
    tags = [str(t).strip() for t in (tags or []) if str(t).strip()][:20]
    now = time.time()

    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                '''
                INSERT INTO works (id, canonical_title, norm_title, author, summary, tags_json, cover, status, total_eps, score, r18, bgm_id, created_at, updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                ON CONFLICT (id) DO UPDATE SET
                    author = CASE WHEN EXCLUDED.author <> '' THEN EXCLUDED.author ELSE works.author END,
                    summary = CASE WHEN EXCLUDED.summary <> '' THEN EXCLUDED.summary ELSE works.summary END,
                    tags_json = CASE WHEN EXCLUDED.tags_json <> '[]' THEN EXCLUDED.tags_json ELSE works.tags_json END,
                    cover = CASE WHEN EXCLUDED.cover <> '' THEN EXCLUDED.cover ELSE works.cover END,
                    status = CASE WHEN EXCLUDED.status <> 'unknown' THEN EXCLUDED.status ELSE works.status END,
                    total_eps = GREATEST(works.total_eps, EXCLUDED.total_eps),
                    score = GREATEST(works.score, EXCLUDED.score),
                    bgm_id = COALESCE(EXCLUDED.bgm_id, works.bgm_id),
                    updated_at = EXCLUDED.updated_at
            ''',
                (
                    wid,
                    title,
                    norm,
                    author or '',
                    summary or '',
                    json.dumps(tags, ensure_ascii=False),
                    cover or '',
                    status,
                    int(total_eps or 0),
                    float(score or 0),
                    bool(r18),
                    bgm_id,
                    now,
                    now,
                ),
            )

            cur.execute(
                'INSERT INTO work_aliases (work_id, alias, norm_alias) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',
                (wid, title, norm),
            )
            if source and external_id:
                cur.execute(
                    '''
                    INSERT INTO source_works (source, external_id, work_id, title, updated_at)
                    VALUES (%s,%s,%s,%s,%s)
                    ON CONFLICT (source, external_id) DO UPDATE SET title=EXCLUDED.title, updated_at=EXCLUDED.updated_at
                ''',
                    (source, str(external_id), wid, title, now),
                )

            # Update embeddings if content changed
            for kind, content in (
                ('identity', f'{title} {author}'),
                ('plot', f'{title} {summary} {" ".join(tags)}'),
                ('tags', ' '.join(tags) or title),
            ):
                chash = hashlib.sha256(content.encode('utf-8')).hexdigest()[:16]
                cur.execute('SELECT content_hash FROM embeddings WHERE work_id=%s AND kind=%s', (wid, kind))
                row = cur.fetchone()
                if not row or row[0] != chash:
                    v = embed_text(content)
                    cur.execute(
                        '''
                        INSERT INTO embeddings (work_id, kind, model, vec, content_hash, updated_at)
                        VALUES (%s,%s,%s,%s::vector,%s,%s)
                        ON CONFLICT (work_id, kind) DO UPDATE SET vec=EXCLUDED.vec, content_hash=EXCLUDED.content_hash, updated_at=EXCLUDED.updated_at
                    ''',
                        (wid, kind, 'local-hash-256', vec_literal(v), chash, now),
                    )
        conn.commit()
    return wid


def semantic_search(query, kind='plot', limit=12, allow_r18=False):
    v = vec_literal(embed_text(query))
    with connect() as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            r18_sql = '' if allow_r18 else 'AND w.r18 = FALSE'
            cur.execute(
                f'''
                SELECT w.*, (1 - (e.vec <=> %s::vector)) AS similarity
                FROM embeddings e
                JOIN works w ON w.id = e.work_id
                WHERE e.kind = %s {r18_sql}
                ORDER BY e.vec <=> %s::vector ASC
                LIMIT %s
            ''',
                (v, kind, v, int(limit)),
            )
            rows = cur.fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d['tags'] = json.loads(d.pop('tags_json', '[]') or '[]')
        d['similarity'] = round(float(d.get('similarity') or 0) * 100, 1)
        out.append(d)
    return out


def sync_from_sqlite():
    """Safely read existing SQLite data into PostgreSQL + pgvector without altering SQLite."""
    init_schema()
    synced = {'summaries': 0, 'bgm_meta': 0, 'render_tasks': 0}

    # Queue contents are private. Preserve the legacy zero counter.
    _count_cached_summaries(synced)
    _index_bangumi_cache(synced)
    _index_library_favorites(synced)
    return synced


def _count_cached_summaries(synced):
    summary_path = DATA_DIR / 'summaries.sqlite'
    if summary_path.exists():
        try:
            with sqlite3.connect(summary_path, timeout=5) as c:
                # Summaries don't store titles separately unless joined; skip safely
                synced['summaries'] = c.execute('SELECT COUNT(*) FROM work_summaries').fetchone()[0]
        except Exception:
            pass


def _index_bangumi_cache(synced):
    metadata_path = DATA_DIR / 'work_meta.sqlite'
    if metadata_path.exists():
        try:
            with sqlite3.connect(metadata_path, timeout=5) as c:
                rows = c.execute('SELECT data FROM bgm_subject_cache').fetchall()
            for (raw,) in rows:
                subject = json.loads(raw or '{}')
                if not subject.get('id'):
                    continue
                title = (subject.get('name_cn') or subject.get('name') or '').strip()
                if not title:
                    continue
                upsert_work(
                    title=title,
                    source='bangumi',
                    external_id=str(subject['id']),
                    summary=subject.get('summary') or '',
                    tags=subject.get('tags') or [],
                    cover=subject.get('image') or '',
                    total_eps=subject.get('eps') or 0,
                    score=subject.get('score') or 0,
                    bgm_id=int(subject['id']),
                )
                synced['bgm_meta'] += 1
        except Exception:
            pass


def _index_library_favorites(synced):
    try:
        import app as main_app

        with main_app.db() as c:
            rows = c.execute('SELECT id, metadata FROM work_favorites').fetchall()
        fav_count = 0
        for favorite_row in rows:
            try:
                metadata = json.loads(main_app.unseal(favorite_row[1]))
                title = (metadata.get('title') or '').strip()
                if not title:
                    continue
                upsert_work(
                    title=title,
                    source=metadata.get('source') or '',
                    external_id=str(metadata.get('id') or favorite_row[0]),
                    author=metadata.get('author') or '',
                    tags=metadata.get('tags') or [],
                    cover=metadata.get('thumb') or metadata.get('cover') or '',
                    r18=bool(
                        metadata.get('r18')
                        or metadata.get('x_restrict')
                        or metadata.get('xRestrict')
                        or metadata.get('source') in ('jm', 'yandere')
                    ),
                )
                fav_count += 1
            except Exception:
                continue
        synced['favorites'] = fav_count
    except Exception:
        pass
