import threading

_CACHE_LOCK = threading.Lock()
import math
import re
import time
import urllib.parse
import requests

# Intent definitions: keywords -> intent key, label, preferred sites, weight profile
INTENT_RULES = [
    (
        "id",
        "编号 / 车号",
        r"(?:^|\s)(?:jm\s*\d{4,10}|\d{5,10}|pid\s*\d+|id[:：]\s*\d+)(?:\s|$)",
        {"jm": 1.35, "pixiv": 1.25, "danbooru": 1.15},
    ),
    (
        "r18",
        "R18 / 本子",
        r"r18|r-18|nsfw|本子|同人志|里番|工口|成人|色图|涩图|绅士|18禁",
        {"jm": 1.45, "yandere": 1.35, "pixiv": 1.2, "danbooru": 1.15},
    ),
    (
        "illust",
        "插画 / 插图",
        r"插画|插图|壁纸|美图|立绘|头像|同人图|画集|原画|cg|pixiv|p站|图包|高清图",
        {"pixiv": 1.45, "danbooru": 1.35, "safebooru": 1.3, "yandere": 1.3},
    ),
    (
        "novel",
        "小说 / 轻小说",
        r"小说|轻小说|文库|同人文|文字|web版|文库版",
        {"pixiv": 1.4, "mangadex": 0.9},
    ),
    (
        "manga",
        "书籍 / 连载漫画",
        r"漫画|连载|单行本|全本|全集|话|卷|汉化|生肉|熟肉|韩漫|日漫|国漫|条漫",
        {
            "mangadex": 1.3,
            "komiic": 1.3,
            "copymanga": 1.35,
            "baozimh": 1.25,
            "yymanhua": 1.25,
            "dongman": 1.2,
            "dm5": 1.2,
            "lezhin": 1.15,
        },
    ),
    (
        "long",
        "长篇 / 多章节",
        r"长篇|大长篇|百话|100话|多章|连载中|追更|耐看",
        {
            "mangadex": 1.25,
            "komiic": 1.25,
            "copymanga": 1.3,
            "baozimh": 1.2,
            "yymanhua": 1.2,
            "dongman": 1.15,
            "dm5": 1.15,
        },
    ),
    (
        "completed",
        "已完结",
        r"完结|已完结|全套|一口气看完",
        {"mangadex": 1.2, "komiic": 1.2, "copymanga": 1.25, "baozimh": 1.15},
    ),
    (
        "high_score",
        "高分 / 精选",
        r"高分|神作|经典|好评|口碑|排行|推荐|必看|精选",
        {"mangadex": 1.2, "komiic": 1.2, "copymanga": 1.25, "pixiv": 1.15},
    ),
    (
        "author",
        "作者 / 画师",
        r"(?:作者|画师|老师|出品|作画|原作)[:：\s]|^by\s+",
        {"pixiv": 1.3, "mangadex": 1.2, "komiic": 1.15},
    ),
    (
        "tag",
        "题材 / 标签",
        r"#|热血|恋爱|悬疑|异世界|转生|治愈|搞笑|科幻|机甲|百合|耽美|后宫|智斗|末日|校园|奇幻|冒险|日常|黑暗|复仇|推理|恐怖|运动|美食|职场|魔法|穿越|爽漫|纯爱|催泪|搞笑",
        {"mangadex": 1.15, "komiic": 1.15, "pixiv": 1.15, "danbooru": 1.15},
    ),
]

STRIP_WORDS = re.compile(
    r"(?:^|\s)(?:漫画|插画|插图|壁纸|美图|小说|轻小说|连载|长篇|已完结|完结|高分|神作|推荐|r18|r-18|nsfw|本子|同人志|作者[:：]?|画师[:：]?)(?=\s|$)",
    re.I,
)

_BGM_CACHE = {}  # query -> (ts, list of dicts)


def parse_intent(query, explicit_mode="all"):
    q = str(query or "").strip()
    low = q.lower()
    intents = []
    labels = []
    site_boosts = {}

    for key, label, pattern, boosts in INTENT_RULES:
        if re.search(pattern, low, re.I):
            intents.append(key)
            labels.append(label)
            for sid, mult in boosts.items():
                site_boosts[sid] = max(site_boosts.get(sid, 1.0), mult)

    if explicit_mode == "author" and "author" not in intents:
        intents.append("author")
        labels.append("作者 / 画师")
    elif explicit_mode == "tag" and "tag" not in intents:
        intents.append("tag")
        labels.append("题材 / 标签")
    elif explicit_mode == "id" and "id" not in intents:
        intents.append("id")
        labels.append("编号 / 车号")

    # Default intent: if no specific media type detected, treat as general manga/book + illust
    if not any(k in intents for k in ("manga", "illust", "novel", "id", "r18")):
        intents.append("manga")
        labels.append("书籍 / 漫画优先")

    # Clean query for upstream search if user typed intent words like "流萤 插画"
    cleaned = STRIP_WORDS.sub(" ", q).strip()
    search_q = cleaned if len(cleaned) >= 2 else q

    # Dynamic weight profile based on detected intents
    weights = {
        "title": 0.30,
        "chapters": 0.22,  # Heavy weight on serialization chapter count for books/manga!
        "bangumi": 0.18,  # Bangumi search rank & score weight
        "tag": 0.10,
        "author": 0.08,
        "personal": 0.07,
        "consensus": 0.05,
    }
    if "illust" in intents and "manga" not in intents:
        weights.update(
            {
                "title": 0.34,
                "chapters": 0.04,
                "bangumi": 0.06,
                "tag": 0.26,
                "author": 0.16,
                "personal": 0.09,
                "consensus": 0.05,
            }
        )
    elif "long" in intents or "completed" in intents:
        weights.update(
            {
                "title": 0.24,
                "chapters": 0.32,
                "bangumi": 0.20,
                "tag": 0.08,
                "author": 0.06,
                "personal": 0.06,
                "consensus": 0.04,
            }
        )
    elif "tag" in intents:
        weights.update(
            {
                "title": 0.22,
                "chapters": 0.18,
                "bangumi": 0.16,
                "tag": 0.24,
                "author": 0.06,
                "personal": 0.08,
                "consensus": 0.06,
            }
        )
    elif "author" in intents:
        weights.update(
            {
                "title": 0.18,
                "chapters": 0.15,
                "bangumi": 0.12,
                "tag": 0.08,
                "author": 0.35,
                "personal": 0.07,
                "consensus": 0.05,
            }
        )
    elif "high_score" in intents:
        weights.update(
            {
                "title": 0.22,
                "chapters": 0.22,
                "bangumi": 0.32,
                "tag": 0.08,
                "author": 0.06,
                "personal": 0.06,
                "consensus": 0.04,
            }
        )

    return {
        "intents": intents,
        "labels": labels[:4],
        "search_q": search_q,
        "site_boosts": site_boosts,
        "weights": weights,
    }


def fetch_bangumi_ranking(query, timeout=3.5):
    """Fetch Bangumi book/manga search ranking to boost book/manga results."""
    q = str(query or "").strip()
    if not q or len(q) < 2:
        return {}
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _BGM_CACHE.get(q)
    if cached and now - cached[0] < 600:
        return cached[1]
    out = {}
    try:
        url = "https://api.bgm.tv/search/subject/" + urllib.parse.quote(q)
        r = requests.get(
            url,
            params={"type": 1, "responseGroup": "medium", "max_results": 20},
            headers={"User-Agent": "RMan/1.0 (https://github.com/rman)"},
            timeout=(2.0, timeout),
        )
        if r.status_code == 200:
            items = (r.json() or {}).get("list") or []
            total = max(1, len(items))
            for idx, it in enumerate(items):
                rank_score = 1.0 - (idx / (total + 2.0))  # 1.0 for #1, smoothly decaying
                rating = float(((it.get("rating") or {}).get("score")) or 0.0)
                rating_norm = min(1.0, rating / 9.0) if rating > 0 else 0.5
                eps = int(it.get("eps") or it.get("eps_count") or 0)
                bgm_val = 0.60 * rank_score + 0.40 * rating_norm
                info = {
                    "bgm_score": round(bgm_val, 3),
                    "bgm_rating": rating,
                    "bgm_rank": idx + 1,
                    "bgm_eps": eps,
                }
                for nm in (it.get("name_cn"), it.get("name")):
                    nm = str(nm or "").strip()
                    if nm:
                        key = re.sub(r"[\s\W_]+", "", nm.lower())
                        if key and (key not in out or out[key]["bgm_score"] < bgm_val):
                            out[key] = info
    except Exception:
        pass
    with _CACHE_LOCK:
        if len(_BGM_CACHE) > 256:
            _BGM_CACHE.clear()
        _BGM_CACHE[q] = (now, out)
    return out


def extract_chapter_count(item, bgm_info=None):
    """Extract chapter/volume count from item metadata or Bangumi."""
    for k in ("chapters_count", "chapter_count", "chapters", "total_chapters", "latest_chapter", "pages"):
        v = item.get(k)
        if isinstance(v, (int, float)) and v > 0 and k != "pages":
            return int(v)
        if isinstance(v, list) and len(v) > 0:
            return len(v)
        if isinstance(v, str):
            m = re.search(r"(\d+)", v)
            if m:
                return int(m.group(1))
    # Try parsing from title/meta/status e.g. "更新至153话" / "全200话"
    for txt in (item.get("status"), item.get("latest"), item.get("meta"), item.get("subtitle")):
        if txt:
            m = re.search(r"(\d+)\s*(?:话|話|章|回|集|ch)", str(txt), re.I)
            if m:
                return int(m.group(1))
    if bgm_info and bgm_info.get("bgm_eps", 0) > 0:
        return int(bgm_info["bgm_eps"])
    return 0


def chapter_weight(ch_count):
    """Smoothly reward longer / more complete serialized manga (0.0 .. 1.0)."""
    if ch_count <= 0:
        return 0.15
    # 10 ch -> ~0.46, 50 ch -> ~0.75, 150 ch -> ~0.95, 250+ ch -> 1.0
    return min(1.0, math.log1p(ch_count) / math.log1p(220))
