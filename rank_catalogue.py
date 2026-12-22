"""Expose the five search sources' existing rank or catalogue feeds without inventing ranks."""

from flask import jsonify, request
import requests

import baozimh
import dm5
import dongman
import komiic
import lezhin
import rank_local


def register(app):
    # The application's global /api/ authentication hook also protects this endpoint.
    @app.get('/api/rank-catalogue/<source>')
    def catalogue(source):
        if source not in _SOURCES:
            return jsonify(error='不支持该排行目录来源', status='unsupported'), 404

        name, label, kind, load = _SOURCES[source]
        metadata = {'source': source, 'more': False, 'label': label, 'kind': kind}
        try:
            page = int(request.args.get('page', 1))
            if not 1 <= page <= rank_local.MAX_PAGE:
                raise ValueError('out-of-range page')
        except ValueError:
            return jsonify(**metadata, items=[], status='invalid_page', error='页码无效'), 400

        if kind == 'selection':
            local = rank_local.get_local_rank(source, page)
            if local is not None:
                items = [{k: item[k] for k in _LOCAL_FIELDS if k in item} for item in local['items']]
                return jsonify(
                    source=source,
                    kind='local_rank',
                    label=local['label'],
                    items=items,
                    more=bool(local['more']),
                    status='ok' if items else 'empty',
                    **({} if items else {'message': '本页没有站内人气作品。'}),
                )

        # Upstream rank/selection adapters only provide one page. If a local rank
        # disappears between page requests, do not splice its selection into page 2.
        if page > 1:
            if kind == 'selection':
                metadata.update(kind='local_rank', label=rank_local.LABEL)
            return jsonify(**metadata, items=[], status='empty', message='没有更多作品。')

        try:
            items = load()
            if not isinstance(items, list):
                raise ValueError('invalid catalogue payload')
            if any(
                not isinstance(item, dict)
                or item.get('source') != source
                or not item.get('id')
                or not isinstance(item.get('title'), str)
                for item in items
            ):
                raise ValueError('invalid catalogue item')
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError):
            return (
                jsonify(
                    **metadata,
                    items=[],
                    status='upstream_unavailable',
                    error=f'{name} 目录暂时无法读取，请稍后重试。',
                ),
                502,
            )

        if not items:
            # Some HTML adapters cannot distinguish an empty selection from markup changes.
            return jsonify(**metadata, items=[], status='empty', message=f'暂未从 {name} 目录读取到作品。')
        return jsonify(**metadata, items=items, status='ok')


def _lezhin_rank():
    return [lezhin.summary(item) for item in lezhin.listing('rank')]


# Selection feeds keep the site's order, not a fabricated popularity or recency order.
_SOURCES = {
    'lezhin': ('Lezhin US', 'Lezhin US · 实时榜', 'rank', _lezhin_rank),
    'komiic': ('Komiic', 'Komiic · 月浏览量热门', 'rank', lambda: komiic.home()),
    'dm5': ('DM5', 'DM5 · 日本漫画分类（非官方榜单）', 'selection', lambda: dm5.home()),
    'dongman': ('动漫啦', '动漫啦 · 首页作品（非官方榜单）', 'selection', lambda: dongman.home()),
    'baozimh': ('包子漫画', '包子漫画 · 首页作品（非官方榜单）', 'selection', lambda: baozimh.home()),
}


_LOCAL_FIELDS = ('id', 'source', 'title', 'thumb', 'author', 'tags', 'r18')
