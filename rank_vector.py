import os
import fcntl

_RV_LEADER_FD = None
"""Rank-page vector library: ingest every site's rank/home sections into PostgreSQL + pgvector."""
import time
import threading
import requests
from flask import jsonify, request, session
from flask.sessions import SecureCookieSessionInterface
import vector_engine as ve

_flask_app = None
_started = False
_state = {'running': False, 'last_run': 0.0, 'last_count': 0, 'last_error': '', 'per_source': {}}
_lock = threading.Lock()
R18_SOURCES = {'jm', 'yandere'}
INTERVAL = 3 * 3600


def register(app):
    global _flask_app, _started
    _flask_app = app
    if not _started:
        _started = True
        global _RV_LEADER_FD
    try:
        _RV_LEADER_FD = open(
            os.path.join(os.environ.get('DATA_DIR', '/data'), '.leader_rank_vector.lock'), "w"
        )
        fcntl.flock(_RV_LEADER_FD, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except Exception:
        _RV_LEADER_FD = None
    if _RV_LEADER_FD is not None:
        threading.Thread(target=_loop, daemon=True).start()

    @app.get('/api/rank-vector/status')
    def rv_status():
        return jsonify(**{k: v for k, v in _state.items()})

    @app.post('/api/rank-vector/ingest')
    def rv_ingest():
        if session.get('role') not in (None, 'admin'):
            return jsonify(error='仅管理员可操作'), 403
        threading.Thread(target=run_once, daemon=True).start()
        return jsonify(ok=True, started=True)


def _cookie():
    ser = SecureCookieSessionInterface().get_signing_serializer(_flask_app)
    return 'session=' + ser.dumps(
        {'logged': True, 'csrf': 'rv', 'role': 'admin', 'username': 'admin', 'uid': 0}
    )


def _fetch(path, params):
    r = requests.get(
        'http://127.0.0.1:8080' + path, params=params, headers={'Cookie': _cookie()}, timeout=(8, 40)
    )
    if r.status_code != 200:
        return []
    d = r.json()
    if d.get('pending'):
        return []
    return d.get('items') or []


def _ingest_item(source, x, rank_idx, total, section_weight):
    title = str(x.get('title') or '').strip()
    if not title:
        return False
    ext_id = str(x.get('id') or '')
    r18 = bool(source in R18_SOURCES or x.get('r18') or x.get('xRestrict') or x.get('x_restrict'))
    wid = ve.upsert_work(
        title=title,
        source=source,
        external_id=ext_id,
        author=str(x.get('author') or ''),
        tags=x.get('tags') or [],
        cover=str(x.get('thumb') or x.get('cover') or ''),
        r18=r18,
    )
    if not wid:
        return False
    # Popularity = rank position inside the section (top = 100) weighted by section importance
    pop = max(0.0, (total - rank_idx) / max(1, total)) * 100.0 * section_weight
    with ve.connect() as conn:
        with conn.cursor() as cur:
            cur.execute(
                'UPDATE works SET popularity = GREATEST(COALESCE(popularity,0), %s), r18 = (r18 OR %s) WHERE id=%s',
                (pop, r18, wid),
            )
        conn.commit()
    return True


def ingest_all():
    from home_sources import SOURCES

    ve.init_schema()
    total_added = 0
    per_source = {}
    for sid, cfg in SOURCES.items():
        added = 0
        for sec in cfg.get('sections', []):
            weight = {'recommended': 0.8, 'mainstream': 1.0, 'hot': 0.9}.get(sec.get('id'), 0.7)
            for page in (1, 2):
                try:
                    items = _fetch(sec['path'], {**(sec.get('params') or {}), 'page': page})
                except Exception:
                    items = []
                for i, x in enumerate(items):
                    try:
                        if _ingest_item(
                            sid, x, i + (page - 1) * len(items), max(1, len(items) * 2), weight
                        ):
                            added += 1
                    except Exception:
                        continue
                time.sleep(0.8)
        per_source[sid] = added
        total_added += added
    return total_added, per_source


def run_once():
    with _lock:
        if _state['running']:
            return False
        _state['running'] = True
    try:
        n, per = ingest_all()
        _state.update(last_run=time.time(), last_count=n, last_error='', per_source=per)
    except Exception as e:
        _state.update(last_run=time.time(), last_error=str(e)[:200])
    finally:
        _state['running'] = False
    return True


def _loop():
    time.sleep(90)
    while True:
        try:
            run_once()
        except Exception:
            pass
        time.sleep(INTERVAL)
