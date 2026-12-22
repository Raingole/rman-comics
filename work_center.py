import subject_match as sm

"""Unified manga detail center API combining metadata, status, relations & summary."""
import json
import hashlib
from flask import jsonify, request
from source_registry import get_source
from completion_index import find_bangumi_subject, compute_work_status
from relation_graph import get_relations_for_subject, get_relations_by_title
from summary import _cache_get as get_summary_cache


def register(app):
    @app.post('/api/work/detail')
    def work_detail():
        body = request.get_json(silent=True) or {}
        title = str(body.get('title') or '').strip()[:150]
        author = str(body.get('author') or '').strip()[:100]
        source = str(body.get('source') or '').strip()[:40]
        work_id = str(body.get('work_id') or '').strip()[:80]
        cover = str(body.get('cover') or '').strip()[:400]
        local_chapters = int(body.get('local_chapters') or 0)
        tags = body.get('tags') if isinstance(body.get('tags'), list) else []
        force = bool(body.get('force'))
        if not title:
            raise ValueError('缺少作品标题')

        source, work_id = sm.source_key(source, work_id, cover)
        if body.get('bgm_id'):
            bgm = sm.detail(int(body['bgm_id']), force)
            match = 'matched' if bgm else 'search_unavailable'
        else:
            bgm, match = sm.resolve(title, source, work_id, force, author)
        status = compute_work_status(
            title,
            source=source,
            work_id=work_id,
            local_chapters=local_chapters,
            force=force,
            resolved=True,
            bgm=bgm,
        )
        src_info = get_source(source)

        # Pull cached AI one-line summary if available
        sum_key = hashlib.sha256(f'{title}|{author}'.encode('utf-8')).hexdigest()
        sum_cached = get_summary_cache(sum_key)

        merged_tags = list(
            dict.fromkeys(
                [str(t).strip() for t in (tags + (bgm.get('tags') if bgm else [])) if str(t).strip()]
            )
        )[:16]

        return jsonify(
            work={
                'title': title,
                'match_state': match,
                'orig_title': bgm.get('name', '') if bgm else '',
                'cn_title': bgm.get('name_cn', '') if bgm else '',
                'author': author or '未知作者',
                'source': source,
                'source_name': src_info['name'] if src_info else source,
                'source_caps': src_info['capabilities'] if src_info else [],
                'source_langs': src_info['lang'] if src_info else [],
                'work_id': work_id,
                'cover': cover or (bgm.get('image', '') if bgm else ''),
                'summary': (bgm.get('summary', '') if bgm else ''),
                'ai_summary': sum_cached['summary'] if sum_cached else '',
                'tags': merged_tags,
                'start_date': bgm.get('date', '') if bgm else '',
                'volumes': bgm.get('volumes', 0) if bgm else 0,
                'eps': bgm.get('eps', 0) if bgm else 0,
                'bgm_id': bgm.get('id') if bgm else None,
                'bgm_url': bgm.get('url', '') if bgm else '',
                'bgm_score': bgm.get('score', 0) if bgm else 0,
                'bgm_rank': bgm.get('rank', 0) if bgm else 0,
            },
            status=status,
        )

    @app.post('/api/work/relations')
    def work_relations():
        body = request.get_json(silent=True) or {}
        subject_id = body.get('subject_id')
        title = str(body.get('title') or '').strip()[:150]
        cover = str(body.get('cover') or '').strip()[:400]
        force = bool(body.get('force'))
        source, wid = sm.source_key(str(body.get('source') or ''), str(body.get('work_id') or ''), cover)
        if not subject_id and not title:
            raise ValueError('缺少作品标题')
        status = body.get('match_state')
        if not subject_id and (
            force or status not in ('ambiguous', 'subject_unresolved', 'search_unavailable')
        ):
            bgm, status = sm.resolve(title, source, wid, force, str(body.get('author') or '')[:100])
            subject_id = (bgm or {}).get('id')
        data = {'status': status}
        if subject_id:
            data = get_relations_for_subject(int(subject_id), title=title, cover=cover, force=force)
            if data.get('nodes'):
                data['nodes'][0].update(title=title or data['nodes'][0]['title'], cover=cover)
        if data['status'] != 'ok' and source == 'mangadex':
            fallback = sm.dex_graph(wid, title, cover)
            if fallback:
                return jsonify(fallback)
        return jsonify(data)

    @app.post('/api/work/subject-search')
    def subject_search():
        query = str((request.get_json(silent=True) or {}).get('query') or '').strip()[:150]
        if not query:
            raise ValueError('请输入作品原名或译名')
        try:
            books = [sm.describe(x) for x in sm.search(query) if x.get('platform') == '漫画']
        except (sm.requests.RequestException, ValueError, KeyError):
            return jsonify(error='Bangumi 搜索暂时不可用，请稍后重试'), 503
        return jsonify(
            items=[{k: b[k] for k in ('name', 'name_cn', 'id', 'date', 'url')} for b in books[:8]]
        )
