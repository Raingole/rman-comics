"""Unified capability registry for all Rman comic/illustration sources."""

from flask import jsonify

SOURCES = {
    'lezhin': {
        'id': 'lezhin',
        'name': 'Lezhin US',
        'group': 'webtoon',
        'r18': False,
        'lang': ['en'],
        'capabilities': ['home', 'preview', 'chapters', 'read'],
    },
    'komiic': {
        'id': 'komiic',
        'name': 'Komiic',
        'group': 'manga',
        'r18': False,
        'lang': ['zh-hk', 'zh'],
        'capabilities': ['home', 'search', 'chapters', 'read', 'render'],
    },
    'dm5': {
        'id': 'dm5',
        'name': 'DM5 动漫屋',
        'group': 'manga',
        'r18': False,
        'lang': ['zh'],
        'capabilities': ['home', 'chapters', 'read', 'render'],
    },
    'dongman': {
        'id': 'dongman',
        'name': '动漫啦',
        'group': 'manga',
        'r18': False,
        'lang': ['zh'],
        'capabilities': ['home', 'search', 'chapters', 'read', 'render'],
    },
    'baozimh': {
        'id': 'baozimh',
        'name': '包子漫画',
        'group': 'manga',
        'r18': False,
        'lang': ['zh'],
        'capabilities': ['home', 'search', 'chapters', 'read', 'download', 'render'],
    },
    'yymanhua': {
        'id': 'yymanhua',
        'name': 'YY漫画',
        'group': 'manga',
        'r18': False,
        'lang': ['zh'],
        'capabilities': ['home', 'search', 'rank', 'chapters', 'read', 'download', 'render'],
    },
    'mangadex': {
        'id': 'mangadex',
        'name': 'MangaDex',
        'group': 'manga',
        'r18': False,
        'lang': ['zh', 'zh-hk', 'en', 'ja', 'ko'],
        'capabilities': ['home', 'search', 'rank', 'chapters', 'read', 'download', 'status', 'render'],
    },
    'jm': {
        'id': 'jm',
        'name': 'JMComic',
        'group': 'manga',
        'r18': True,
        'lang': ['zh'],
        'capabilities': ['home', 'search', 'rank', 'chapters', 'read', 'download'],
    },
    'pixiv': {
        'id': 'pixiv',
        'name': 'Pixiv',
        'group': 'gallery',
        'r18': False,
        'lang': ['ja', 'zh', 'en'],
        'capabilities': ['home', 'search', 'rank', 'read', 'download'],
    },
    'danbooru': {
        'id': 'danbooru',
        'name': 'Danbooru',
        'group': 'gallery',
        'r18': False,
        'lang': ['en'],
        'capabilities': ['home', 'search', 'rank', 'read', 'download'],
    },
    'yandere': {
        'id': 'yandere',
        'name': 'Yande.re',
        'group': 'gallery',
        'r18': True,
        'lang': ['en'],
        'capabilities': ['home', 'search', 'rank', 'read', 'download'],
    },
    'safebooru': {
        'id': 'safebooru',
        'name': 'Safebooru',
        'group': 'gallery',
        'r18': False,
        'lang': ['en'],
        'capabilities': ['home', 'search', 'rank', 'read', 'download'],
    },
}


def register(app):
    @app.get('/api/sources/capabilities')
    def sources_capabilities():
        return jsonify(sources=list(SOURCES.values()))


def get_source(source_id):
    return SOURCES.get(str(source_id or '').strip())


def list_sources(include_r18=False):
    return [v for v in SOURCES.values() if include_r18 or not v['r18']]
