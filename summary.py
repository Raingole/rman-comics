import os
import re
import json
import time
import hashlib
import sqlite3
from pathlib import Path
from urllib.parse import quote
import requests
from flask import jsonify, request
from ai_gateway import ai_complete

DATA_DIR = Path(os.environ.get('DATA_DIR', '/data'))
DB_PATH = DATA_DIR / 'summaries.sqlite'
UA = {'User-Agent': 'Rman/1.0 (+https://comics.ragole.live)'}


def register(app):
    @app.post('/api/ai/summary')
    def ai_summary():
        body = request.get_json(silent=True) or {}
        title = str(body.get('title') or '').strip()[:120]
        author = str(body.get('author') or '').strip()[:80]
        tags = body.get('tags') or []
        if isinstance(tags, list):
            tags = [str(t).strip() for t in tags if str(t).strip()][:12]
        else:
            tags = []
        force = bool(body.get('force'))
        if not title:
            raise ValueError('缺少作品标题')

        cache_key = hashlib.sha256(f'{title}|{author}'.encode('utf-8')).hexdigest()
        if not force:
            cached = _cache_get(cache_key)
            if cached:
                return jsonify(cached=True, **cached)

        snippets, sources = _search_web(title, author)
        web_ctx = (
            '\n'.join(snippets)
            if snippets
            else '（未检索到额外网络简介，请结合标题、作者与标签进行合理概括，不要编造具体细节。）'
        )
        prompt = (
            f'请为下面这部漫画/作品写一段简洁、吸引人的简体中文【一段话总结】（80~140字，不分段，不要剧透关键结局）。\n'
            f'作品名：{title}\n'
            f'作者：{author or "未知"}\n'
            f'标签：{", ".join(tags) if tags else "无"}\n'
            f'网络检索资料：\n{web_ctx}\n\n'
            f'要求：直接输出这一段话总结本身，不要加“总结：”等前缀。'
        )
        summary, model, used = ai_complete(prompt, temperature=0.4, provider='auto')
        summary = summary.strip()
        if summary:
            _cache_set(cache_key, model, used, summary, sources)
        return jsonify(summary=summary, model=model, provider=used, sources=sources, cached=False)


def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.execute(
        'CREATE TABLE IF NOT EXISTS work_summaries ('
        'k TEXT PRIMARY KEY, model TEXT NOT NULL, provider TEXT NOT NULL, '
        'summary TEXT NOT NULL, sources TEXT NOT NULL, updated REAL NOT NULL)'
    )
    return c


def _cache_get(key):
    with _db() as c:
        row = c.execute(
            'SELECT model, provider, summary, sources FROM work_summaries WHERE k=?', (key,)
        ).fetchone()
    if not row:
        return None
    try:
        sources = json.loads(row[3])
    except Exception:
        sources = []
    return {'model': row[0], 'provider': row[1], 'summary': row[2], 'sources': sources}


def _cache_set(key, model, provider, summary, sources):
    with _db() as c:
        c.execute(
            'INSERT OR REPLACE INTO work_summaries (k, model, provider, summary, sources, updated) VALUES (?,?,?,?,?,?)',
            (key, model, provider, summary, json.dumps(sources, ensure_ascii=False), time.time()),
        )


def _search_web(title, author=''):
    snippets = []
    sources = []
    q = title.strip()
    if not q:
        return snippets, sources

    # 1. Bangumi manga/book search (type=1)
    try:
        r = requests.get(
            f'https://api.bgm.tv/search/subject/{quote(q, safe="")}',
            params={'type': 1, 'responseGroup': 'large', 'max_results': 3},
            headers=UA,
            timeout=(4, 6),
        )
        if r.status_code == 200:
            data = r.json()
            for item in (data.get('list') or [])[:3]:
                name = item.get('name_cn') or item.get('name') or ''
                summ = (item.get('summary') or '').strip()
                if summ:
                    snippets.append(f'[Bangumi] 《{name}》: {summ[:400]}')
                    if item.get('url'):
                        sources.append(item['url'])
    except Exception:
        pass

    # 2. DuckDuckGo HTML search fallback for broader web context
    if len(snippets) < 2:
        try:
            query = f'{q} {author} 漫画 简介'.strip()
            r = requests.get(
                'https://html.duckduckgo.com/html/',
                params={'q': query},
                headers={'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36'},
                timeout=(4, 6),
            )
            if r.status_code == 200:
                found = re.findall(r'class="result__snippet"[^>]*>(.*?)</a>', r.text, re.S)
                for raw in found[:3]:
                    clean = re.sub(r'<[^>]+>', '', raw).strip()
                    clean = re.sub(r'\s+', ' ', clean)
                    if clean:
                        snippets.append(f'[Web] {clean[:300]}')
                if found:
                    sources.append('DuckDuckGo')
        except Exception:
            pass

    return snippets, sources
