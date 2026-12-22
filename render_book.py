"""Read-only chapter index over the existing hashed colour cache."""

import hashlib
import json
import sqlite3
from contextlib import closing
from functools import lru_cache
from flask import jsonify, abort
import render_queue as rq


def register(app):
    @app.get('/api/render-queue/<int:tid>/book')
    def rendered_book(tid):
        data, bad = task(tid)
        return jsonify(
            id=tid,
            kind=data.get('kind', 'color'),
            title=data['title'],
            source=data['source'],
            work_id=data['work_id'],
            cover=data['cover'],
            status=data['status'],
            error=data['error'],
            chapters=summary(data, bad),
        )

    @app.get('/api/render-queue/<int:tid>/book/<int:ci>')
    def rendered_pages(tid, ci):
        data, _ = task(tid)
        if ci >= len(data['chapters']):
            abort(404)
        ch = data['chapters'][ci]
        if str(ch.get('id')) != rq.request.args.get('id'):
            abort(409)
        n = min(10000, max(0, int(rq.request.args.get('count', '0'))))
        orig = ch.get('pages') or [ch['page_url_tpl'].format(i=i) for i in range(n)]
        pages = []
        for src in orig:
            name = filename(src)
            p = rq.CACHE_DIR / name
            pages.append(
                dict(src=src, color='/api/colorized/' + name if p.is_file() and p.stat().st_size else '')
            )
        return jsonify(pages=pages)


def filename(src):
    return hashlib.sha256(src.encode()).hexdigest() + '.jpg'


def favorite_books():
    with closing(rq._db()) as c:
        ids = {
            (r['source'], str(r['work_id'])): r['id']
            for r in c.execute(
                "SELECT id,source,work_id FROM render_archives WHERE json_extract(metadata,'$.owner')=? ORDER BY id",
                (rq.uid(),),
            )
        }
        for r in c.execute(
            "SELECT id,source,work_id FROM render_tasks WHERE owner=? AND kind='color' AND chapters_json!='[]' AND (done_chapters>0 OR cur_page_done>0)",
            (rq.uid(),),
        ):
            ids[(r['source'], str(r['work_id']))] = r['id']
        return ids


def task(tid):
    with closing(rq._db()) as c:
        row = c.execute('select * from render_tasks where id=?', (tid,)).fetchone()
        if row and (row['kind'] != 'color' or row['owner'] != rq.uid()):
            abort(404)
        if not row or row['chapters_json'] == '[]':
            archived = c.execute('SELECT metadata FROM render_archives WHERE id=?', (tid,)).fetchone()
            if archived:
                from app import db

                data = json.loads(archived['metadata'])
                if data.get('owner') != rq.uid():
                    abort(404)
                with closing(db()) as lib:
                    if not lib.execute(
                        'SELECT 1 FROM work_favorites WHERE source=? AND id=?',
                        (data['source'], data['work_id']),
                    ).fetchone():
                        abort(404)
                data['status'] = 'archived'
                data['error'] = ''
            elif row:
                data = dict(row)
            else:
                abort(404)
        else:
            data = dict(row)
        data['chapters'] = sorted(
            json.loads(data.pop('chapters_json')), key=lambda ch: rq.chapter_sort_key(ch.get('title'))
        )
        bad = {}
        for ci, pi in c.execute('select chapter,page from render_failures where task=?', (tid,)):
            bad.setdefault(ci, []).append(pi + 1)
        return data, bad


@lru_cache(maxsize=8)
def legacy_index(snapshot, stamp):
    # Historical jobs have no page totals. Only claim pages confirmed on disk.
    present = {p.name for p in rq.CACHE_DIR.glob('*.jpg') if p.stat().st_size}
    out = {}
    for tpl in snapshot:
        if tpl:
            out[tpl] = [i for i in range(1024) if filename(tpl.format(i=i)) in present]
    return out


def summary(data, bad):
    chapters = data['chapters']
    known = {}
    db = rq.DATA_DIR / 'comic_cache.sqlite'
    if db.is_file():
        try:
            with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=1)) as c:
                for ch in chapters:
                    url = ch.get('info_url')
                    if not url or ch.get('page_count'):
                        continue
                    row = c.execute('select body from api_cache where k=?', (url,)).fetchone()
                    if row:
                        n = json.loads(row[0]).get('pages')
                        if isinstance(n, int) and n > 0:
                            known[url] = n
        except (sqlite3.Error, ValueError, AttributeError):
            pass
    legacy = tuple(
        ch.get('page_url_tpl')
        for i, ch in enumerate(chapters)
        if i < data['done_chapters']
        and not ch.get('page_count')
        and not ch.get('pages')
        and ch.get('info_url') not in known
    )
    old = legacy_index(legacy, rq.CACHE_DIR.stat().st_mtime_ns) if legacy and rq.CACHE_DIR.is_dir() else {}
    out = []
    for i, ch in enumerate(chapters):
        tpl = ch.get('page_url_tpl', '')
        explicit = ch.get('pages') or []
        total = ch.get('page_count') or len(explicit) or known.get(ch.get('info_url'))
        current = i == data['cur_chapter_idx']
        if current and not total:
            total = data['cur_page_total']
        if i == len(chapters) - 1 and data['done_chapters'] == len(chapters) and not total:
            total = data['cur_page_total']
        confirmed = old.get(tpl, [])
        count = total or (confirmed[-1] + 1 if confirmed else 0)
        if total:
            confirmed = [
                j
                for j in range(count)
                if (rq.CACHE_DIR / filename(explicit[j] if explicit else tpl.format(i=j))).is_file()
            ]
        limit = count if i < data['done_chapters'] else min(count, data['cur_page_done']) if current else 0
        missing = sorted(
            set(range(1, limit + 1)).difference(j + 1 for j in confirmed).union(bad.get(i, []))
        )
        out.append(
            dict(
                index=i,
                id=ch.get('id'),
                title=ch.get('title') or f'第 {i+1} 话',
                total=total or None,
                count=count,
                ready=len(confirmed),
                missing=missing,
                checked=i < data['done_chapters'],
                info=ch.get('info_url'),
                slug=ch.get('slug') or data['work_id'],
            )
        )
    return out
