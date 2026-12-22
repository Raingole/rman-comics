"""Private per-work collecting tools and one optional fixed-provider ISBN lookup."""

import json
import os
import re
import threading
import time
import unicodedata
import uuid
from contextlib import closing
from datetime import date, datetime, timezone
from urllib.parse import unquote, urlsplit

import requests
from flask import jsonify, request, session

PREFIX = "/api/catalog-extras"
OFFICIAL = {
    "shonenjumpplus.com",
    "www.shonenjump.com",
    "www.shueisha.co.jp",
    "www.s-manga.net",
    "www.kodansha.co.jp",
    "kodansha.us",
    "www.kadokawa.co.jp",
    "www.viz.com",
    "mangaplus.shueisha.co.jp",
    "www.shogakukan.co.jp",
    "www.yenpress.com",
    "yenpress.com",
    "www.tohan.jp",
    "www.tongli.com.tw",
    "www.kadokawa.com.tw",
}
MUSIC = {"open.spotify.com", "music.apple.com", "bandcamp.com", "soundcloud.com", "music.youtube.com"}
MERCH = OFFICIAL | {"www.goodsmile.com", "www.goodsmile.info", "www.animate.co.jp", "www.amiami.com"}
CHECKLIST = ("edition", "publisher", "contents", "condition")
TYPES = ("book", "news", "music", "merch")
LIMIT = 200


def register(app, db, seal, unseal):
    # Reuse the existing encrypted metadata design, but isolate every catalog row by user.
    with closing(db()) as connection, connection:
        connection.execute("""
            CREATE TABLE IF NOT EXISTS catalog_extras_v1 (
                uid INTEGER NOT NULL, source TEXT NOT NULL, work_id TEXT NOT NULL,
                kind TEXT NOT NULL, id TEXT NOT NULL, meta BLOB NOT NULL,
                revisited TEXT NOT NULL, PRIMARY KEY(uid, source, work_id, kind, id)
            )""")

    @app.route(PREFIX + "/<kind>", methods=["GET", "POST", "DELETE"])
    def catalog_extras(kind):
        uid = session.get("uid")
        if not session.get("logged") or type(uid) is not int or uid < 0:
            return jsonify(error="请重新登录后使用个人资料夹"), 401
        if kind in ("isbn", "news-preview"):
            if request.method != "POST":
                return jsonify(error="只支持提交查询"), 405
            body = request.get_json(silent=True)
            if not isinstance(body, dict):
                return jsonify(error="请求格式无效"), 400
            try:
                if kind == "news-preview":
                    identity(body)
                    return jsonify(items=preview_news_import(body))
                isbn = normalize_isbn(clean(body.get("isbn"), "ISBN", 30, True))
                contact = os.getenv("RMAN_OPEN_LIBRARY_CONTACT", "").strip()
                if not re.fullmatch(r"[a-zA-Z0-9._+%-]+@[a-zA-Z0-9.-]+[.][a-zA-Z]{2,63}", contact):
                    return (
                        jsonify(
                            status="not_configured", error="未配置 Open Library 查询来源，可以手工录入"
                        ),
                        503,
                    )
                book = open_library_lookup(isbn, contact)
                return jsonify(status="found" if book else "not_found", book=book)
            except ValueError as err:
                return jsonify(error=str(err)), 400
            except ISBNProviderError as err:
                return jsonify(status="unavailable", error=str(err)), 502
        if kind not in TYPES:
            return jsonify(error="未知资料类型"), 404
        try:
            body = request.args if request.method == "GET" else request.get_json(silent=True)
            if request.method != "GET" and not isinstance(body, dict):
                raise ValueError("请求格式无效")
            scope = (uid, *identity(body), kind)
            where = "uid=? AND source=? AND work_id=? AND kind=?"
            with closing(db()) as connection, connection:
                if request.method == "GET":
                    rows = connection.execute(
                        "SELECT id, meta, revisited FROM catalog_extras_v1 WHERE "
                        + where
                        + " ORDER BY revisited DESC, id LIMIT ?",
                        (*scope, LIMIT),
                    )
                    return jsonify(
                        items=[
                            dict(json.loads(unseal(blob)), id=item_id, saved=updated)
                            for item_id, blob, updated in rows
                        ]
                    )
                item_id = clean(body.get("id"), "记录编号", 32, request.method == "DELETE")
                if item_id and not re.fullmatch(r"[a-f0-9]{32}", item_id):
                    raise ValueError("记录编号无效")
                if request.method == "DELETE":
                    result = connection.execute(
                        "DELETE FROM catalog_extras_v1 WHERE " + where + " AND id=?", (*scope, item_id)
                    )
                    if not result.rowcount:
                        return jsonify(error="记录不存在"), 404
                    return jsonify(ok=True)
                record = item_data(body, kind)
                stamp = datetime.now(timezone.utc).isoformat(timespec="microseconds")
                blob = seal(json.dumps(record, ensure_ascii=False).encode())
                if item_id:
                    result = connection.execute(
                        "UPDATE catalog_extras_v1 SET meta=?, revisited=? WHERE " + where + " AND id=?",
                        (blob, stamp, *scope, item_id),
                    )
                    if not result.rowcount:
                        return jsonify(error="记录不存在"), 404
                else:
                    item_id = uuid.uuid4().hex
                    result = connection.execute(
                        "INSERT INTO catalog_extras_v1 SELECT ?,?,?,?,?,?,?"
                        " WHERE (SELECT COUNT(*) FROM catalog_extras_v1 WHERE " + where + ") < ?",
                        (*scope, item_id, blob, stamp, *scope, LIMIT),
                    )
                    if not result.rowcount:
                        return jsonify(error=f"该作品最多保存 {LIMIT} 条此类记录"), 409
                return jsonify(item=dict(record, id=item_id, saved=stamp))
        except ValueError as err:
            return jsonify(error=str(err)), 400


def clean(value, label, limit, required=False):
    if value is None and not required:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{label}必须是文字")
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f"{label}最多 {limit} 字")
    if any(unicodedata.category(ch) == "Cc" and ch not in "\n\t" for ch in value):
        raise ValueError(f"{label}包含不支持的字符")
    if required and not value:
        raise ValueError(f"请输入{label}")
    return value


def identity(body):
    source = clean(body.get("source"), "作品来源", 40, True)
    work = clean(body.get("work_id"), "作品编号", 120, True)
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", source) or any(ch.isspace() for ch in work):
        raise ValueError("作品来源或编号无效")
    return source, work


def normalize_isbn(value):
    value = re.sub(r"[\s\-‐‑]", "", unicodedata.normalize("NFKC", value)).upper()
    if not value:
        return ""
    if re.fullmatch(r"[0-9]{9}[0-9X]", value):
        digits = [int(c) if c != "X" else 10 for c in value]
        if sum(a * b for a, b in zip(digits, range(10, 0, -1))) % 11 == 0:
            value = "978" + value[:9]
            return value + str(-sum(int(c) * (1 + 2 * (i % 2)) for i, c in enumerate(value)) % 10)
    elif re.fullmatch(r"97[89][0-9]{10}", value):
        if sum(int(c) * (1 + 2 * (i % 2)) for i, c in enumerate(value)) % 10 == 0:
            return value
    raise ValueError("ISBN 校验失败，请核对 10 位或 13 位号码")


def match_key(value):
    value = unicodedata.normalize("NFKC", value).casefold()
    return "".join(ch for ch in value if ch.isalnum())


def metadata_match(record, title, aliases, author):
    key = match_key(record["name"])
    title_match = bool(key) and key in {match_key(item) for item in [title, *aliases]}
    has_author = bool(author and author != "未知作者" and record["author"])
    same_author = has_author and match_key(author) == match_key(record["author"])
    if title_match and same_author:
        return "title_author"
    if title_match and not has_author:
        return "title"
    if title_match:
        return "author_conflict"
    return "manual"


def allowed_link(value, kind):
    domains = {"news": OFFICIAL, "music": MUSIC, "merch": MERCH, "book": OFFICIAL}[kind]
    if any(ch.isspace() or unicodedata.category(ch).startswith("C") for ch in value) or "\\" in value:
        raise ValueError("链接包含不支持的字符")
    try:
        link = urlsplit(value)
        host = link.hostname
        port = link.port
    except ValueError:
        raise ValueError("链接格式无效") from None
    if (
        link.scheme != "https"
        or not host
        or link.username is not None
        or link.password is not None
        or port is not None
        or "%" in link.netloc
    ):
        raise ValueError("仅允许没有账号信息和端口的 HTTPS 链接")
    if host not in domains and not (kind == "music" and re.fullmatch(r"[a-z0-9-]+[.]bandcamp[.]com", host)):
        raise ValueError("不支持该来源。请使用表单提示中的官方链接")
    path = unquote(link.path)
    if (kind in ("news", "merch") and path in ("", "/")) or any(x in path.split("/") for x in ("..", ".")):
        raise ValueError("请填写具体公告或商品的页面地址")
    # Platform links must point at listening pages, not embedded players or a generic redirect.
    if kind == "music":
        allowed_paths = {
            "open.spotify.com": r"/(intl-[a-z]+/)?(track|album|playlist|artist)/[A-Za-z0-9]+/?",
            "music.apple.com": r"/[a-z]{2}/(album|playlist|song|artist)/[^/]+/[^/]+/?",
            "music.youtube.com": r"/(watch|playlist)/?",
            "soundcloud.com": r"/[a-zA-Z0-9_-]+/(sets/)?[a-zA-Z0-9_-]+/?",
        }
        if not re.fullmatch(allowed_paths.get(host, r"/(album|track)/[a-zA-Z0-9_-]+/?"), path):
            raise ValueError("请复制曲目、专辑或歌单页面的链接")
        if any(
            key.startswith(("url=", "redirect=", "continue=", "next="))
            for key in unquote(link.query).casefold().split("&")
        ):
            raise ValueError("不接受跳转链接")
    return value


def item_data(body, kind):
    record = {"name": clean(body.get("name"), "名称", 150, True)}
    record["notes"] = clean(body.get("notes"), "备注", 600)
    if kind == "book":
        record["isbn"] = normalize_isbn(clean(body.get("isbn"), "ISBN", 30))
        if record["isbn"] and body.get("isbn_source") == "openlibrary":
            record["isbn_source"] = "openlibrary"
        for field, label in (("author", "作者"), ("publisher", "出版社"), ("edition", "版本或卷次")):
            record[field] = clean(body.get(field), label, 100)
        checked = body.get("checked", [])
        if not isinstance(checked, list) or any(flag not in CHECKLIST for flag in checked):
            raise ValueError("对照项目无效")
        record["checked"] = [x for x in CHECKLIST if x in checked]
        title = clean(body.get("work_title"), "作品标题", 150, True)
        aliases = body.get("aliases", [])
        if not isinstance(aliases, list) or len(aliases) > 3:
            raise ValueError("作品别名无效")
        aliases = [clean(alias, "作品别名", 150) for alias in aliases]
        record["match"] = metadata_match(
            record, title, aliases, clean(body.get("work_author"), "作品作者", 150)
        )
        if body.get("confirmed") is not True:
            raise ValueError("请先核对实体书与当前作品，并确认关联")
        return record
    link = clean(body.get("url"), "来源链接", 600, kind != "merch")
    record["url"] = allowed_link(link, kind) if link else ""
    if kind == "news":
        record["notes"] = clean(body.get("notes"), "根据来源填写的摘要", 600, True)
        published = clean(body.get("published"), "原文发布日", 10)
        if published:
            try:
                if date.fromisoformat(published).isoformat() != published:
                    raise ValueError()
            except ValueError:
                raise ValueError("原文发布日应为 YYYY-MM-DD") from None
        record["published"] = published
        source_title = clean(body.get("source_title"), "来源中的作品名", 150)
        if source_title:
            record["source_title"] = source_title
            record["source_author"] = clean(body.get("source_author"), "来源中的作者", 150)
        if body.get("source_author") and not source_title:
            raise ValueError("导入记录缺少来源作品名")
    if kind == "merch":
        for field, label in (("place", "展会或门店"), ("availability", "到访或库存备注")):
            record[field] = clean(body.get(field), label, 150)
    return record


class ISBNProviderError(Exception):
    pass


_lookup_lock = threading.Lock()
_lookup_next = 0.0
_lookup_cache = {}


def _provider_text(value, limit=150):
    if not isinstance(value, str):
        return ""
    return "".join(ch for ch in value if not unicodedata.category(ch).startswith("C")).strip()[:limit]


def open_library_lookup(isbn, contact):
    global _lookup_next
    with _lookup_lock:
        now = time.monotonic()
        cached = _lookup_cache.get(isbn)
        if cached and now < cached[0]:
            return cached[1]
        if now < _lookup_next:
            raise ISBNProviderError("ISBN 查询过快，请稍后再试")
        _lookup_next = now + 1.1
    key = "ISBN:" + isbn
    try:
        # Books API documented at https://openlibrary.org/dev/docs/api/books.
        # Only the canonical ISBN and protocol fields leave R漫; never send user or work metadata.
        with requests.get(
            "https://openlibrary.org/api/books",
            params={"bibkeys": key, "jscmd": "data", "format": "json"},
            headers={"User-Agent": f"Rman/1 (book lookup; {contact})", "Accept": "application/json"},
            timeout=(2, 2),
            allow_redirects=False,
            stream=True,
        ) as response:
            if response.status_code != 200:
                raise ISBNProviderError("Open Library 暂时不可用，可以手工录入")
            raw = bytearray()
            deadline = time.monotonic() + 4
            for chunk in response.iter_content(chunk_size=1024):
                raw.extend(chunk)
                if len(raw) > 64 * 1024 or time.monotonic() > deadline:
                    raise ISBNProviderError("Open Library 返回超时或数据过大，可以手工录入")
            payload = json.loads(raw)
    except (requests.RequestException, ValueError) as exc:
        raise ISBNProviderError("Open Library 响应失败，可以手工录入") from exc
    if not isinstance(payload, dict) or (key in payload and not isinstance(payload[key], dict)):
        raise ISBNProviderError("Open Library 数据格式异常，可以手工录入")
    entry = payload.get(key, {})
    title = _provider_text(entry.get("title"))
    result = None
    if title:

        def names(field, limit):
            values = entry.get(field)
            if not isinstance(values, list):
                return ""
            return "、".join(
                _provider_text(row.get("name"), limit)
                for row in values[:5]
                if isinstance(row, dict) and _provider_text(row.get("name"), limit)
            )[:limit]

        result = {
            "isbn": isbn,
            "name": title,
            "author": names("authors", 100),
            "publisher": names("publishers", 100),
            "publication": _provider_text(entry.get("publish_date"), 100),
            "source": "Open Library",
            "url": "https://openlibrary.org/isbn/" + isbn,
        }
    with _lookup_lock:
        if len(_lookup_cache) >= 256 and isbn not in _lookup_cache:
            _lookup_cache.pop(next(iter(_lookup_cache)))
        _lookup_cache[isbn] = (time.monotonic() + (86400 if result else 3600), result)
    return result


def preview_news_import(body):
    current_title = clean(body.get("work_title"), "作品名", 150, True)
    author = clean(body.get("work_author"), "作品作者", 150)
    aliases = body.get("aliases", [])
    if not isinstance(aliases, list) or len(aliases) > 3:
        raise ValueError("作品别名无效")
    aliases = [clean(alias, "作品别名", 150) for alias in aliases]
    records = body.get("entries")
    if not isinstance(records, list) or not 1 <= len(records) <= 25:
        raise ValueError("请提供 1 至 25 条已获准导入的公告书目信息")
    preview = []
    seen = set()
    for index, value in enumerate(records, start=1):
        try:
            if not isinstance(value, dict):
                raise ValueError("每条记录需为 JSON 对象")
            news = item_data(value, "news")
            source_title = clean(value.get("work_title"), "来源中的作品名", 150, True)
            source_author = clean(value.get("work_author"), "来源中的作者", 150)
            match = metadata_match(
                {"name": source_title, "author": source_author}, current_title, aliases, author
            )
            if news["url"] in seen:
                raise ValueError("与清单中的另一条原文链接重复")
            seen.add(news["url"])
            preview.append(
                dict(
                    news,
                    index=index,
                    source_title=source_title,
                    source_author=source_author,
                    match=match,
                    review_required=True,
                )
            )
        except ValueError as err:
            preview.append({"index": index, "error": str(err), "review_required": True})
    return preview
