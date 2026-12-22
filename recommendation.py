import math, random
from collections import deque

"""X For You-inspired deterministic recommendation pipeline (no Grok inference)."""
import json
import time
import math
import re
from collections import Counter
from flask import jsonify, request, session
import vector_engine as ve

EVENT_WEIGHTS = {
    'like': 10.0,
    'favorite': 8.0,
    'binge': 7.0,
    'complete': 6.0,
    'download': 5.0,
    'follow': 5.0,
    'revisit': 4.0,
    'half_read': 3.0,
    'dwell': 1.0,
    'read_dwell': 3.5,
    'view_dwell': 2.0,
    'section_dwell': 1.5,
    'click': 0.3,
    'dislike': -8.0,
    'block': -20.0,
}


def register(app):
    @app.post('/api/behavior/event')
    def record_event():
        b = request.get_json(silent=True) or {}
        etype = str(b.get('event_type') or 'click').strip()
        if etype not in EVENT_WEIGHTS:
            raise ValueError('未知行为类型')
        title = str(b.get('title') or '').strip()[:150]
        if not title:
            return jsonify(ok=False)
        uid = _uid()
        source = str(b.get('source') or '')[:40]
        author = str(b.get('author') or '')[:100]
        tags = _list(b.get('tags'))[:30] if isinstance(b.get('tags'), list) else []
        r18 = bool(b.get('r18'))
        external_id = str(b.get('work_id') or '')[:160]
        canonical_id = str(b.get('id') or (external_id if not source else ''))[:160]
        if etype == 'section_dwell' or title.startswith(('site:', 'rank:')):
            wid = ''
        else:
            known = _known_work(source, external_id, canonical_id, title)
            if known:
                wid, title = known['id'], known['canonical_title']
                author, tags = known['author'] or author, _list(known['tags_json']) or tags
                r18 = r18 or bool(known['r18'])
            else:
                wid = ve.upsert_work(
                    title=title,
                    source=source,
                    external_id=external_id,
                    author=author,
                    tags=tags,
                    cover=str(b.get('cover') or ''),
                    r18=r18,
                )
        with ve.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    'INSERT INTO reading_events (user_id, work_id, title, source, author, tags_json, event_type, weight, r18, created_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)',
                    (
                        uid,
                        wid,
                        title,
                        source,
                        author,
                        json.dumps(tags, ensure_ascii=False),
                        etype,
                        round(
                            EVENT_WEIGHTS[etype]
                            * (
                                1.0
                                + min(
                                    3.0,
                                    math.log1p(
                                        max(0.0, min(600.0, float(b.get('dwell_seconds') or 0))) / 15.0
                                    ),
                                )
                            ),
                            2,
                        ),
                        r18,
                        time.time(),
                    ),
                )
                if etype == 'block':
                    cur.execute(
                        'INSERT INTO user_interests (user_id, updated_at) VALUES (%s,%s) ON CONFLICT DO NOTHING',
                        (uid, time.time()),
                    )
                    cur.execute(
                        'SELECT blocked_works_json FROM user_interests WHERE user_id=%s FOR UPDATE', (uid,)
                    )
                    bl = set(json.loads(cur.fetchone()[0] or '[]'))
                    bl.add(wid)
                    cur.execute(
                        'UPDATE user_interests SET blocked_works_json=%s, updated_at=%s WHERE user_id=%s',
                        (json.dumps(list(bl)), time.time(), uid),
                    )
            conn.commit()
        _update_user_vectors(uid)
        return jsonify(ok=True, work_id=wid)

    @app.get('/api/recommendations')
    def get_recs():
        allow_r18 = request.args.get('r18') == '1'
        return jsonify(
            _get_recommendations(
                _uid(), allow_r18=allow_r18, limit=12, refresh=request.args.get('refresh') == '1'
            )
        )

    @app.get('/api/interests')
    def get_interests():
        uid = _uid()
        with ve.connect() as conn:
            with conn.cursor(cursor_factory=ve.psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    'SELECT explore_ratio, preferred_tags_json, excluded_tags_json, blocked_works_json, updated_at FROM user_interests WHERE user_id=%s',
                    (uid,),
                )
                row = cur.fetchone()
        if not row:
            return jsonify(explore_ratio=0.2, preferred_tags=[], excluded_tags=[], blocked_count=0)
        return jsonify(
            explore_ratio=_ratio(row['explore_ratio']),
            preferred_tags=json.loads(row['preferred_tags_json'] or '[]'),
            excluded_tags=json.loads(row['excluded_tags_json'] or '[]'),
            blocked_count=len(json.loads(row['blocked_works_json'] or '[]')),
        )

    @app.post('/api/interests')
    def save_interests():
        b = request.get_json(silent=True) or {}
        uid = _uid()
        if b.get('clear'):
            with ve.connect() as conn:
                with conn.cursor() as cur:
                    cur.execute('DELETE FROM reading_events WHERE user_id=%s', (uid,))
                    cur.execute('DELETE FROM user_interests WHERE user_id=%s', (uid,))
                conn.commit()
            return jsonify(ok=True, cleared=True)
        explore = _ratio(b.get('explore_ratio', 0.2))
        pref_tags = _list(b.get('preferred_tags'))[:30]
        excl_tags = _list(b.get('excluded_tags'))[:30]
        with ve.connect() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    '''
                    INSERT INTO user_interests (user_id, explore_ratio, preferred_tags_json, excluded_tags_json, updated_at)
                    VALUES (%s,%s,%s,%s,%s)
                    ON CONFLICT (user_id) DO UPDATE SET
                        explore_ratio=CASE WHEN %s THEN EXCLUDED.explore_ratio ELSE user_interests.explore_ratio END,
                        preferred_tags_json=CASE WHEN %s THEN EXCLUDED.preferred_tags_json
                                                 ELSE user_interests.preferred_tags_json END,
                        excluded_tags_json=CASE WHEN %s THEN EXCLUDED.excluded_tags_json
                                                ELSE user_interests.excluded_tags_json END,
                        updated_at=EXCLUDED.updated_at
                ''',
                    (
                        uid,
                        explore,
                        json.dumps(pref_tags, ensure_ascii=False),
                        json.dumps(excl_tags, ensure_ascii=False),
                        time.time(),
                        'explore_ratio' in b,
                        'preferred_tags' in b,
                        'excluded_tags' in b,
                    ),
                )
            conn.commit()
        return jsonify(ok=True)


def _uid():
    return str(session.get('uid') if session.get('uid') is not None else '0')


def _update_user_vectors(user_id):
    now = time.time()
    short_cutoff = now - 7 * 86400
    with ve.connect() as conn:
        with conn.cursor(cursor_factory=ve.psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                'SELECT title, author, tags_json, weight, created_at FROM reading_events WHERE user_id=%s ORDER BY created_at DESC LIMIT 200',
                (user_id,),
            )
            evts = cur.fetchall()
            if not evts:
                return
            short_acc = [0.0] * ve.DIM
            long_acc = [0.0] * ve.DIM
            for ev in evts:
                w = float(ev['weight'] or 0)
                if w == 0:
                    continue
                tags = _list(ev['tags_json'])
                v = ve.embed_text(f"{ev['title']} {ev['author']} {' '.join(tags)}")
                age_days = max(0, now - ev['created_at']) / 86400
                long_weight = w * 0.5 ** (age_days / 90)
                short_weight = w * 0.5 ** (age_days / 3) if ev['created_at'] >= short_cutoff else 0
                for i in range(ve.DIM):
                    long_acc[i] += v[i] * long_weight
                    short_acc[i] += v[i] * short_weight

            def norm(vec):
                n = math.sqrt(sum(x * x for x in vec))
                return [round(x / n, 6) for x in vec] if n > 1e-9 else None

            lv = norm(long_acc)
            sv = norm(short_acc)
            cur.execute(
                """
                INSERT INTO user_interests (user_id, short_vec, long_vec, updated_at)
                VALUES (%s, %s::vector, %s::vector, %s)
                ON CONFLICT (user_id) DO UPDATE SET short_vec=EXCLUDED.short_vec,
                    long_vec=EXCLUDED.long_vec, updated_at=EXCLUDED.updated_at
            """,
                (user_id, ve.vec_literal(sv) if sv else None, ve.vec_literal(lv) if lv else None, now),
            )
        conn.commit()


def _list(raw):
    try:
        values = json.loads(raw) if isinstance(raw, str) else raw
    except (ValueError, TypeError):
        values = []
    return (
        [v.strip() for v in values if isinstance(v, str) and v.strip()] if isinstance(values, list) else []
    )


def _tags(raw):
    return {t.lower() for t in _list(raw)}


def _ratio(raw):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.2
    return max(0.0, min(1.0, value)) if math.isfinite(value) else 0.2


def _affinity(row):
    long, short = row.get('sim_long'), row.get('sim_short')
    if long is None:
        return float(short or 0)
    if short is None:
        return float(long)
    return 0.6 * float(long) + 0.4 * float(short)


def _base_score(row):
    """Independent ranking proxies; these are NOT predicted probabilities."""
    affinity = _affinity(row)
    preferred = min(3, int(row.get('preferred_hits') or 0))
    quality = max(0, min(10, float(row.get('score') or 0))) / 10
    popularity = max(0, float(row.get('popularity') or 0))
    popular = popularity / (popularity + 100)
    actions = set(row.get('positive_actions') or ())
    action_score = (
        0.10 * bool(actions & {'like', 'favorite', 'follow'})
        + 0.07 * bool(actions & {'complete', 'binge', 'download'})
        + 0.04 * bool(actions & {'half_read', 'revisit'})
    )
    dislike = row.get('last_feedback') == 'dislike'
    score = (
        0.65 * affinity + 0.12 * preferred + 0.14 * quality + 0.06 * popular + action_score - 0.60 * dislike
    )
    return score


def _series_key(title):
    # Existing schema has no series ID: only group titles carrying an explicit
    # trailing volume/season label, rather than guessing from shared words.
    return re.sub(
        r'\s*(?:[-:：]\s*)?(?:第\s*[0-9一二三四五六七八九十]+\s*[卷季部]|(?:vol(?:ume)?\.?|season|part)\s*[0-9]+)\s*$',
        '',
        title.lower(),
        flags=re.IGNORECASE,
    ).strip()


def _select(rows, limit, explore_ratio):
    candidates = {r['id']: r for r in rows if explore_ratio > 0 or r.get('in_relevance', True)}
    scores = {wid: _base_score(r) for wid, r in candidates.items()}
    authors, series = Counter(), Counter()

    def coords(row):
        return (
            (row.get('author') or '').strip().casefold(),
            ve.normalize_title(_series_key(row.get('canonical_title') or '')),
        )

    def order(row):
        author, family = coords(row)
        penalty = min(0.35, 0.12 * authors[author]) if author else 0
        penalty += min(0.40, 0.22 * series[family]) if family else 0
        return scores[row['id']] - penalty

    selected = []
    size = min(limit, len(candidates))
    # Keep at least the requested share when the novelty lane has enough
    # eligible items. Interleave rather than displaying a block of novelty.
    slots = int(size * explore_ratio + 0.5)
    used_explore = 0
    for i in range(size):
        scheduled = (i + 1) * slots // size > i * slots // size
        novel = [
            r for r in candidates.values() if r.get('in_explore') and r.get('last_feedback') != 'dislike'
        ]
        total_left = size - i
        # Protect the reserved pool when a preceding relevance slot would
        # consume the last works available for planned novelty slots.
        wanted = slots - used_explore
        novel_ids = {r['id'] for r in novel}
        exploit = (
            [r for wid, r in candidates.items() if wid not in novel_ids]
            if len(novel) <= wanted and wanted < total_left
            else []
        )
        exploring = bool(novel and (scheduled or wanted >= total_left))
        pool = novel if exploring else exploit or candidates.values()

        def key(r):
            relevance = order(r)
            if exploring:
                relevance += 0.30 * (1 - max(0, _affinity(r))) - 0.20 * bool(r.get('preferred_hits'))
            return relevance, r['id']

        winner = max(pool, key=key)
        candidates.pop(winner['id'])
        author, family = coords(winner)
        authors[author] += bool(author)
        series[family] += bool(family)
        used_explore += exploring
        selected.append((winner, exploring))
    return selected


# Every lane starts with the same eligibility set, *before* it takes top K.
# Explicit block and latest direct dislike are distinct: only block is a
# hard filter; dislike is a sizeable isolated penalty and excludes exploration.
_CANDIDATES_SQL = """
    WITH RECURSIVE merged(old_id, new_id, path) AS (
        SELECT mh.merged_work_id, mh.keep_work_id, ARRAY[mh.merged_work_id, mh.keep_work_id]
        FROM merge_history mh WHERE NOT mh.undone
        UNION ALL
        SELECT m.old_id, h.keep_work_id, m.path || h.keep_work_id
        FROM merged m JOIN merge_history h ON h.merged_work_id=m.new_id AND NOT h.undone
        WHERE NOT h.keep_work_id = ANY(m.path)
    ), canonical AS (
        SELECT DISTINCT ON (m.old_id) m.old_id, m.new_id
        FROM merged m JOIN works w ON w.id=m.new_id
        ORDER BY m.old_id, cardinality(m.path) DESC, m.new_id
    ), recent AS (
        SELECT * FROM reading_events WHERE user_id=%(uid)s
        ORDER BY created_at DESC, id DESC LIMIT 500
    ), actions AS (
        SELECT COALESCE(c.new_id, r.work_id) AS work_id,
               ARRAY_AGG(DISTINCT r.event_type) FILTER (WHERE r.weight > 0) AS positive_actions
        FROM recent r LEFT JOIN canonical c ON c.old_id=r.work_id GROUP BY 1
    ), feedback AS (
        SELECT DISTINCT ON (COALESCE(c.new_id, r.work_id))
               COALESCE(c.new_id, r.work_id) AS work_id, r.event_type AS last_feedback
        FROM reading_events r LEFT JOIN canonical c ON c.old_id=r.work_id
        WHERE r.user_id=%(uid)s AND r.event_type IN ('like','favorite','follow','dislike')
        ORDER BY COALESCE(c.new_id, r.work_id), r.created_at DESC, r.id DESC
    ), blocked AS (
        SELECT COALESCE(c.new_id, b.id) AS id
        FROM UNNEST(%(blocked)s::text[]) AS b(id)
        LEFT JOIN canonical c ON c.old_id=b.id
    ), eligible AS (
        SELECT w.*, interest.preferred_hits, a.positive_actions, f.last_feedback,
               1 - (e.vec <=> ui.long_vec) AS sim_long,
               CASE WHEN EXISTS (SELECT 1 FROM recent WHERE created_at >= %(short_cutoff)s)
               THEN 1 - (e.vec <=> ui.short_vec) END AS sim_short
        FROM works w
        LEFT JOIN embeddings e ON e.work_id=w.id AND e.kind='plot'
        LEFT JOIN user_interests ui ON ui.user_id=%(uid)s
        LEFT JOIN actions a ON a.work_id=w.id
        LEFT JOIN feedback f ON f.work_id=w.id
        CROSS JOIN LATERAL (
            SELECT COUNT(DISTINCT lower(trim(tag))) FILTER (
                       WHERE lower(trim(tag)) = ANY(%(preferred)s::text[])) AS preferred_hits,
                   BOOL_OR(lower(trim(tag)) = ANY(%(excluded)s::text[])) AS rejected
            FROM jsonb_array_elements_text(COALESCE(NULLIF(w.tags_json, ''), '[]')::jsonb) AS t(tag)
        ) interest
        WHERE (%(allow_r18)s OR w.r18 IS FALSE)
          AND NOT COALESCE(interest.rejected, FALSE)
          AND NOT EXISTS (SELECT 1 FROM blocked b WHERE b.id=w.id)
    ), lanes AS (
        SELECT id, 'long' AS lane FROM (
            SELECT id FROM eligible WHERE sim_long IS NOT NULL
            ORDER BY sim_long DESC, id LIMIT %(cap)s
        ) l
        UNION ALL
        SELECT id, 'short' FROM (
            SELECT id FROM eligible WHERE sim_short IS NOT NULL
            ORDER BY sim_short DESC, id LIMIT %(cap)s
        ) s
        UNION ALL
        SELECT id, 'preferred' FROM (
            SELECT id FROM eligible WHERE preferred_hits > 0
            ORDER BY preferred_hits DESC, score DESC NULLS LAST, id LIMIT %(cap)s
        ) p
        UNION ALL
        SELECT id, 'popular' FROM (
            SELECT id FROM eligible ORDER BY popularity DESC NULLS LAST,
                score DESC NULLS LAST, updated_at DESC, id LIMIT %(cap)s
        ) pop
        UNION ALL
        SELECT id, 'explore' FROM (
            SELECT id FROM eligible WHERE coalesce(last_feedback, '') <> 'dislike'
                AND NOT (coalesce(positive_actions, ARRAY[]::text[]) && ARRAY['like','favorite','follow','complete','binge','revisit'])
            ORDER BY (preferred_hits > 0), Greatest(COALESCE(sim_short, 0), COALESCE(sim_long, 0)),
                score DESC NULLS LAST, updated_at DESC, id LIMIT %(cap)s
        ) ex
    ), unique_candidates AS (
        SELECT id, bool_or(lane='explore') AS in_explore,
               bool_or(lane<>'explore') AS in_relevance FROM lanes GROUP BY id
    )
    SELECT e.*, u.in_explore, u.in_relevance FROM unique_candidates u JOIN eligible e ON e.id=u.id
"""


_RECENT_SHOWN = {}  # user_id -> deque(maxlen=48)


def _user_tag_weights(cur, user_id):
    cur.execute(
        "SELECT tags_json, weight, created_at FROM reading_events WHERE user_id=%s AND created_at > %s ORDER BY created_at DESC LIMIT 200",
        (user_id, time.time() - 30 * 86400),
    )
    now = time.time()
    tw = {}
    for row in cur.fetchall():
        tags = _list(row.get("tags_json") if isinstance(row, dict) else row[0])
        w = float((row.get("weight") if isinstance(row, dict) else row[1]) or 1.0)
        ts = float((row.get("created_at") if isinstance(row, dict) else row[2]) or now)
        decay = math.exp(-max(0.0, now - ts) / (14 * 86400))
        for t in tags:
            k = t.strip().lower()
            if k:
                tw[k] = tw.get(k, 0.0) + w * decay
    if not tw:
        return {}
    mx = max(abs(v) for v in tw.values()) or 1.0
    return {k: v / mx for k, v in tw.items()}


def _get_recommendations(user_id, allow_r18=False, limit=12, refresh=False):
    rows, explore_ratio, tag_weights, personalized = _recommendation_candidates(user_id, allow_r18, limit)
    recent = _RECENT_SHOWN.setdefault(user_id, deque(maxlen=48))
    recent_set = set(recent)
    jitter_amp = 0.24 if refresh else 0.12

    ranked = _rank_candidates(rows, tag_weights, personalized, recent_set, jitter_amp)
    picked = _select_series(ranked, limit, explore_ratio)
    out = []
    for r, exploring in picked:
        recent.append(r['id'])
        tags = _list(r.get('tags_json'))
        mtags = r.get('_matched_tags') or []
        if exploring:
            reason = '换换口味 · 探索发现'
        elif mtags:
            reason = '标签权重匹配：' + '、'.join(mtags)
        elif r.get('preferred_hits'):
            reason = '符合你设定的偏好标签'
        elif r.get('sim_long') is not None or r.get('sim_short') is not None:
            reason = '结合近期停留与阅读偏好'
        else:
            reason = '全站高分精选'
        match = (
            round(100 * max(0.55, min(0.99, _affinity(r) + (0.12 if mtags else 0))))
            if personalized
            else round(min(98, 62 + float(r.get('score') or 0) * 4))
        )
        out.append(
            {
                'id': r['id'],
                'title': r['canonical_title'],
                'author': r['author'],
                'cover': r['cover'],
                'tags': tags[:6],
                'score': r['score'],
                'status': r['status'],
                'match': match,
                'reason': reason,
                'exploration': exploring,
                'r18': bool(r.get('r18')),
            }
        )
    return {'items': out, 'personalized': personalized, 'explore_ratio': explore_ratio}


def _known_work(source, external_id, canonical_id, title):
    """Use the catalog identity without rewriting metadata on feedback."""
    with ve.connect() as conn:
        with conn.cursor(cursor_factory=ve.psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                """
                WITH RECURSIVE keys(id, path) AS (
                    SELECT %(id)s::text, ARRAY[%(id)s::text]
                    WHERE %(id)s <> ''
                    UNION ALL
                    SELECT m.keep_work_id, k.path || m.keep_work_id
                    FROM keys k JOIN merge_history m ON m.merged_work_id=k.id AND NOT m.undone
                    WHERE NOT m.keep_work_id = ANY(k.path)
                ), matches AS (
                    SELECT id, 1 AS priority FROM keys
                    UNION ALL
                    SELECT work_id, 0 FROM source_works
                    WHERE source=%(source)s AND external_id=%(external_id)s
                    UNION ALL
                    SELECT min(work_id), 2 FROM work_aliases
                    WHERE norm_alias=%(norm)s HAVING count(*)=1
                )
                SELECT w.id, w.canonical_title, w.author, w.tags_json, w.r18
                FROM matches m JOIN works w ON w.id=m.id
                ORDER BY m.priority, w.id LIMIT 1
            """,
                {
                    'id': canonical_id,
                    'source': source,
                    'external_id': external_id,
                    'norm': ve.normalize_title(title),
                },
            )
            return cur.fetchone()


def _recommendation_candidates(user_id, allow_r18, limit):
    with ve.connect() as conn:
        with conn.cursor(cursor_factory=ve.psycopg2.extras.RealDictCursor) as cur:
            cur.execute('SELECT * FROM user_interests WHERE user_id=%s', (user_id,))
            pref = cur.fetchone() or {}
            preferred = sorted(_tags(pref.get('preferred_tags_json')))
            explore_ratio = _ratio(pref.get('explore_ratio'))
            tag_weights = _user_tag_weights(cur, user_id)
            personalized = bool(pref.get('long_vec') or pref.get('short_vec') or preferred or tag_weights)
            cur.execute(
                _CANDIDATES_SQL,
                {
                    'uid': user_id,
                    'allow_r18': allow_r18,
                    'blocked': _list(pref.get('blocked_works_json')),
                    'preferred': preferred,
                    'excluded': sorted(_tags(pref.get('excluded_tags_json'))),
                    'short_cutoff': time.time() - 7 * 86400,
                    'cap': max(120, limit * 10),
                },
            )
            rows = cur.fetchall()
    return rows, explore_ratio, tag_weights, personalized


def _rank_candidates(rows, tag_weights, personalized, recent_set, jitter_amp):
    ranked = []
    for candidate in rows:
        cover = str(candidate.get('cover') or '').strip()
        if not cover:
            continue
        # Exclude single-image booru/illustration items from manga reading recommendations
        author_lower = str(candidate.get('author') or '').strip().lower()
        tag_set = {t.strip().lower() for t in _list(candidate.get('tags_json'))}
        if (
            '/api/booru/' in cover
            or author_lower in ('danbooru', 'safebooru', 'yandere')
            or (
                tag_set & {'1girl', 'solo', 'highres', 'absurdres', 'blush', 'breasts'}
                and not (tag_set & {'manga', 'comic', '漫画'})
            )
        ):
            continue
        tags = _list(candidate.get('tags_json'))
        matched_tags = [
            (t, tag_weights[t.strip().lower()])
            for t in tags
            if t.strip().lower() in tag_weights and tag_weights[t.strip().lower()] > 0.08
        ]
        matched_tags.sort(key=lambda x: x[1], reverse=True)
        tag_boost = min(0.45, sum(v for _, v in matched_tags[:3]) * 0.22)
        base = (
            _affinity(candidate)
            if personalized
            else min(0.95, 0.55 + float(candidate.get('score') or 0) * 0.04)
        )
        fatigue = -0.55 if candidate['id'] in recent_set else 0.0
        dyn_score = base + tag_boost + fatigue + random.uniform(0.0, jitter_amp)
        candidate['_dyn_score'] = dyn_score
        candidate['_matched_tags'] = [t for t, _ in matched_tags[:2]]
        ranked.append(candidate)

    ranked.sort(key=lambda x: x['_dyn_score'], reverse=True)
    return ranked


def _select_series(ranked, limit, explore_ratio):
    # Pick diverse top items (avoid repeating same author/series in one batch)
    picked = []
    seen_series = set()
    explore_count = max(2, int(round(limit * explore_ratio)))
    main_count = max(1, limit - explore_count)
    for candidate in ranked:
        if len(picked) >= main_count:
            break
        series_key = _series_key(candidate.get('canonical_title') or '')
        if series_key in seen_series:
            continue
        seen_series.add(series_key)
        picked.append((candidate, False))

    # Exploration slice from fresh/mid-tier pool
    explore_pool = [
        candidate
        for candidate in ranked[main_count:]
        if _series_key(candidate.get('canonical_title') or '') not in seen_series
    ]
    random.shuffle(explore_pool)
    for candidate in explore_pool:
        if len(picked) >= limit:
            break
        series_key = _series_key(candidate.get('canonical_title') or '')
        if series_key in seen_series:
            continue
        seen_series.add(series_key)
        picked.append((candidate, True))

    return picked
