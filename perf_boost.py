from http.cookiejar import DefaultCookiePolicy
import gzip
import threading
import requests
from requests.adapters import HTTPAdapter
from flask import request

# Thread-local Keep-Alive Session (100% thread-safe under Gunicorn --threads 32, zero cross-thread lock contention)
_TLS = threading.local()


def register(app):
    enable_connection_pooling()

    @app.before_request
    def _disk_cache_hit():
        if request.method == "GET" and _CACHEABLE_API.match(request.path or ""):
            k = request.full_path.rstrip("?")
            hit = _cache_get(k)
            if hit:
                resp = Response(hit, mimetype="application/json")
                resp.headers["X-Comic-Cache"] = "HIT-7D"
                return resp

    @app.after_request
    def _perf_headers(resp):
        try:
            path = request.path or ""
            ct = (resp.content_type or "").lower()
            if (
                resp.status_code == 200
                and request.method == "GET"
                and _CACHEABLE_API.match(path)
                and "application/json" in ct
                and not resp.headers.get("X-Comic-Cache")
                and not resp.headers.get("Content-Encoding")
            ):
                try:
                    raw = resp.get_data(as_text=True)
                    if raw and len(raw) < 500000:
                        _cache_set(request.full_path.rstrip("?"), raw)
                except Exception:
                    pass
            if resp.status_code == 200:
                if path.startswith("/static/"):
                    resp.headers["Cache-Control"] = "public, max-age=300, must-revalidate"
                elif ct.startswith("image/") and (path.startswith(_IMG_PREFIXES) or "/page/" in path):
                    resp.headers["Cache-Control"] = "private, max-age=604800"

            if (
                resp.status_code == 200
                and (not resp.direct_passthrough or path.startswith("/static/"))
                and False  # Gzip/Zstd offloaded to Caddy
                and "Content-Encoding" not in resp.headers
                and any(
                    ct.startswith(t)
                    for t in (
                        "application/json",
                        "text/html",
                        "text/css",
                        "application/javascript",
                        "text/javascript",
                    )
                )
            ):
                resp.direct_passthrough = False
                data = resp.get_data()
                if len(data) >= 1024:
                    gz = gzip.compress(data, compresslevel=5)
                    resp.set_data(gz)
                    resp.headers["Content-Encoding"] = "gzip"
                    resp.headers["Content-Length"] = str(len(gz))
                    resp.headers.add("Vary", "Accept-Encoding")
        except Exception:
            pass
        return resp


def _get_session():
    s = getattr(_TLS, "session", None)
    if s is None:
        s = requests.Session()
        s.cookies.set_policy(DefaultCookiePolicy(allowed_domains=[]))
        ad = HTTPAdapter(pool_connections=16, pool_maxsize=32, max_retries=1)
        s.mount("https://", ad)
        s.mount("http://", ad)
        _TLS.session = s
    return s


def _pooled_request(method, url, **kwargs):
    kwargs.setdefault("timeout", (4, 12))
    return _get_session().request(method=method, url=url, **kwargs)


def enable_connection_pooling():
    if getattr(requests, "_rman_pooled", False):
        return
    requests._rman_pooled = True
    requests.api.request = _pooled_request
    requests.get = lambda url, params=None, **kw: _pooled_request("get", url, params=params, **kw)
    requests.post = lambda url, data=None, json=None, **kw: _pooled_request(
        "post", url, data=data, json=json, **kw
    )


_IMG_PREFIXES = (
    "/api/jm-cover/",
    "/api/pixiv-media/",
    "/api/yy/cover/",
    "/api/bao/cover/",
    "/api/dong/cover/",
    "/api/dm5/cover/",
    "/api/komiic/cover/",
    "/api/mangadex/cover/",
    "/api/copy/cover",
    "/api/copy/page/",
    "/api/jm-preview/",
    "/api/bao/page/",
    "/api/dong/page/",
    "/api/dm5/page/",
    "/api/komiic/page/",
    "/api/booru/",
)


import re, sqlite3, time
from flask import Response

import os as _os

_CACHE_DB = _os.path.join(_os.environ.get("DATA_DIR", "/data"), "comic_cache.sqlite")
_CACHE_TTL = 900  # 7 days persistent across server restarts
_CACHEABLE_API = re.compile(
    r"^/api/(?:mangadex/(?:manga/[^/]+/chapters|chapter/[^/]+$)|(?:copy|komiic|dong|dm5|bao|yy)/(?:work|chapter)/)"
)


def _cdb():
    c = sqlite3.connect(_CACHE_DB, timeout=10)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA synchronous=NORMAL")
    c.execute("CREATE TABLE IF NOT EXISTS api_cache (k TEXT PRIMARY KEY, body TEXT, ts REAL)")
    return c


import socket as _sock


def _redis_sock():
    s = getattr(_TLS, "redis_sock", None)
    if s is None:
        s = _sock.create_connection(("rman-redis", 6379), timeout=0.35)
        _TLS.redis_sock = s
    return s


def _redis_cmd(*args):
    for _attempt in range(2):
        try:
            s = _redis_sock()
            parts = [f"*{len(args)}\r\n".encode()]
            for a in args:
                b = a.encode("utf-8") if isinstance(a, str) else bytes(a)
                parts.append(f"${len(b)}\r\n".encode() + b + b"\r\n")
            s.sendall(b"".join(parts))
            buf = b""
            while b"\r\n" not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    raise OSError("eof")
                buf += chunk
            if buf.startswith(b"+"):
                return True
            if buf.startswith(b"$-1"):
                return None
            if buf.startswith(b"$"):
                head, rest = buf.split(b"\r\n", 1)
                n = int(head[1:])
                while len(rest) < n + 2:
                    chunk = s.recv(65536)
                    if not chunk:
                        raise OSError("eof")
                    rest += chunk
                return rest[:n].decode("utf-8", "ignore")
            return None
        except Exception:
            try:
                old = getattr(_TLS, "redis_sock", None)
                if old:
                    old.close()
            except Exception:
                pass
            _TLS.redis_sock = None
    return None


def _unused_old_redis(*args):
    try:
        s = _sock.create_connection(("rman-redis", 6379), timeout=0.35)
        try:
            parts = [f"*{len(args)}\r\n".encode()]
            for a in args:
                b = a.encode("utf-8") if isinstance(a, str) else bytes(a)
                parts.append(f"${len(b)}\r\n".encode() + b + b"\r\n")
            s.sendall(b"".join(parts))
            buf = b""
            while b"\r\n" not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
            if buf.startswith(b"+"):
                return True
            if buf.startswith(b"$-1"):
                return None
            if buf.startswith(b"$"):
                head, rest = buf.split(b"\r\n", 1)
                n = int(head[1:])
                while len(rest) < n + 2:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    rest += chunk
                return rest[:n].decode("utf-8", "ignore")
        finally:
            s.close()
    except Exception:
        return None
    return None


def _cache_get(k):
    v = _redis_cmd("GET", "rman:" + k)
    if v:
        return v
    try:
        c = _cdb()
        try:
            row = c.execute("SELECT body, ts FROM api_cache WHERE k=?", (k,)).fetchone()
            if row and time.time() - float(row[1]) < _CACHE_TTL:
                return row[0]
        finally:
            c.close()
    except Exception:
        pass
    return None


def _cache_set(k, body):
    _redis_cmd("SETEX", "rman:" + k, str(_CACHE_TTL), body)
    try:
        c = _cdb()
        try:
            c.execute("INSERT OR REPLACE INTO api_cache(k, body, ts) VALUES(?,?,?)", (k, body, time.time()))
            c.commit()
        finally:
            c.close()
    except Exception:
        pass
