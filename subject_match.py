"""Resolve a book by source identity and verified names, never by search position."""

import hashlib, re, time, unicodedata
import requests
from opencc import OpenCC
from functools import lru_cache


@lru_cache(maxsize=8192)
def simplified(s):
    return _cc.convert(s)


_cc = OpenCC('t2s')
import completion_index as ci
import mangadex as md


def norm(s):
    return ''.join(c for c in unicodedata.normalize('NFKC', simplified(s or '')).casefold() if c.isalnum())


def source_key(source, wid, cover):
    match = re.match(r'^/api/mangadex/cover/(' + md.UUID + r')/', cover or '')
    if match and (not source or source == 'mangadex' or not wid):
        return 'mangadex', match[1]
    return source, wid


def aliases(title, source, wid):
    result = []
    if source == 'mangadex' and re.fullmatch(md.UUID, wid or ''):
        try:
            row = requests.get(md.API + '/manga/' + wid, headers=md.HEADERS, timeout=(2, 5)).json()['data']
            a = row['attributes']
            names = [a.get('title', {})] + a.get('altTitles', [])
            for lang in ['zh', 'zh-hans', a.get('originalLanguage'), 'ja', 'zh-hk', 'en']:
                v = next((x[lang] for x in names if x.get(lang)), None)
                if v:
                    result.append(v)
        except (requests.RequestException, KeyError, TypeError, ValueError, AttributeError):
            pass
    result.append(title)
    return list(dict.fromkeys(ci._clean_title(x)[:150] for x in result if norm(x)))


def variants(row):
    names = [row.get('name'), row.get('name_cn')]
    for it in row.get('infobox') or []:
        if it.get('key') not in ('别名', '其他名称', '中文名'):
            continue
        val = it.get('value')
        if isinstance(val, str):
            names.append(val)
        elif isinstance(val, list):
            names.extend(x.get('v') for x in val if isinstance(x, dict))
    return {norm(v) for v in names if isinstance(v, str) and norm(v)}


def author_match(row, author):
    credits = [
        str(it.get('value') or '')
        for it in row.get('infobox', [])
        if it.get('key') in ('作者', '作画', '原作', '绘者', '插图')
    ]
    return any(
        len(norm(a)) >= 2 and any(norm(a) in norm(x) for x in credits)
        for a in re.split(r'[,，、+／/ ]+', author)
    )


def search(q):
    q = simplified(q)
    try:
        return modern_search(q)
    except (requests.RequestException, ValueError, TypeError, KeyError):
        # Older endpoint has no platform field. Verify the book type separately.
        from urllib.parse import quote

        r = requests.get(
            'https://api.bgm.tv/search/subject/' + quote(q, safe=''),
            headers=ci.UA,
            params={'type': 1, 'responseGroup': 'small', 'max_results': 10},
            timeout=(2, 3),
        )
        r.raise_for_status()
        same = [
            item
            for item in r.json().get('list', [])
            if norm(q) in (norm(item.get('name_cn')), norm(item.get('name')))
        ]
        if not same:
            raise ValueError('search incomplete')
        out = []
        for item in same[:2]:
            v = requests.get(
                'https://api.bgm.tv/v0/subjects/' + str(int(item['id'])), headers=ci.UA, timeout=(2, 3)
            )
            v.raise_for_status()
            book = v.json()
            if not book.get('nsfw') and book.get('type') == 1:
                out.append(book)
        return out


def modern_search(q):
    r = requests.post(
        'https://api.bgm.tv/v0/search/subjects',
        params={'limit': 12},
        headers=ci.UA,
        json={'keyword': q, 'filter': {'type': [1], 'nsfw': False}},
        timeout=(2, 4),
    )
    r.raise_for_status()
    data = r.json()['data']
    if not isinstance(data, list):
        raise ValueError('bad search')
    return [x for x in data if x.get('type') == 1 and x.get('id') and not x.get('nsfw')]


def describe(x):
    return dict(
        id=int(x['id']),
        name=x.get('name') or '',
        name_cn=x.get('name_cn') or '',
        platform=x.get('platform') or '',
        date=x.get('date') or '',
        summary=x.get('summary') or '',
        score=(x.get('rating') or {}).get('score', 0),
        rank=(x.get('rating') or {}).get('rank', 0),
        eps=x.get('eps') or 0,
        volumes=x.get('volumes') or 0,
        tags=[t['name'] for t in (x.get('tags') or [])[:12] if t.get('name')],
        infobox=x.get('infobox') or [],
        image=(x.get('images') or {}).get('medium', ''),
        url='https://bgm.tv/subject/' + str(x['id']),
    )


def detail(sid, force=False):
    key = 'verified-subject:' + str(int(sid))
    cached = ci._cache_get('bgm_subject_cache', key, 604800)
    if cached and not force:
        return cached
    try:
        r = requests.get('https://api.bgm.tv/v0/subjects/' + str(int(sid)), headers=ci.UA, timeout=(2, 4))
        r.raise_for_status()
        data = describe(r.json())
        ci._cache_set('bgm_subject_cache', key, data)
        return data
    except (requests.RequestException, KeyError, ValueError, TypeError):
        return cached


def resolve(title, source='', wid='', force=False, author=''):
    key = hashlib.sha256(f'book-v5|{source}|{wid}|{title}|{author}'.encode()).hexdigest()
    cached = ci._cache_get('bgm_subject_cache', key, 604800)
    if cached and cached.get('id') and not force:
        return cached, 'matched'
    names = aliases(title, source, wid)
    acceptable = {norm(v) for v in names}
    end = time.monotonic() + 6
    unavailable = False
    for q in names[:4]:
        if time.monotonic() > end:
            break
        try:
            hits = search(q)
        except (requests.RequestException, ValueError, KeyError, TypeError):
            unavailable = True
            break
        matches = [x for x in hits if x.get('platform') == '漫画' and variants(x) & acceptable]
        if len(matches) > 1 and author:
            corroborated = [x for x in matches if author_match(x, author)]
            if len(corroborated) == 1:
                matches = corroborated
        if len(matches) > 1:
            return None, 'ambiguous'
        if len(matches) == 1:
            data = describe(matches[0])
            ci._cache_set('bgm_subject_cache', key, data)
            return data, 'matched'
    if cached and cached.get('id') and unavailable:
        return cached, 'matched'
    return None, ('search_unavailable' if unavailable else 'subject_unresolved')


def dex_graph(wid, title, cover):
    """Only explicit MangaDex relationship records. Do not use similarity as a sequel."""
    labels = {
        'prequel': '前传',
        'sequel': '续集',
        'side_story': '外传',
        'adaptation': '改编',
        'main_story': '本篇',
        'spin_off': '衍生',
        'alternate_version': '不同演绎',
        'alternate_story': '不同故事',
        'colored': '彩色版',
        'monochrome': '黑白版',
        'same_franchise': '同系列',
        'related': '相关',
    }
    if not re.fullmatch(md.UUID, wid or ''):
        return
    try:
        root = md.manga(wid)
        links = {
            x['id']: x['related']
            for x in root.get('relationships', [])
            if x.get('type') == 'manga' and x.get('related') in labels and x.get('id') != wid
        }
        if not links:
            return
        rows = md.call(
            '/manga',
            [('ids[]', k) for k in list(links)[:50]]
            + [
                ('limit', 50),
                ('includes[]', 'cover_art'),
                ('contentRating[]', 'safe'),
                ('contentRating[]', 'suggestive'),
            ],
        )['data']
        nodes = [
            dict(
                id=wid,
                title=title,
                cover=cover,
                category='current',
                relation='当前作品',
                source='mangadex',
                work_id=wid,
            )
        ]
        edges = []
        for row in rows:
            info = md.manga_summary(row)
            rid = info['id']
            if rid not in links or info['contentRating'] not in ('safe', 'suggestive'):
                continue
            rel = labels[links[rid]]
            nodes.append(
                dict(
                    id=rid,
                    title=info['title'],
                    relation=rel,
                    cover=info['thumb'],
                    source='mangadex',
                    work_id=rid,
                    type='漫画',
                    category=links[rid],
                )
            )
            edges.append(dict(source=wid, target=rid, label=rel, verified=True))
        if edges:
            return dict(
                status='ok',
                provider='MangaDex',
                nodes=nodes,
                edges=edges,
                total=len(nodes),
                reading_order=[
                    n for cat in ['prequel', 'current', 'sequel'] for n in nodes if n['category'] == cat
                ],
            )
    except (requests.RequestException, TypeError, ValueError, KeyError):
        return
