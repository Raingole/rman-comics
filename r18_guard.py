import json
import re
from flask import request

R18_SOURCES = {"jm", "yandere"}

# Strict multilingual R18 / NSFW keyword & regex pattern (CN / JP / EN / KR)
R18_REGEX = re.compile(
    r"(?:"
    r"\br[\s_-]?18g?\b|\b18\s*[+＋禁]|\bnsfw\b|\bhentai\b|\bporn(?:ographic)?\b|\berotica?\b|"
    r"\buncensored\b|\bahegao\b|\bpaizuri\b|\bfutanari\b|\bnetorare\b|\bntr\b|\bbondage\b|\bbdsm\b|"
    r"\bnude\b|\bnaked\b|\bnipples?\b|\bpussy\b|\bpenis\b|\bcock\b|\bvagina\b|\bsex\b|\bcum\b|\bcreampie\b|"
    r"\brape\b|\bgangbang\b|\bfellatio\b|\bblowjob\b|\bhandjob\b|\bfootjob\b|\bmasturbat\w*\b|\borgasm\b|"
    r"\blactation\b|\bimpregnat\w*\b|\bbukkake\b|\bsex_toy\b|\bdildo\b|\bvibrator\b|\bpanties\b.*\bspread\b|"
    r"成人向|成人漫|成年コミック|工口|里番|裏番|无修正|無修正|無碼|无码|步兵|骑兵|调教|調教|凌辱|陵辱|"
    r"拘束|催眠|牛头人|牛頭人|痴汉|痴漢|露出|白浊|白濁|颜射|顔射|中出|中出し|后入|後入|乳交|足交|口交|"
    r"自慰|绝顶|絕頂|高潮|母乳|榨精|搾精|精液|淫纹|淫紋|淫乱|淫亂|肉便器|性奴|援交|破处|破處|乱伦|亂倫|"
    r"性交|性爱|性愛|做爱|做愛|强暴|強暴|轮奸|輪姦|群交|阿黑颜|阿黑顏|扶她|伪娘.*h|本子|同人志.*18|"
    r"エロ|アダルト|フェラ|パイズリ|おっぱい|まんこ|ちんこ|中だし|巨乳.*淫|爆乳.*淫|性処理|発情|"
    r"성인|19금|야동|노모|근친"
    r")",
    re.I,
)

# API paths where global R18 response filtering applies when r18 != 1
_FILTER_PREFIXES = (
    "/api/home",
    "/api/rank",
    "/api/pixiv-rank",
    "/api/mangadex/",
    "/api/komiic/",
    "/api/copy/",
    "/api/yy/",
    "/api/bao/",
    "/api/dong/",
    "/api/dm5/",
    "/api/lezhin/",
    "/api/booru/",
    "/api/search",
    "/api/grok-search",
    "/api/recommendations",
    "/api/work-favorites",
    "/api/history",
    "/api/library",
    "/api/pixiv-author",
    "/api/pixiv-bookmarks",
    "/api/pixiv-novels",
    "/api/relations",
)


def register(app):
    @app.after_request
    def _enforce_r18_filter(resp):
        try:
            if resp.status_code != 200 or resp.direct_passthrough:
                return resp
            path = request.path or ""
            if not path.startswith(_FILTER_PREFIXES):
                return resp
            if _request_allows_r18():
                return resp
            ct = (resp.content_type or "").lower()
            if "application/json" not in ct or resp.headers.get("Content-Encoding"):
                return resp
            raw = resp.get_data(as_text=True)
            if not raw or len(raw) > 2_000_000:
                return resp
            data = json.loads(raw)
            filtered = _filter_payload(data)
            new_raw = json.dumps(filtered, ensure_ascii=False)
            if len(new_raw) != len(raw):
                resp.set_data(new_raw.encode("utf-8"))
                resp.headers["Content-Length"] = str(len(resp.get_data()))
        except Exception:
            pass
        return resp


def is_r18_item(item):
    if not isinstance(item, dict):
        return False
    # 1. Explicit flags & ratings
    if item.get("r18") or item.get("is_r18") or item.get("nsfw") or item.get("adult"):
        return True
    try:
        if int(item.get("xRestrict") or item.get("x_restrict") or 0) >= 1:
            return True
    except Exception:
        pass
    rating = str(item.get("contentRating") or item.get("rating") or "").strip().lower()
    if rating in ("erotica", "pornographic", "explicit", "questionable", "e", "q", "r18", "18+", "adult"):
        return True
    restrict = item.get("restrict")
    if isinstance(restrict, dict):
        try:
            if int(restrict.get("value") or 0) >= 1:
                return True
        except Exception:
            pass

    # 2. Source-level R18 check
    src = str(item.get("source") or "").strip().lower()
    if src in R18_SOURCES:
        return True

    # 3. Deep text + tag scan (title, tags, author, description)
    parts = [
        str(item.get("title") or ""),
        str(item.get("canonical_title") or ""),
        str(item.get("name") or ""),
        str(item.get("description") or "")[:300],
    ]
    tags = item.get("tags") or item.get("tags_json") or []
    if isinstance(tags, str):
        parts.append(tags)
    elif isinstance(tags, list):
        parts.extend(str(t) for t in tags[:25])
    blob = " ".join(parts)
    if blob and R18_REGEX.search(blob):
        return True
    return False


def _filter_payload(obj):
    if isinstance(obj, list):
        return [_filter_payload(x) for x in obj if not (isinstance(x, dict) and is_r18_item(x))]
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            if k in (
                "items",
                "list",
                "results",
                "art",
                "novels",
                "works",
                "recommendations",
            ) and isinstance(v, list):
                out[k] = [x for x in v if not (isinstance(x, dict) and is_r18_item(x))]
            elif k == "sections" and isinstance(v, list):
                out[k] = [_filter_payload(sec) for sec in v]
            elif k == "entries" and isinstance(v, dict):
                out[k] = {
                    ek: (
                        [x for x in ev if not (isinstance(x, dict) and is_r18_item(x))]
                        if isinstance(ev, list)
                        else ev
                    )
                    for ek, ev in v.items()
                }
            else:
                out[k] = v
        return out
    return obj


def _request_allows_r18():
    if str(request.args.get("r18") or "").lower() in ("1", "true", "yes"):
        return True
    if str(request.headers.get("X-R18-Mode") or "").lower() in ("1", "true", "yes"):
        return True
    if request.is_json:
        b = request.get_json(silent=True) or {}
        if isinstance(b, dict) and str(b.get("r18") or "").lower() in ("1", "true", "yes"):
            return True
    return False
