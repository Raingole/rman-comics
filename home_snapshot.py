import fcntl

_HS_LEADER_FD = None
"""Scheduled, encrypted homepage catalogue and cover cache."""
import copy
import hashlib
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from urllib.parse import urlencode
from flask import jsonify, request, Response
from home_sources import SOURCES

INTERVAL = 1800
BOORU = {'danbooru', 'yandere', 'safebooru'}
_guard = threading.Lock()
_entries = {False: {}, True: {}}
_running = False
_updated = 0
_stop = threading.Event()
_log = logging.getLogger(__name__)


def register(app, root, seal, unseal):
    global _entries, _updated
    folder = Path(root) / 'home_snapshot'
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    state = folder / 'catalogue.enc'

    def atomic(path, data):
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_bytes(data)
        tmp.replace(path)

    def persist():
        with _guard:
            data = json.dumps({'entries': _entries, 'updated': _updated}, ensure_ascii=False).encode()
        atomic(state, seal(data))

    try:
        if state.exists():
            saved = json.loads(unseal(state.read_bytes()))
            with _guard:
                _entries = {
                    False: saved['entries'].get('false', {}),
                    True: saved['entries'].get('true', {}),
                }
                _updated = float(saved.get('updated') or 0)
    except Exception:
        _log.warning('Homepage snapshot could not be restored')

    def client():
        c = app.test_client()
        with c.session_transaction() as s:
            s['logged'] = True
            s['csrf'] = 'homepage-cache'
        return c

    def fetch_section(source, section, adult):
        c = client()
        params = dict(section.get('params') or {}, page=1)
        if adult and source in BOORU:
            params['r18'] = '1'
        for attempt in range(90):
            response = c.get(section['path'], query_string=params)
            if response.status_code not in (200, 202):
                raise ValueError('source unavailable')
            result = response.get_json(silent=True) or {}
            if not result.get('pending') and response.status_code != 202:
                if not isinstance(result.get('items'), list):
                    raise ValueError('invalid source')
                return result['items']
            time.sleep(1)
        raise TimeoutError('source timeout')

    def fetch_cover(url):
        key = hashlib.sha256(url.encode()).hexdigest()
        target = folder / (key + '.enc')
        try:
            if target.exists() and time.time() - target.stat().st_mtime < 21600:
                return '/api/home-snapshot/cover/' + key
            c = client()
            r = c.get(url)
            mime = r.mimetype or ''
            if r.status_code != 200 or not mime.startswith('image/') or len(r.data) > 12 * 1024 * 1024:
                return ''
            atomic(target, seal(mime.encode() + b'\n' + r.data))
            return '/api/home-snapshot/cover/' + key
        except Exception:
            return ''

    def refresh():
        global _running, _updated
        with _guard:
            if _running:
                return
            _running = True
        try:
            tasks = []
            for source, config in SOURCES.items():
                for section in config['sections']:
                    tasks.append((source, section, False))
                    if source in BOORU:
                        tasks.append((source, section, True))
            cover_jobs = {}
            with ThreadPoolExecutor(max_workers=6) as pool:
                futures = {pool.submit(fetch_section, *task): task for task in tasks}
                for future in as_completed(futures):
                    source, section, adult = futures[future]
                    try:
                        items = future.result()
                    except Exception:
                        _log.warning('Homepage source failed: %s %s', source, section['id'])
                        continue
                    key = section_key(section)
                    rows = [dict(x) for x in items[:12] if isinstance(x, dict)]
                    with _guard:
                        _entries[adult][key] = rows
                        if source not in BOORU:
                            _entries[True][key] = copy.deepcopy(rows)
                    for x in rows:
                        url = cover_url(source, x, adult)
                        if url:
                            cover_jobs.setdefault(url, []).append((adult, key, str(x.get('id', ''))))
            with _guard:
                _updated = time.time()
            persist()
            with ThreadPoolExecutor(max_workers=8) as pool:
                futures = {pool.submit(fetch_cover, url): refs for url, refs in cover_jobs.items()}
                for future in as_completed(futures):
                    thumb = future.result()
                    if not thumb:
                        continue
                    with _guard:
                        for adult, key, id in futures[future]:
                            for mode in ((False, True) if not adult else (True,)):
                                for item in _entries[mode].get(key, []):
                                    if str(item.get('id', '')) == id:
                                        item['homeThumb'] = thumb
            persist()
            # Remove only old, unreferenced files owned by this cache.
            import re

            with _guard:
                live = {
                    x.get('homeThumb', '').rsplit('/', 1)[-1]
                    for entries in _entries.values()
                    for rows in entries.values()
                    for x in rows
                }
            for path in folder.iterdir():
                if (
                    re.fullmatch(r'[a-f0-9]{64}\.enc', path.name)
                    and path.stem not in live
                    and time.time() - path.stat().st_mtime > 7200
                ):
                    path.unlink(missing_ok=True)
        except Exception:
            _log.exception('Homepage snapshot refresh failed')
        finally:
            with _guard:
                _running = False

    def loop():
        global _HS_LEADER_FD
        try:
            _HS_LEADER_FD = open(str(root / ".leader_home_snapshot.lock"), "w")
            fcntl.flock(_HS_LEADER_FD, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except Exception:
            _HS_LEADER_FD = None
            return
        time.sleep(5)
        missing = any(
            section_key(sec) not in _entries[False] for cfg in SOURCES.values() for sec in cfg['sections']
        )
        if missing:
            try:
                refresh()
            except Exception:
                pass
        if _stop.wait(3):
            return
        if _updated and _stop.wait(max(0, INTERVAL - (time.time() - _updated))):
            return
        while not _stop.is_set():
            start = time.monotonic()
            refresh()
            _stop.wait(max(60, INTERVAL - (time.monotonic() - start)))

    _disk_version = [None]

    def _sync_from_disk():
        global _entries, _updated
        if _HS_LEADER_FD is not None:
            return
        try:
            st = state.stat()
            version = (st.st_ino, st.st_mtime_ns, st.st_size)
            if version == _disk_version[0]:
                return
            saved = json.loads(unseal(state.read_bytes()))
            entries = saved['entries']
            restored = {False: entries.get('false', {}), True: entries.get('true', {})}
            with _guard:
                _entries = restored
                _updated = float(saved.get('updated') or 0)
                _disk_version[0] = version
        except (OSError, ValueError, KeyError, TypeError):
            _log.warning('Homepage snapshot sync failed')

    @app.get('/api/home-snapshot')
    def home_snapshot_data():
        _sync_from_disk()
        adult = request.args.get('r18') == '1'
        with _guard:
            return jsonify(entries=copy.deepcopy(_entries[adult]), updated=_updated, refreshing=_running)

    @app.get('/api/home-snapshot/cover/<key>')
    def home_snapshot_cover(key):
        import re

        if not re.fullmatch(r'[a-f0-9]{64}', key):
            return '', 404
        path = folder / (key + '.enc')
        if not path.exists():
            return '', 404
        raw = unseal(path.read_bytes())
        mime, data = raw.split(b'\n', 1)
        return Response(data, mimetype=mime.decode(), headers={'Cache-Control': 'private, max-age=1800'})

    threading.Thread(target=loop, name='home-snapshot', daemon=True).start()


def section_key(section):
    return section['path'] + '?' + urlencode(section.get('params') or {})


def cover_url(source, item, adult):
    if source == 'jm':
        return '/api/jm-cover/' + str(item.get('id', ''))
    url = item.get('thumb') or ''
    if source in BOORU and item.get('r18') and adult:
        url += ('&' if '?' in url else '?') + 'r18=1'
    return url if isinstance(url, str) and url.startswith('/api/') and not url.startswith('//') else ''
