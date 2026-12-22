import math

"""AI multi-site metadata deduplication engine with merge history & undo."""
import json
import time
from flask import jsonify, request, session
import vector_engine as ve


def register(app):
    @app.get('/api/dedup/candidates')
    def dedup_candidates():
        if not _is_admin():
            return jsonify(error='仅管理员可访问去重中心'), 403
        return jsonify(items=find_duplicate_candidates())

    @app.post('/api/dedup/merge')
    def dedup_merge():
        if not _is_admin():
            return jsonify(error='仅管理员可操作'), 403
        b = request.get_json(silent=True) or {}
        hid = merge_works(
            str(b.get('keep_id') or ''),
            str(b.get('merge_id') or ''),
            reason=str(b.get('reason') or 'manual'),
            score=float(b.get('score') or 0),
        )
        return jsonify(ok=True, history_id=hid)

    @app.post('/api/dedup/undo/<int:hid>')
    def dedup_undo(hid):
        if not _is_admin():
            return jsonify(error='仅管理员可操作'), 403
        undo_merge(hid)
        return jsonify(ok=True)


def _is_admin():
    role = session.get('role')
    return role is None or role == 'admin'


def _jaccard(a, b):
    sa, sb = set(a), set(b)
    if not sa or not sb:
        return 0.0
    return len(sa & sb) / len(sa | sb)


def find_duplicate_candidates(min_score=65, limit=30):
    with ve.connect() as conn:
        with conn.cursor(cursor_factory=ve.psycopg2.extras.RealDictCursor) as cur:
            cur.execute('''
                SELECT w1.id AS id1, w1.canonical_title AS t1, w1.author AS a1, w1.summary AS s1, w1.tags_json AS tg1,
                       w2.id AS id2, w2.canonical_title AS t2, w2.author AS a2, w2.summary AS s2, w2.tags_json AS tg2,
                       (1 - (e1.vec <=> e2.vec)) AS vec_sim
                FROM embeddings e1
                JOIN embeddings e2 ON e1.kind = 'identity' AND e2.kind = 'identity' AND e1.work_id < e2.work_id
                JOIN works w1 ON w1.id = e1.work_id
                JOIN works w2 ON w2.id = e2.work_id
                WHERE (1 - (e1.vec <=> e2.vec)) >= 0.55
                ORDER BY vec_sim DESC
                LIMIT 100
            ''')
            rows = cur.fetchall()

    out = []
    for r in rows:
        t1, t2 = ve.normalize_title(r['t1']), ve.normalize_title(r['t2'])
        raw_sim = float(r['vec_sim']) if r['vec_sim'] is not None else 0.0
        if not math.isfinite(raw_sim):
            continue
        title_score = 100 if t1 == t2 else round(raw_sim * 100)
        author_match = (
            100 if (r['a1'] and r['a2'] and r['a1'].strip().lower() == r['a2'].strip().lower()) else 0
        )
        tag_sim = _jaccard(json.loads(r['tg1'] or '[]'), json.loads(r['tg2'] or '[]')) * 100
        combined = round(title_score * 0.55 + author_match * 0.25 + tag_sim * 0.20, 1)
        if combined >= min_score:
            out.append(
                {
                    'keep_id': r['id1'],
                    'keep_title': r['t1'],
                    'keep_author': r['a1'],
                    'merge_id': r['id2'],
                    'merge_title': r['t2'],
                    'merge_author': r['a2'],
                    'score': combined,
                    'action': (
                        'auto_merge_ready'
                        if combined >= 95
                        else ('ai_review' if combined >= 80 else 'suspect')
                    ),
                }
            )
    out.sort(key=lambda x: x['score'], reverse=True)
    return out[:limit]


def merge_works(keep_id, merge_id, reason='manual', score=0.0):
    if keep_id == merge_id:
        raise ValueError('不能合并同一作品')
    with ve.connect() as conn:
        with conn.cursor(cursor_factory=ve.psycopg2.extras.RealDictCursor) as cur:
            cur.execute('SELECT * FROM works WHERE id=%s', (merge_id,))
            src = cur.fetchone()
            if not src:
                raise ValueError('待合并作品不存在')
            cur.execute('SELECT * FROM source_works WHERE work_id=%s', (merge_id,))
            src_links = [dict(x) for x in cur.fetchall()]
            snap = json.dumps({'work': dict(src), 'source_works': src_links}, ensure_ascii=False)

            cur.execute('UPDATE source_works SET work_id=%s WHERE work_id=%s', (keep_id, merge_id))
            cur.execute(
                'INSERT INTO work_aliases (work_id, alias, norm_alias) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING',
                (keep_id, src['canonical_title'], src['norm_title']),
            )
            cur.execute(
                'INSERT INTO merge_history (keep_work_id, merged_work_id, reason, score, snapshot_json, undone, created_at) VALUES (%s,%s,%s,%s,%s,FALSE,%s) RETURNING id',
                (keep_id, merge_id, reason, float(score), snap, time.time()),
            )
            hid = cur.fetchone()['id']
            cur.execute('DELETE FROM works WHERE id=%s', (merge_id,))
        conn.commit()
    return hid


def undo_merge(history_id):
    with ve.connect() as conn:
        with conn.cursor(cursor_factory=ve.psycopg2.extras.RealDictCursor) as cur:
            cur.execute('SELECT * FROM merge_history WHERE id=%s AND undone=FALSE', (int(history_id),))
            h = cur.fetchone()
            if not h:
                raise ValueError('合并记录不存在或已撤销')
            snap = json.loads(h['snapshot_json'])
            w = snap['work']
            cur.execute(
                '''
                INSERT INTO works (id, canonical_title, norm_title, author, summary, tags_json, cover, status, total_eps, score, r18, bgm_id, created_at, updated_at)
                VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING
            ''',
                (
                    w['id'],
                    w['canonical_title'],
                    w['norm_title'],
                    w['author'],
                    w['summary'],
                    w['tags_json'],
                    w['cover'],
                    w['status'],
                    w['total_eps'],
                    w['score'],
                    w['r18'],
                    w['bgm_id'],
                    w['created_at'],
                    w['updated_at'],
                ),
            )
            for sl in snap.get('source_works', []):
                cur.execute(
                    'UPDATE source_works SET work_id=%s WHERE source=%s AND external_id=%s',
                    (w['id'], sl['source'], sl['external_id']),
                )
            cur.execute('UPDATE merge_history SET undone=TRUE WHERE id=%s', (int(history_id),))
        conn.commit()
    return True
