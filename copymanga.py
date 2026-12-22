import threading

_CACHE_LOCK = threading.Lock()
import re
import time
import urllib.parse
import requests
from flask import Response, jsonify, request
from chapter_sort import sort_chapters

API_BASE = "https://api.copy4000.com/api/v3"
WEB_BASE = "https://www.copy4000.com"
HEADERS = {
    "User-Agent": "COPY/2.2.5",
    "version": "2.2.5",
    "platform": "1",
    "webp": "1",
    "region": "1",
}
IMG_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124.0.0.0 Safari/537.36",
    "Referer": WEB_BASE + "/",
}

_WORK_CACHE = {}  # path_word -> (ts, dict)
_CHAPTER_CACHE = {}  # (path_word, uuid) -> (ts, list_of_urls, title)


def register(app):
    @app.get("/api/copy/home")
    def copy_home():
        return jsonify(home())

    @app.get("/api/copy/search")
    def copy_search():
        q = str(request.args.get("q") or "").strip()[:120]
        if not q:
            return jsonify(items=[], more=False)
        try:
            page = max(1, min(50, int(request.args.get("page") or 1)))
        except ValueError:
            page = 1
        return jsonify(search(q, page=page))

    @app.get("/api/copy/rank")
    def copy_rank():
        period = str(request.args.get("period") or "daily")
        try:
            page = max(1, min(30, int(request.args.get("page") or 1)))
        except ValueError:
            page = 1
        return jsonify(rank(period=period, page=page))

    @app.get("/api/copy/work/<path_word>")
    def copy_work(path_word):
        return jsonify(detail(path_word))

    @app.get("/api/copy/chapter/<path_word>/<cid>")
    def copy_chapter(path_word, cid):
        urls, title = chapter_info(path_word, cid)
        return jsonify(pages=len(urls), title=title)

    @app.get("/api/copy/page/<path_word>/<cid>/<int:page>")
    def copy_page(path_word, cid, page):
        urls, _ = chapter_info(path_word, cid)
        if not (0 <= page < len(urls)):
            return jsonify(error="页码无效"), 404
        r = requests.get(urls[page], headers=IMG_HEADERS, timeout=(3, 12))
        r.raise_for_status()
        mime = r.headers.get("Content-Type", "image/webp").split(";")[0]
        return Response(r.content, mimetype=mime)

    @app.get("/api/copy/cover")
    def copy_cover():
        url = str(request.args.get("url") or "").strip()
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        allowed = ("mangafunb.fun", "copy4000.com", "mangacopy.com")
        if not url.startswith("https://") or not any(host == d or host.endswith("." + d) for d in allowed):
            return jsonify(error="封面地址无效"), 400
        r = requests.get(url, headers=IMG_HEADERS, timeout=(3, 10), allow_redirects=False)
        r.raise_for_status()
        mime = r.headers.get("Content-Type", "image/jpeg").split(";")[0]
        return Response(r.content, mimetype=mime)


def _proxy_cover(url):
    u = str(url or "").strip()
    if not u:
        return ""
    return "/api/copy/cover?" + urllib.parse.urlencode({"url": u})


def _norm_comic(c, rank=None):
    pw = str(c.get("path_word") or "").strip()
    authors = [
        str(a.get("name") or "").strip()
        for a in (c.get("author") or [])
        if isinstance(a, dict) and a.get("name")
    ]
    themes = [
        str(t.get("name") or "").strip()
        for t in (c.get("theme") or [])
        if isinstance(t, dict) and t.get("name")
    ]
    out = {
        "id": pw,
        "slug": pw,
        "title": str(c.get("name") or "").strip(),
        "author": ", ".join(authors),
        "thumb": _proxy_cover(c.get("cover") or ""),
        "tags": themes[:8],
        "source": "copymanga",
        "url": f"{WEB_BASE}/comic/{pw}",
        "popular": int(c.get("popular") or 0),
    }
    if rank is not None:
        out["rank"] = rank
    return out


def search(q, page=1, limit=24):
    offset = max(0, (page - 1) * limit)
    r = requests.get(
        f"{API_BASE}/search/comic",
        params={"format": "json", "limit": limit, "offset": offset, "platform": 1, "q": q},
        headers=HEADERS,
        timeout=(3, 8),
    )
    r.raise_for_status()
    res = (r.json() or {}).get("results") or {}
    rows = res.get("list") or []
    total = int(res.get("total") or 0)
    items = [_norm_comic(x) for x in rows if x.get("path_word")]
    return {"items": items, "more": offset + len(items) < total}


def rank(period="daily", page=1, limit=30):
    date_type = {"daily": "day", "weekly": "week", "monthly": "month"}.get(period, "day")
    offset = max(0, (page - 1) * limit)
    r = requests.get(
        f"{API_BASE}/ranks",
        params={"date_type": date_type, "type": 1, "limit": limit, "offset": offset, "platform": 1},
        headers=HEADERS,
        timeout=(3, 8),
    )
    r.raise_for_status()
    res = (r.json() or {}).get("results") or {}
    rows = res.get("list") or []
    total = int(res.get("total") or 0)
    items = []
    for i, row in enumerate(rows):
        c = row.get("comic") or {}
        if c.get("path_word"):
            items.append(_norm_comic(c, rank=offset + i + 1))
    return {"items": items, "more": offset + len(items) < total}


def home():
    day_items = rank("daily", 1, 16)["items"]
    week_items = rank("weekly", 1, 16)["items"]
    month_items = rank("monthly", 1, 16)["items"]
    return {
        "source": "copymanga",
        "sections": [
            {"id": "copy-day", "title": "拷贝漫画 · 今日热门", "items": day_items},
            {"id": "copy-week", "title": "拷贝漫画 · 本周排行", "items": week_items},
            {"id": "copy-month", "title": "拷贝漫画 · 本月精选", "items": month_items},
        ],
    }


def detail(path_word):
    pw = re.sub(r"[^A-Za-z0-9_-]", "", str(path_word or ""))
    if not pw:
        raise ValueError("无效作品 ID")
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _WORK_CACHE.get(pw)
    if cached and now - cached[0] < 300:
        return cached[1]
    r = requests.get(f"{API_BASE}/comic2/{pw}", params={"platform": 1}, headers=HEADERS, timeout=(3, 8))
    r.raise_for_status()
    comic = ((r.json() or {}).get("results") or {}).get("comic") or {}
    if not comic:
        raise ValueError("未找到该作品")
    chapters = []
    offset = 0
    for _ in range(5):  # up to 500 chapters
        rc = requests.get(
            f"{API_BASE}/comic/{pw}/group/default/chapters",
            params={"limit": 100, "offset": offset, "platform": 1},
            headers=HEADERS,
            timeout=(3, 8),
        )
        if rc.status_code != 200:
            break
        cres = (rc.json() or {}).get("results") or {}
        batch = cres.get("list") or []
        for ch in batch:
            if ch.get("uuid"):
                chapters.append({"id": str(ch["uuid"]), "title": str(ch.get("name") or "章节")})
        if len(batch) < 100:
            break
        offset += 100
    work = _norm_comic(comic)
    work["description"] = str(comic.get("brief") or "")
    work["chapters"] = sort_chapters(chapters)
    with _CACHE_LOCK:
        if len(_WORK_CACHE) > 64:
            _WORK_CACHE.clear()
        _WORK_CACHE[pw] = (now, work)
    return work


def chapter_info(path_word, cid):
    pw = re.sub(r"[^A-Za-z0-9_-]", "", str(path_word or ""))
    cu = re.sub(r"[^A-Za-z0-9_-]", "", str(cid or ""))
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _CHAPTER_CACHE.get((pw, cu))
    if cached and now - cached[0] < 1200:
        return cached[1], cached[2]
    r = requests.get(
        f"{API_BASE}/comic/{pw}/chapter2/{cu}", params={"platform": 1}, headers=HEADERS, timeout=(3, 10)
    )
    r.raise_for_status()
    ch = ((r.json() or {}).get("results") or {}).get("chapter") or {}
    contents = ch.get("contents") or []
    words = ch.get("words") or []
    if len(words) == len(contents) and len(contents) > 0:
        ordered = [None] * len(contents)
        for pos, widx in enumerate(words):
            if 0 <= int(widx) < len(contents):
                ordered[int(widx)] = contents[pos].get("url")
        urls = [u for u in ordered if u]
    else:
        urls = [c.get("url") for c in contents if c.get("url")]
    title = str(ch.get("name") or "章节")
    with _CACHE_LOCK:
        if len(_CHAPTER_CACHE) > 64:
            _CHAPTER_CACHE.clear()
        _CHAPTER_CACHE[(pw, cu)] = (now, urls, title)
    return urls, title
