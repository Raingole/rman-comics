"""Manga visual relation tree powered by Bangumi /v0/subjects/{id}/subjects."""

import os
import json
import time
import sqlite3
from contextlib import closing
from pathlib import Path
import requests
from completion_index import find_bangumi_subject

DATA_DIR = Path(os.environ.get('DATA_DIR', '/data'))
DB_PATH = DATA_DIR / 'work_meta.sqlite'
UA = {'User-Agent': 'Rman/1.0 (+https://comics.ragole.live)'}
CACHE_TTL = 7 * 86400
# Older root-only entries might have been cached after a failed request.
CACHE_VERSION = 3

# Map Bangumi relation names to clean Chinese categories
REL_CATEGORY = {
    '前传': 'prequel',
    '续集': 'sequel',
    '番外篇': 'spinoff',
    '外传': 'spinoff',
    '衍生': 'spinoff',
    '相同世界观': 'same_world',
    '不同演绎': 'alt_version',
    '单行本': 'edition',
    '总集篇': 'edition',
    '书籍': 'other',
    '原作': 'source_novel',
    '动画': 'adaptation',
    '游戏': 'adaptation',
    '三次元': 'adaptation',
    '主线故事': 'main',
}


def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute(
        'CREATE TABLE IF NOT EXISTS relation_cache ('
        'subject_id INTEGER PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL)'
    )
    return c


def _cached_graph(sid):
    with closing(_db()) as c:
        row = c.execute('SELECT data, updated FROM relation_cache WHERE subject_id=?', (sid,)).fetchone()
    if row:
        try:
            data = json.loads(row['data'])
        except ValueError:
            return None, None
        if (
            isinstance(data, dict)
            and data.get('cache_version') in (2, CACHE_VERSION)
            and data.get('status') in ('ok', 'no_relations')
        ):
            return data, row['updated']
    return None, None


def _empty_graph(status, sid=None):
    return {
        'status': status,
        'cache': 'none',
        'upstream_unavailable': status == 'upstream_unavailable',
        'subject_id': sid,
        'nodes': [],
        'edges': [],
        'reading_order': [],
        'total': 0,
        'updated_at': None,
    }


def get_relations_for_subject(subject_id, title='', cover='', force=False):
    sid = int(subject_id)
    cached, updated = _cached_graph(sid)
    if (
        not force
        and cached
        and cached.get('cache_version') == CACHE_VERSION
        and time.time() - updated < CACHE_TTL
    ):
        return {**cached, 'cache': 'fresh'}

    nodes = [
        {
            'id': f'bgm:{sid}',
            'subject_id': sid,
            'title': title or f'#{sid}',
            'type': '',
            'relation': '当前作品',
            'category': 'current',
            'cover': cover,
            'url': f'https://bgm.tv/subject/{sid}',
            'verified': True,
        }
    ]
    edges = []

    try:
        for attempt in range(2):
            try:
                r = requests.get(
                    f'https://api.bgm.tv/v0/subjects/{sid}/subjects', headers=UA, timeout=(2, 5)
                )
                if r.status_code < 500:
                    break
            except requests.RequestException:
                if attempt:
                    raise
        if r.status_code != 200:
            raise ValueError(f'Bangumi relations HTTP {r.status_code}')
        items = r.json()
        if not isinstance(items, list):
            raise ValueError('invalid Bangumi relation list')
        seen = set()
        for it in items:
            if not isinstance(it, dict) or type(it.get('id')) is not int or it['id'] <= 0:
                raise ValueError('invalid Bangumi related subject')
            rid = it['id']
            if rid == sid:
                continue
            rel_name = str(it.get('relation') or '相关').strip()
            if (rid, rel_name) in seen:
                continue
            seen.add((rid, rel_name))
            cat = REL_CATEGORY.get(rel_name, 'other')
            name = (it.get('name_cn') or it.get('name') or f'#{rid}').strip()
            imgs = it.get('images') or {}
            ncover = imgs.get('grid') or imgs.get('medium') or imgs.get('common') or ''
            nodes.append(
                {
                    'id': f'bgm:{rid}',
                    'subject_id': int(rid),
                    'title': name,
                    'orig_title': (it.get('name') or '').strip(),
                    'type': {1: '书籍', 2: '动画', 3: '音乐', 4: '游戏', 6: '三次元'}.get(
                        it.get('type'), '其他'
                    ),
                    'relation': rel_name,
                    'category': cat,
                    'cover': ncover,
                    'url': f'https://bgm.tv/subject/{rid}',
                    'verified': True,
                }
            )
            edges.append(
                {
                    'source': f'bgm:{sid}',
                    'target': f'bgm:{rid}',
                    'label': rel_name,
                    'category': cat,
                    'verified': True,
                }
            )
        if items and not edges:
            raise ValueError('Bangumi returned only self-relations')
    except (requests.RequestException, ValueError, AttributeError, TypeError):
        if cached:
            return {**cached, 'cache': 'stale', 'upstream_unavailable': True}
        return _empty_graph('upstream_unavailable', sid)

    # Build simple recommended reading order (prequel -> current -> sequel -> spinoff -> others)
    prio = {
        'prequel': 0,
        'source_novel': 1,
        'current': 2,
        'sequel': 3,
        'spinoff': 4,
        'same_world': 5,
        'alt_version': 6,
        'edition': 7,
        'adaptation': 8,
        'other': 9,
    }
    reading_order = sorted(
        [
            n
            for n in nodes
            if n['category'] in ('prequel', 'current', 'sequel', 'spinoff', 'same_world', 'source_novel')
        ],
        key=lambda n: prio.get(n['category'], 9),
    )

    out = {
        'cache_version': CACHE_VERSION,
        'status': 'ok' if edges else 'no_relations',
        'cache': 'none',
        'upstream_unavailable': False,
        'subject_id': sid,
        'nodes': nodes,
        'edges': edges,
        'reading_order': [
            {'id': n['id'], 'title': n['title'], 'relation': n['relation'], 'url': n['url']}
            for n in reading_order
        ],
        'total': len(nodes),
        'updated_at': time.time(),
    }
    with closing(_db()) as c, c:
        c.execute(
            'INSERT OR REPLACE INTO relation_cache (subject_id, data, updated) VALUES (?,?,?)',
            (sid, json.dumps(out, ensure_ascii=False), out['updated_at']),
        )
    return out


def get_relations_by_title(title, cover='', force=False):
    bgm = find_bangumi_subject(title)
    if not bgm or not bgm.get('id'):
        # The shared title lookup cannot distinguish an unavailable search from a miss.
        return _empty_graph('subject_unresolved')
    return get_relations_for_subject(
        bgm['id'],
        title=bgm.get('name_cn') or bgm.get('name') or title,
        cover=cover or bgm.get('image') or '',
        force=force,
    )
