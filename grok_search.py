import search_intent
import time

"""Unified multi-site, multi-mode parallel search & personalized ranker."""
import re
import math
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
import requests
from flask import jsonify, request, session
from flask.sessions import SecureCookieSessionInterface
import vector_engine as ve

_flask_app = None
R18_SITES = {'jm', 'yandere'}
UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', re.I)
DIGITS_RE = re.compile(r'^\d{3,12}$')

SITE_NAMES = {
    'mangadex': 'MangaDex',
    'komiic': 'Komiic',
    'copymanga': '拷贝漫画',
    'baozimh': '包子漫画',
    'yymanhua': 'YY漫画',
    'dongman': '动漫啦',
    'dm5': 'DM5 动漫屋',
    'lezhin': 'Lezhin US',
    'pixiv': 'Pixiv',
    'danbooru': 'Danbooru',
    'safebooru': 'Safebooru',
    'yandere': 'Yande.re',
    'jm': 'JMComic',
}


def register(app):
    global _flask_app
    _flask_app = app

    @app.post('/api/search/grok')
    def grok_search():
        b = request.get_json(silent=True) or {}
        q = str(b.get('q') or '').strip()[:120]
        if not q:
            return jsonify(items=[], sites=[], total=0)
        mode = str(b.get('mode') or 'all').strip()
        if mode not in ('all', 'title', 'author', 'tag', 'id'):
            mode = 'all'
        allow_r18 = bool(b.get('r18')) and (session.get('role') in (None, 'admin'))
        sort_by = str(b.get('sort') or 'grok').strip()
        uid = str(session.get('uid') if session.get('uid') is not None else '0')
        cookie = _cookie()

        intent_info = search_intent.parse_intent(q, mode)
        search_q = intent_info["search_q"]
        tasks = _build_tasks(search_q, mode, allow_r18)
        raw_hits, bgm_map = _collect_search_hits(tasks, cookie, allow_r18, search_q)
        q_vec = ve.embed_text(q)
        short_v, long_v, excl_tags, blocked_ids = _get_user_profile(uid)
        merged, site_counts = _merge_search_hits(raw_hits, excl_tags)
        scored = _score_search_hits(
            merged, q, q_vec, long_v, short_v, intent_info, bgm_map, search_q, sort_by
        )
        final_list = _diversify_sources(scored)
        site_list = [
            {'id': sid, 'name': SITE_NAMES.get(sid, sid), 'count': cnt}
            for sid, cnt in sorted(site_counts.items(), key=lambda kv: kv[1], reverse=True)
        ]
        return jsonify(items=final_list, sites=site_list, total=len(final_list), mode=mode)

    @app.get('/api/search/site-page')
    def search_site_page():
        sid = str(request.args.get('site') or '').strip().lower()
        q = str(request.args.get('q') or '').strip()[:120]
        mode = str(request.args.get('mode') or 'all').strip()
        try:
            page = max(1, min(100, int(request.args.get('page') or 1)))
        except Exception:
            page = 1
        allow_r18 = str(request.args.get('r18') or '') in ('1', 'true', 'True')
        if not sid or not q:
            return jsonify(items=[], page=page, more=False)
        if sid in R18_SITES and not allow_r18:
            return jsonify(items=[], page=page, more=False)
        cookie = request.headers.get('Cookie', '')
        tasks = _build_tasks(q, mode, allow_r18)
        matched = [t for t in tasks if t[0] == sid]
        if not matched:
            return jsonify(items=[], page=page, more=False)
        _, sname, path, params = matched[0]
        params = dict(params)
        params['page'] = page
        try:
            r = requests.get(
                'http://127.0.0.1:8080' + path, params=params, headers={'Cookie': cookie}, timeout=(3, 10)
            )
            if r.status_code == 202:
                deadline = time.monotonic() + 8.0
                while r.status_code == 202 and time.monotonic() < deadline:
                    time.sleep(0.35)
                    r = requests.get(
                        'http://127.0.0.1:8080' + path,
                        params=params,
                        headers={'Cookie': cookie},
                        timeout=(3, 10),
                    )
            if r.status_code != 200:
                return jsonify(items=[], page=page, more=False, error=f'站点返回 {r.status_code}')
            d = r.json()
            raw = list(d.get('items') or [])
            if not raw and d.get('authors') and sid == 'pixiv':
                for au in (d.get('authors') or [])[:3]:
                    aid = str(au.get('id') or '')
                    if not aid:
                        continue
                    ar = requests.get(
                        'http://127.0.0.1:8080/api/search',
                        params={'q': aid, 'mode': 'authorId', 'page': page},
                        headers={'Cookie': cookie},
                        timeout=(3, 8),
                    )
                    if ar.status_code == 200:
                        raw.extend(ar.json().get('items') or [])
            out = []
            for x in raw:
                if not allow_r18 and (
                    x.get('r18')
                    or x.get('xRestrict')
                    or x.get('x_restrict')
                    or x.get('contentRating') in ('erotica', 'pornographic')
                ):
                    continue
                title = str(x.get('title') or '').strip()
                if not title:
                    continue
                wid = str(x.get('id') or '')
                thumb = str(
                    x.get('thumb')
                    or x.get('cover')
                    or (('/api/jm-cover/' + wid) if sid == 'jm' and wid else '')
                )
                out.append(
                    {
                        'id': wid,
                        'title': title,
                        'author': str(x.get('author') or ''),
                        'authorId': str(x.get('authorId') or ''),
                        'thumb': thumb,
                        'tags': [str(t).strip() for t in (x.get('tags') or []) if str(t).strip()][:8],
                        'source': sid,
                        'source_name': sname,
                        'slug': str(x.get('slug') or ''),
                        'url': str(x.get('url') or ''),
                        'grok_score': 100,
                        'source_count': 1,
                        'sources': [
                            {
                                'id': sid,
                                'name': sname,
                                'work_id': wid,
                                'slug': str(x.get('slug') or ''),
                                'url': str(x.get('url') or ''),
                            }
                        ],
                    }
                )
            more = bool(d.get('more')) if 'more' in d else (len(out) >= 12)
            return jsonify(items=out, page=page, more=more, site=sid, site_name=sname)
        except Exception as e:
            return jsonify(items=[], page=page, more=False, error=str(e))


def _build_tasks(q, mode, allow_r18):
    """Build per-site native search requests matching each site's supported modes."""
    is_num = bool(DIGITS_RE.fullmatch(q))
    is_uuid = bool(UUID_RE.fullmatch(q))
    tasks = []

    def add(sid, path, params):
        if not allow_r18 and sid in R18_SITES:
            return
        tasks.append((sid, SITE_NAMES.get(sid, sid), path, params))

    if mode == 'id':
        if is_uuid:
            add('mangadex', '/api/mangadex/search', {'q': q, 'mode': 'id', 'page': 1})
        if is_num:
            add('pixiv', '/api/search', {'q': q, 'mode': 'id', 'page': 1})
            add(
                'danbooru',
                '/api/booru/danbooru/search',
                {'q': q, 'mode': 'id', 'page': 1, **({'r18': '1'} if allow_r18 else {})},
            )
            add('safebooru', '/api/booru/safebooru/search', {'q': q, 'mode': 'id', 'page': 1})
            add(
                'yandere',
                '/api/booru/yandere/search',
                {'q': q, 'mode': 'id', 'page': 1, **({'r18': '1'} if allow_r18 else {})},
            )
            add('jm', '/api/jm-search', {'q': q, 'mode': 'id', 'page': 1})
        return tasks

    if mode == 'author':
        add('mangadex', '/api/mangadex/search', {'q': q, 'mode': 'author', 'page': 1})
        add('pixiv', '/api/search', {'q': q, 'mode': 'author', 'page': 1})
        add('komiic', '/api/komiic/search', {'q': q})
        add('copymanga', '/api/copy/search', {'q': q, 'page': 1})
        add('baozimh', '/api/bao/search', {'q': q})
        add('yymanhua', '/api/yy/search', {'q': q})
        add('dongman', '/api/dong/search', {'q': q})
        add('dm5', '/api/dm5/search', {'q': q})
        add('lezhin', '/api/lezhin/search', {'q': q})
        add('jm', '/api/jm-search', {'q': q, 'mode': 'author', 'page': 1})
        return tasks

    if mode == 'tag':
        add('mangadex', '/api/mangadex/search', {'q': q, 'mode': 'tag', 'page': 1})
        add('pixiv', '/api/search', {'q': q, 'mode': 'tag', 'page': 1})
        add(
            'danbooru',
            '/api/booru/danbooru/search',
            {'q': q, 'mode': 'tag', 'page': 1, **({'r18': '1'} if allow_r18 else {})},
        )
        add('safebooru', '/api/booru/safebooru/search', {'q': q, 'mode': 'tag', 'page': 1})
        add(
            'yandere',
            '/api/booru/yandere/search',
            {'q': q, 'mode': 'tag', 'page': 1, **({'r18': '1'} if allow_r18 else {})},
        )
        add('jm', '/api/jm-search', {'q': q, 'mode': 'tag', 'page': 1})
        return tasks

    if mode == 'title':
        add('mangadex', '/api/mangadex/search', {'q': q, 'mode': 'title', 'page': 1})
        add('komiic', '/api/komiic/search', {'q': q})
        add('copymanga', '/api/copy/search', {'q': q, 'page': 1})
        add('baozimh', '/api/bao/search', {'q': q})
        add('yymanhua', '/api/yy/search', {'q': q})
        add('dongman', '/api/dong/search', {'q': q})
        add('dm5', '/api/dm5/search', {'q': q})
        add('lezhin', '/api/lezhin/search', {'q': q})
        add('pixiv', '/api/search', {'q': q, 'mode': 'title', 'page': 1})
        add('jm', '/api/jm-search', {'q': q, 'mode': 'work', 'page': 1})
        return tasks

    # mode == 'all': search ALL sites AND ALL matching categories together!
    add('mangadex', '/api/mangadex/search', {'q': q, 'mode': 'id' if is_uuid else 'title', 'page': 1})
    if not is_uuid and not is_num:
        add('mangadex', '/api/mangadex/search', {'q': q, 'mode': 'author', 'page': 1})
    add('komiic', '/api/komiic/search', {'q': q})
    add('copymanga', '/api/copy/search', {'q': q, 'page': 1})
    add('baozimh', '/api/bao/search', {'q': q})
    add('yymanhua', '/api/yy/search', {'q': q})
    add('dongman', '/api/dong/search', {'q': q})
    add('dm5', '/api/dm5/search', {'q': q})
    add('lezhin', '/api/lezhin/search', {'q': q})
    add('pixiv', '/api/search', {'q': q, 'mode': 'id' if is_num else 'title', 'page': 1})
    if not is_num and not is_uuid:
        add('pixiv', '/api/search', {'q': q, 'mode': 'author', 'page': 1})
    add(
        'danbooru',
        '/api/booru/danbooru/search',
        {'q': q, 'mode': 'id' if is_num else 'tag', 'page': 1, **({'r18': '1'} if allow_r18 else {})},
    )
    add('safebooru', '/api/booru/safebooru/search', {'q': q, 'mode': 'id' if is_num else 'tag', 'page': 1})
    add(
        'yandere',
        '/api/booru/yandere/search',
        {'q': q, 'mode': 'id' if is_num else 'tag', 'page': 1, **({'r18': '1'} if allow_r18 else {})},
    )
    add('jm', '/api/jm-search', {'q': q, 'mode': 'id' if is_num else 'site', 'page': 1})
    return tasks


def _cookie():
    ser = SecureCookieSessionInterface().get_signing_serializer(_flask_app)
    return 'session=' + ser.dumps(
        {
            'logged': True,
            'csrf': 'gs',
            'role': session.get('role') or 'admin',
            'username': session.get('username') or 'admin',
            'uid': session.get('uid') or 0,
        }
    )


def _cos(a, b):
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na <= 1e-9 or nb <= 1e-9:
        return 0.0
    v = dot / (na * nb)
    return v if math.isfinite(v) else 0.0


def _parse_pg_vec(v):
    if not v:
        return None
    if isinstance(v, (list, tuple)):
        return [float(x) for x in v]
    s = str(v).strip().strip('[]')
    if not s:
        return None
    try:
        return [float(x) for x in s.split(',')]
    except Exception:
        return None


def _get_user_profile(uid):
    try:
        with ve.connect() as conn:
            with conn.cursor(cursor_factory=ve.psycopg2.extras.RealDictCursor) as cur:
                cur.execute(
                    'SELECT short_vec, long_vec, excluded_tags_json, blocked_works_json FROM user_interests WHERE user_id=%s',
                    (uid,),
                )
                row = cur.fetchone()
        if not row:
            return None, None, set(), set()
        return (
            _parse_pg_vec(row.get('short_vec')),
            _parse_pg_vec(row.get('long_vec')),
            {t.lower() for t in json.loads(row.get('excluded_tags_json') or '[]')},
            set(json.loads(row.get('blocked_works_json') or '[]')),
        )
    except Exception:
        return None, None, set(), set()


def _query_relevance(q, title, author, tags, q_vec, item_vec):
    qn = ve.normalize_title(q)
    tn = ve.normalize_title(title)
    if not tn:
        return 0.0
    if qn == tn:
        lex = 1.0
    elif qn and qn in tn:
        lex = 0.86
    elif tn and tn in qn:
        lex = 0.72
    else:
        q_chars = set(qn)
        t_chars = set(tn)
        lex = (len(q_chars & t_chars) / max(1, len(q_chars))) * 0.65
    if q.lower() in str(author or '').lower():
        lex = max(lex, 0.85)
    vec_sim = max(0.0, _cos(q_vec, item_vec))
    return min(1.0, 0.65 * lex + 0.35 * vec_sim)


def _fetch_site(cookie, sid, sname, path, params):
    try:
        r = requests.get(
            'http://127.0.0.1:8080' + path, params=params, headers={'Cookie': cookie}, timeout=(2.5, 5.5)
        )
        if r.status_code == 202:
            deadline = time.monotonic() + 5.5
            while r.status_code == 202 and time.monotonic() < deadline:
                time.sleep(0.3)
                r = requests.get(
                    'http://127.0.0.1:8080' + path,
                    params=params,
                    headers={'Cookie': cookie},
                    timeout=(2.5, 5.5),
                )
        if r.status_code != 200:
            return sid, sname, []
        d = r.json()
        if d.get('pending'):
            return sid, sname, []
        items = list(d.get('items') or [])
        if not items and d.get('authors') and sid == 'pixiv':
            for au in (d.get('authors') or [])[:2]:
                aid = str(au.get('id') or '')
                if not aid:
                    continue
                try:
                    ar = requests.get(
                        'http://127.0.0.1:8080/api/search',
                        params={'q': aid, 'mode': 'authorId', 'page': 1},
                        headers={'Cookie': cookie},
                        timeout=(2.5, 5.0),
                    )
                    if ar.status_code == 200:
                        items.extend((ar.json().get('items') or [])[:20])
                except Exception:
                    pass
        return sid, sname, items[:40]
    except Exception:
        return sid, sname, []


def _collect_search_hits(tasks, cookie, allow_r18, search_q):
    raw_hits = []
    bgm_map = {}
    ex = ThreadPoolExecutor(max_workers=6)
    try:
        bgm_fut = ex.submit(search_intent.fetch_bangumi_ranking, search_q)
        futs = [
            ex.submit(_fetch_site, cookie, sid, sname, path, params) for sid, sname, path, params in tasks
        ]
        try:
            for f in as_completed(futs, timeout=6.5):
                try:
                    sid, sname, items = f.result()
                    for x in items:
                        if not allow_r18 and (
                            x.get('r18')
                            or x.get('xRestrict')
                            or x.get('x_restrict')
                            or x.get('contentRating') in ('erotica', 'pornographic')
                        ):
                            continue
                        raw_hits.append((sid, sname, x))
                except Exception:
                    continue
        except TimeoutError:
            pass
        try:
            bgm_map = bgm_fut.result(timeout=0.3) or {}
        except Exception:
            bgm_map = {}
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    return raw_hits, bgm_map


def _merge_search_hits(raw_hits, excl_tags):
    merged = {}
    site_counts = {}

    for sid, sname, hit in raw_hits:
        title = str(hit.get('title') or '').strip()
        if not title:
            continue
        tags = [str(t).strip() for t in (hit.get('tags') or []) if str(t).strip()]
        if excl_tags and any(t.lower() in excl_tags for t in tags):
            continue
        normalized_title = ve.normalize_title(title)
        site_counts[sid] = site_counts.get(sid, 0) + 1
        if normalized_title not in merged:
            merged[normalized_title] = {
                'id': str(hit.get('id') or ''),
                'title': title,
                'author': str(hit.get('author') or ''),
                'thumb': str(
                    hit.get('thumb')
                    or hit.get('cover')
                    or (('/api/jm-cover/' + str(hit.get('id'))) if sid == 'jm' and hit.get('id') else '')
                ),
                'tags': tags[:8],
                'source': sid,
                'source_name': sname,
                'slug': str(hit.get('slug') or ''),
                'url': str(hit.get('url') or ''),
                'authorId': str(hit.get('authorId') or ''),
                'chapters_count': search_intent.extract_chapter_count(hit),
                'sources': [
                    {
                        'id': sid,
                        'name': sname,
                        'work_id': str(hit.get('id') or ''),
                        'slug': str(hit.get('slug') or ''),
                        'url': str(hit.get('url') or ''),
                    }
                ],
            }
        else:
            existing = merged[normalized_title]
            if not any(s['id'] == sid for s in existing['sources']):
                existing['sources'].append(
                    {
                        'id': sid,
                        'name': sname,
                        'work_id': str(hit.get('id') or ''),
                        'slug': str(hit.get('slug') or ''),
                        'url': str(hit.get('url') or ''),
                    }
                )
            if not existing['thumb'] and (hit.get('thumb') or hit.get('cover')):
                existing['thumb'] = str(hit.get('thumb') or hit.get('cover') or '')
            if not existing['author'] and hit.get('author'):
                existing['author'] = str(hit.get('author') or '')
            if not existing.get('authorId') and hit.get('authorId'):
                existing['authorId'] = str(hit.get('authorId') or '')
    return merged, site_counts


def _score_search_hits(merged, q, q_vec, long_v, short_v, intent_info, bgm_map, search_q, sort_by):
    scored = []
    for normalized_title, work in merged.items():
        item_vec = ve.embed_text(f"{work['title']} {work['author']} {' '.join(work['tags'])}")
        rel = _query_relevance(q, work['title'], work['author'], work['tags'], q_vec, item_vec)
        if long_v or short_v:
            p_long = max(0.0, _cos(long_v, item_vec)) if long_v else 0.0
            p_short = max(0.0, _cos(short_v, item_vec)) if short_v else p_long
            personal = min(1.0, 0.6 * p_long + 0.4 * p_short)
        else:
            personal = 0.5
        consensus = min(1.0, (len(work['sources']) - 1) * 0.35 + (0.2 if work['thumb'] else 0.0))

        weights = intent_info["weights"]
        bgm_info = bgm_map.get(normalized_title)
        if not bgm_info and bgm_map:
            for candidate_title, candidate_info in bgm_map.items():
                if len(candidate_title) >= 2 and (
                    candidate_title in normalized_title or normalized_title in candidate_title
                ):
                    bgm_info = candidate_info
                    break
        ch_cnt = max(int(work.get("chapters_count") or 0), int((bgm_info or {}).get("bgm_eps") or 0))
        work["chapters_count"] = ch_cnt
        if bgm_info:
            work["bgm_rating"] = bgm_info.get("bgm_rating") or 0
            work["bgm_rank"] = bgm_info.get("bgm_rank") or 0
        ch_w = search_intent.chapter_weight(ch_cnt)
        bgm_w = float((bgm_info or {}).get("bgm_score") or 0.0)
        ql = search_q.lower()
        tag_w = 1.0 if any(ql in t.lower() for t in work["tags"]) else 0.2
        author_w = 1.0 if (work["author"] and ql in work["author"].lower()) else 0.15
        site_mult = float(intent_info["site_boosts"].get(work["source"], 1.0))

        if sort_by == 'relevance':
            final = 0.65 * rel + 0.20 * bgm_w + 0.15 * ch_w
        elif sort_by == 'personal':
            final = 0.60 * personal + 0.25 * rel + 0.15 * ch_w
        elif sort_by == 'consensus':
            final = 0.50 * consensus + 0.25 * bgm_w + 0.25 * ch_w
        else:
            final = (
                weights["title"] * rel
                + weights["chapters"] * ch_w
                + weights["bangumi"] * bgm_w
                + weights["tag"] * tag_w
                + weights["author"] * author_w
                + weights["personal"] * personal
                + weights["consensus"] * consensus
            )
        final = min(0.99, final * site_mult)

        work['grok_score'] = round(final * 100)
        work['rel_score'] = round(rel * 100)
        work['personal_score'] = round(personal * 100)
        work['source_count'] = len(work['sources'])
        scored.append(work)
    return scored


def _diversify_sources(scored):
    scored.sort(key=lambda x: (x['grok_score'], x['source_count']), reverse=True)
    final_list = []
    pool = list(scored)
    last_src = ''
    while pool and len(final_list) < 200:
        pick_idx = 0
        if last_src and len(pool) > 1 and pool[0]['source'] == last_src:
            for i in range(1, min(6, len(pool))):
                if pool[i]['source'] != last_src and pool[i]['grok_score'] >= pool[0]['grok_score'] - 6:
                    pick_idx = i
                    break
        chosen = pool.pop(pick_idx)
        last_src = chosen['source']
        final_list.append(chosen)
    return final_list
