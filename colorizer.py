import os
import re
import hashlib
from pathlib import Path

from flask import jsonify, request, Response

DATA_DIR = Path(os.environ.get('DATA_DIR', '/data'))
CACHE_DIR = DATA_DIR / 'colorized'
COLORIZER_URL = os.environ.get('COLORIZER_URL', 'http://manga-colorizer:8090/colorize')
_quota_until = {}
_QUOTA_COOLDOWN = 900


def register(app):
    @app.get('/api/colorized/<name>')
    def serve_colorized(name):
        if not re.fullmatch(r'[0-9a-f]{64}\.jpg', name or ''):
            return jsonify(error='无效文件'), 400
        p = CACHE_DIR / name
        if not p.exists():
            return jsonify(error='未找到上色缓存'), 404
        out = Response(p.read_bytes(), mimetype='image/jpeg')
        out.headers['Cache-Control'] = 'private, max-age=86400'
        return out

    @app.post('/api/colorize-page')
    def colorize_page():
        body = request.get_json(silent=True) or {}
        src = str(body.get('src') or '').strip()
        if (
            not src.startswith(
                (
                    '/api/image/',
                    '/api/pixiv-media/',
                    '/api/jm-preview/',
                    '/api/copy/page/',
                    '/api/komiic/page/',
                    '/api/dong/page/',
                    '/api/dm5/page/',
                    '/api/bao/page/',
                    '/api/yy/chapter/',
                    '/api/mangadex/chapter/',
                    '/api/booru/',
                )
            )
            or '..' in src
            or '@' in src
            or '//' in src
        ):
            raise ValueError('无效的图片路径')

        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        fname = hashlib.sha256(src.encode('utf-8')).hexdigest() + '.jpg'
        out_path = CACHE_DIR / fname
        if out_path.exists():
            return jsonify(url='/api/colorized/' + fname, cached=True)
        return jsonify(url='', cached=False)
