"""Validate ranking metadata before the route decides whether to fetch another page."""


def parse_page(metadata, rows, number, kind, period, max_page):
    def lookup(*keys):
        for obj in metadata:
            for key in keys:
                if key in obj:
                    return True, obj[key]
        return False, None

    _, actual_mode = lookup('mode')
    _, actual_kind = lookup('content')
    if (isinstance(actual_mode, str) and actual_mode and actual_mode != period) or (
        kind != 'novel' and isinstance(actual_kind, str) and actual_kind and actual_kind != kind
    ):
        raise ValueError('Pixiv 未提供所选作品类型与周期的组合，未用其他榜单替代')
    _, actual_page = lookup('page', 'current_page', 'currentPage')
    actual_page = _rank_page_number(actual_page)
    if actual_page is not None and actual_page != number:
        return [], True, None, 'upstream_page_mismatch'
    if not isinstance(rows, list):
        # Avoid interpreting an unexpected payload as a valid empty board.
        raise ValueError('Pixiv 未返回所选排行榜数据')
    key = 'id' if kind == 'novel' else 'illust_id'
    rows = [n for n in rows if isinstance(n, dict) and n.get(key)]
    present, suggested = lookup('next', 'nextPage', 'next_page')
    if suggested is True:
        suggested = number + 1
    next_page = _rank_page_number(suggested)
    if not rows or next_page is None or not number < next_page <= max_page:
        next_page = None
    return rows, present, next_page, None


def _rank_page_number(value):
    if type(value) is int:
        return value if value > 0 else None
    if isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 6:
        return int(value) or None
    return None
