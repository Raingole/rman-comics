"""Homepage adapters. Each section points to a source-backed R漫 API."""

from flask import jsonify

SOURCES = {
    'lezhin': {
        'name': 'Lezhin US',
        'sections': [
            {'id': 'recommended', 'title': '实时榜', 'path': '/api/lezhin/home', 'params': {}},
            {'id': 'new', 'title': '最近更新', 'path': '/api/lezhin/new', 'params': {}},
        ],
    },
    'copymanga': {
        'name': '拷贝漫画',
        'sections': [
            {
                'id': 'copy-day',
                'title': '今日热门',
                'path': '/api/copy/rank',
                'params': {'period': 'daily'},
            },
            {
                'id': 'copy-week',
                'title': '本周排行',
                'path': '/api/copy/rank',
                'params': {'period': 'weekly'},
            },
            {
                'id': 'copy-month',
                'title': '本月精选',
                'path': '/api/copy/rank',
                'params': {'period': 'monthly'},
            },
        ],
    },
    'komiic': {
        'name': 'Komiic',
        'sections': [{'id': 'recommended', 'title': '热门漫画', 'path': '/api/komiic/home', 'params': {}}],
    },
    'dm5': {
        'name': 'DM5 动漫屋',
        'sections': [{'id': 'recommended', 'title': '日本漫画', 'path': '/api/dm5/home', 'params': {}}],
    },
    'dongman': {
        'name': '动漫啦',
        'sections': [{'id': 'recommended', 'title': '站点首页', 'path': '/api/dong/home', 'params': {}}],
    },
    'baozimh': {
        'name': '包子漫画',
        'sections': [{'id': 'recommended', 'title': '站点首页', 'path': '/api/bao/home', 'params': {}}],
    },
    'yymanhua': {
        'name': 'YY漫画',
        'sections': [
            {
                'id': 'recommended',
                'title': '站点推荐',
                'path': '/api/yy/rank',
                'params': {'order': 'recommended'},
                'rank': {'order': 'recommended'},
            },
            {
                'id': 'mainstream',
                'title': '热度排行',
                'path': '/api/yy/rank',
                'params': {'order': 'popular'},
                'rank': {'order': 'popular'},
            },
            {
                'id': 'hot',
                'title': '今日更新',
                'path': '/api/yy/rank',
                'params': {'order': 'updated'},
                'rank': {'order': 'updated'},
            },
        ],
    },
    'jm': {
        'name': 'JMComic',
        'sections': [
            {
                'id': 'recommended',
                'title': '月榜精选',
                'path': '/api/jm-rank',
                'params': {'period': 'monthly'},
                'rank': {'period': 'monthly'},
            },
            {
                'id': 'mainstream',
                'title': '主流 · 周榜',
                'path': '/api/jm-rank',
                'params': {'period': 'weekly'},
                'rank': {'period': 'weekly'},
            },
            {
                'id': 'hot',
                'title': '今日热点',
                'path': '/api/jm-rank',
                'params': {'period': 'daily'},
                'rank': {'period': 'daily'},
            },
        ],
    },
    'pixiv': {
        'name': 'Pixiv',
        'sections': [
            {
                'id': 'recommended',
                'title': '新人推荐',
                'path': '/api/pixiv-rank',
                'params': {'kind': 'illust', 'period': 'rookie'},
                'rank': {'kind': 'illust', 'period': 'rookie'},
            },
            {
                'id': 'mainstream',
                'title': '主流 · 周榜',
                'path': '/api/pixiv-rank',
                'params': {'kind': 'illust', 'period': 'weekly'},
                'rank': {'kind': 'illust', 'period': 'weekly'},
            },
            {
                'id': 'hot',
                'title': '今日热点',
                'path': '/api/pixiv-rank',
                'params': {'kind': 'illust', 'period': 'daily'},
                'rank': {'kind': 'illust', 'period': 'daily'},
            },
        ],
    },
    'mangadex': {
        'name': 'MangaDex',
        'sections': [
            {
                'id': 'recommended',
                'title': '高分推荐',
                'path': '/api/mangadex/rank',
                'params': {'order': 'rating'},
                'rank': {'order': 'rating'},
            },
            {
                'id': 'mainstream',
                'title': '主流 · 关注榜',
                'path': '/api/mangadex/rank',
                'params': {'order': 'popular'},
                'rank': {'order': 'popular'},
            },
            {
                'id': 'hot',
                'title': '最近更新',
                'path': '/api/mangadex/rank',
                'params': {'order': 'updated'},
                'rank': {'order': 'updated'},
            },
        ],
    },
    'danbooru': {
        'name': 'Danbooru',
        'sections': [
            {
                'id': 'recommended',
                'title': '收藏精选',
                'path': '/api/booru/danbooru/rank',
                'params': {'order': 'rating'},
                'rank': {'order': 'rating'},
            },
            {
                'id': 'mainstream',
                'title': '高分排行',
                'path': '/api/booru/danbooru/rank',
                'params': {'order': 'popular'},
                'rank': {'order': 'popular'},
            },
            {
                'id': 'hot',
                'title': '最新上传',
                'path': '/api/booru/danbooru/rank',
                'params': {'order': 'updated'},
                'rank': {'order': 'updated'},
            },
        ],
    },
    'yandere': {
        'name': 'Yande.re',
        'sections': [
            {
                'id': 'recommended',
                'title': '投票精选',
                'path': '/api/booru/yandere/rank',
                'params': {'order': 'rating'},
                'rank': {'order': 'rating'},
            },
            {
                'id': 'mainstream',
                'title': '高分排行',
                'path': '/api/booru/yandere/rank',
                'params': {'order': 'popular'},
                'rank': {'order': 'popular'},
            },
            {
                'id': 'hot',
                'title': '最新上传',
                'path': '/api/booru/yandere/rank',
                'params': {'order': 'updated'},
                'rank': {'order': 'updated'},
            },
        ],
    },
    'safebooru': {
        'name': 'Safebooru',
        'sections': [
            {
                'id': 'recommended',
                'title': '高分精选',
                'path': '/api/booru/safebooru/rank',
                'params': {'order': 'rating'},
                'rank': {'order': 'rating'},
            },
            {
                'id': 'mainstream',
                'title': '热门排行',
                'path': '/api/booru/safebooru/rank',
                'params': {'order': 'popular'},
                'rank': {'order': 'popular'},
            },
            {
                'id': 'hot',
                'title': '最新上传',
                'path': '/api/booru/safebooru/rank',
                'params': {'order': 'updated'},
                'rank': {'order': 'updated'},
            },
        ],
    },
}


def register(app):
    @app.get('/api/home-sources')
    def home_sources():
        return jsonify(sources=[dict(config, id=id) for id, config in SOURCES.items()])
