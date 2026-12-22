"""Work status monitoring, completion index, and serialization health score."""

import os
import re
import json
import time
import hashlib
import sqlite3
import statistics
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
import requests

DATA_DIR = Path(os.environ.get('DATA_DIR', '/data'))
DB_PATH = DATA_DIR / 'work_meta.sqlite'
UA = {'User-Agent': 'Rman/1.0 (+https://comics.ragole.live)'}


def _db():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute(
        'CREATE TABLE IF NOT EXISTS bgm_subject_cache ('
        'k TEXT PRIMARY KEY, subject_id INTEGER, data TEXT NOT NULL, updated REAL NOT NULL)'
    )
    c.execute(
        'CREATE TABLE IF NOT EXISTS work_status_cache ('
        'k TEXT PRIMARY KEY, data TEXT NOT NULL, updated REAL NOT NULL)'
    )
    return c


def _cache_get(table, key, max_age=21600):
    with _db() as c:
        row = c.execute(f'SELECT data, updated FROM {table} WHERE k=?', (key,)).fetchone()
    if not row or (time.time() - row['updated']) > max_age:
        return None
    try:
        return json.loads(row['data'])
    except Exception:
        return None


def _cache_set(table, key, data):
    with _db() as c:
        if table == 'bgm_subject_cache':
            sid = data.get('id') if isinstance(data, dict) else None
            c.execute(
                'INSERT OR REPLACE INTO bgm_subject_cache (k, subject_id, data, updated) VALUES (?,?,?,?)',
                (key, sid, json.dumps(data, ensure_ascii=False), time.time()),
            )
        else:
            c.execute(
                'INSERT OR REPLACE INTO work_status_cache (k, data, updated) VALUES (?,?,?)',
                (key, json.dumps(data, ensure_ascii=False), time.time()),
            )


def _clean_title(title):
    t = str(title or '').strip()
    t = re.sub(r'[（(][^）)]{0,24}[）)]', '', t)
    t = re.sub(r'連載版|连载版|全彩版|Colorized|Official Color|Digital Colored Comics', '', t, flags=re.I)
    return t.strip() or str(title or '').strip()


def find_bangumi_subject(title):
    from subject_match import resolve

    return resolve(title)[0]


def _parse_infobox_value(infobox, keys):
    for item in infobox or []:
        k = str(item.get('key') or '').strip()
        if k in keys:
            v = item.get('value')
            if isinstance(v, str):
                return v.strip()
            if isinstance(v, list):
                parts = []
                for sub in v:
                    if isinstance(sub, dict) and sub.get('v'):
                        parts.append(str(sub['v']).strip())
                    elif isinstance(sub, str):
                        parts.append(sub.strip())
                return ' / '.join(parts)
    return ''


def _fetch_mangadex_release_dates(work_id):
    """Fetch recent chapter publish dates from MangaDex if source is mangadex."""
    if not re.fullmatch(r'[0-9a-f-]{36}', str(work_id or '')):
        return '', []
    try:
        r = requests.get(f'https://api.mangadex.org/manga/{work_id}', headers=UA, timeout=(2, 3))
        md_status = ''
        if r.status_code == 200:
            md_status = ((r.json().get('data') or {}).get('attributes') or {}).get('status') or ''
        fr = requests.get(
            f'https://api.mangadex.org/manga/{work_id}/feed',
            params=[('limit', 24), ('order[publishAt]', 'desc')],
            headers=UA,
            timeout=(2, 3),
        )
        dates = []
        if fr.status_code == 200:
            for ch in fr.json().get('data') or []:
                pub = ((ch.get('attributes') or {}).get('publishAt') or '').strip()
                if pub:
                    try:
                        dt = datetime.fromisoformat(pub.replace('Z', '+00:00'))
                        dates.append(dt.timestamp())
                    except Exception:
                        pass
        dates = sorted(set(dates))
        return md_status, dates
    except Exception:
        return '', []


def compute_work_status(
    title, source='', work_id='', local_chapters=0, force=False, resolved=False, bgm=None
):
    ck = hashlib.sha256(
        f'v4|{source}|{work_id}|{title}|{(bgm or {}).get("id")}'.encode('utf-8')
    ).hexdigest()
    if not force:
        cached = _cache_get('work_status_cache', ck, max_age=6 * 3600)
        if cached:
            return cached

    if not resolved:
        bgm = find_bangumi_subject(title)
    md_status, timestamps = ('', [])
    if source == 'mangadex' and work_id:
        md_status, timestamps = _fetch_mangadex_release_dates(work_id)

    # 1. Original work status
    original_status = 'unknown'
    original_label = '状态未知'
    end_date = _parse_infobox_value(
        bgm.get('infobox') if bgm else [], ('连载结束', '发售结束', '完结日期', '结束')
    )
    total_eps = bgm.get('eps', 0) if bgm else 0
    if md_status == 'completed' or end_date:
        original_status = 'completed'
        original_label = '已完结'
    elif md_status == 'hiatus':
        original_status = 'hiatus'
        original_label = '已休刊'
    elif md_status == 'cancelled':
        original_status = 'cancelled'
        original_label = '已终止'
    elif md_status == 'ongoing' or (bgm and not end_date):
        original_status = 'ongoing'
        original_label = '连载中'

    # 2. Source health score (0-100) using median update interval
    health_score = None
    health_label = '数据不足'
    confidence = 'low'
    median_days = None
    days_since_last = None
    next_est = ''
    recent_90d = 0

    if original_status == 'completed':
        health_label = '已完结'
        confidence = 'high' if (md_status == 'completed' or end_date) else 'medium'
    elif len(timestamps) >= 2:
        now = time.time()
        days_since_last = max(0.0, (now - timestamps[-1]) / 86400.0)
        recent_90d = sum(1 for ts in timestamps if (now - ts) <= 90 * 86400)
        intervals = [
            (timestamps[i] - timestamps[i - 1]) / 86400.0
            for i in range(1, len(timestamps))
            if (timestamps[i] - timestamps[i - 1]) >= 3600
        ]
        # Take up to last 12 valid intervals
        intervals = intervals[-12:]
        if len(intervals) >= 2:
            median_days = round(statistics.median(intervals), 1)
            eff_period = max(1.0, median_days)
            ratio = days_since_last / eff_period

            # Score components: deviation (35), regularity (25), recent streak (15), long gap (10), status (15)
            if ratio <= 1.5:
                s_dev = 35
            elif ratio <= 2.5:
                s_dev = 24
            elif ratio <= 3.0:
                s_dev = 14
            else:
                s_dev = 4

            cv = (statistics.stdev(intervals) / eff_period) if len(intervals) >= 3 else 0.6
            s_reg = max(5, min(25, round(25 - cv * 15)))
            s_recent = min(15, recent_90d * 3)
            max_gap = max(intervals)
            s_gap = 10 if max_gap <= eff_period * 4 else (5 if max_gap <= eff_period * 8 else 1)
            s_orig = 15 if original_status == 'ongoing' else (5 if original_status == 'hiatus' else 8)

            health_score = max(0, min(100, s_dev + s_reg + s_recent + s_gap + s_orig))
            confidence = 'high' if len(intervals) >= 5 else 'medium'

            if ratio > 3.0 and days_since_last >= 60:
                health_label = '疑似停更'
                original_status = 'stalled' if original_status == 'ongoing' else original_status
            elif ratio > 1.5:
                health_label = '更新放缓'
            else:
                health_label = '稳定连载'
                rem = max(0, round(eff_period - days_since_last))
                next_est = f'约 {rem} 天后' if rem > 0 else '近期可能更新'

    result = {
        'original_status': original_status,
        'original_label': original_label,
        'source_status': health_label,
        'health_score': health_score,
        'confidence': confidence,
        'median_days': median_days,
        'days_since_last': round(days_since_last, 1) if days_since_last is not None else None,
        'recent_90d': recent_90d,
        'next_est': next_est,
        'total_eps': total_eps,
        'volumes': bgm.get('volumes', 0) if bgm else 0,
        'local_chapters': int(local_chapters or 0),
        'bgm_id': bgm.get('id') if bgm else None,
        'bgm_url': bgm.get('url') if bgm else '',
        'bgm_score': bgm.get('score') if bgm else 0,
        'bgm_rank': bgm.get('rank') if bgm else 0,
        'start_date': bgm.get('date') if bgm else '',
        'end_date': end_date,
        'updated_at': time.time(),
    }
    _cache_set('work_status_cache', ck, result)
    return result
