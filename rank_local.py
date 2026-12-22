"""Read-only, private aggregate for sources without an official ranking."""

from contextlib import closing
import re
import time

import vector_engine as ve

PAGE_SIZE = 24
MAX_PAGE = 50
WINDOW_SECONDS = 30 * 86400
MIN_DISTINCT_READERS = 2
LABEL = 'R漫站内热度榜'
# Do not count passive page loads, clicks, dwell, or negative feedback.
POSITIVE = ('like', 'favorite', 'binge', 'complete', 'download', 'follow', 'revisit', 'half_read')

ID_PATTERNS = {
    'dm5': r'[a-z0-9][a-z0-9-]{0,179}',
    'dongman': r'[0-9]{1,12}',
    'baozimh': r'[a-z0-9][a-z0-9-]{0,180}(_[a-z0-9]{1,16})?',
}
COVER_PATTERNS = {
    'dm5': r'/api/dm5/cover/mhfm[0-9]+[a-z]*\.cdndm5\.com/[0-9]+/[0-9]+/[A-Za-z0-9_-]+\.(jpg|jpeg|png|webp)',
    'dongman': r'/api/dong/cover/uploads/manhua/(cover|[0-9]{4}/[0-9]{2}/[0-9]{2})/[A-Za-z0-9_-]+\.(jpg|jpeg|png|webp)',
    'baozimh': r'/api/bao/cover/baozimhapp/cover/[A-Za-z0-9_-]+\.(jpg|png|webp)',
}
# Match marked adult metadata conservatively, in addition to (not in place of)
# database r18 flags. PostgreSQL word boundaries also recognize JSON quotes.
ADULT_PATTERN = (
    r'\m(r-?18g?|nsfw|explicit|erotica|pornographic|hentai|smut|adult)\M'
    r'|18\+|成人|色情|禁漫|工口|里番|无修|無修|肉番'
)

_SQL = r"""
WITH RECURSIVE redirects(old_id, new_id, path) AS (
    SELECT m.merged_work_id, m.keep_work_id, ARRAY[m.merged_work_id, m.keep_work_id]
    FROM merge_history m WHERE NOT m.undone
    UNION ALL
    SELECT r.old_id, m.keep_work_id, r.path || m.keep_work_id
    FROM redirects r JOIN merge_history m ON m.merged_work_id = r.new_id
    WHERE NOT m.undone AND NOT m.keep_work_id = ANY(r.path) AND cardinality(r.path) < 20
), canonical AS (
    SELECT DISTINCT ON (r.old_id) r.old_id, r.new_id
    FROM redirects r JOIN works w ON w.id = r.new_id
    ORDER BY r.old_id, cardinality(r.path) DESC, r.new_id
), source_rows AS (
    SELECT DISTINCT ON (s.work_id)
        s.work_id, s.external_id, COALESCE(NULLIF(BTRIM(s.title), ''), BTRIM(w.canonical_title)) AS title,
        w.cover
    FROM source_works s JOIN works w ON w.id = s.work_id
    WHERE s.source = %(source)s AND s.external_id ~ %(external_pattern)s
      AND w.r18 IS FALSE AND BTRIM(w.canonical_title) <> ''
      AND CONCAT_WS(' ', s.title, w.canonical_title, w.tags_json) !~* %(adult_pattern)s
    ORDER BY s.work_id, s.updated_at DESC, s.external_id
), flagged AS (
    SELECT DISTINCT COALESCE(c.new_id, e.work_id) AS work_id
    FROM reading_events e LEFT JOIN canonical c ON c.old_id = e.work_id
    WHERE e.r18 IS TRUE
       OR CONCAT_WS(' ', e.title, e.tags_json) ~* %(adult_pattern)s
), ranks AS (
    SELECT s.work_id, COUNT(DISTINCT e.user_id) AS readers
    FROM reading_events e LEFT JOIN canonical c ON c.old_id = e.work_id
    JOIN source_rows s ON s.work_id = COALESCE(c.new_id, e.work_id)
    WHERE e.source = %(source)s AND e.r18 IS FALSE
      AND BTRIM(e.user_id) <> '' AND e.created_at >= %(cutoff)s AND e.created_at <= %(now)s
      AND e.weight > 0 AND e.event_type = ANY(%(actions)s::text[])
      AND NOT EXISTS (SELECT 1 FROM flagged f WHERE f.work_id = s.work_id)
    GROUP BY s.work_id
    HAVING COUNT(DISTINCT e.user_id) >= %(min_readers)s
)
SELECT s.external_id, s.title, s.cover
FROM ranks r JOIN source_rows s ON s.work_id = r.work_id
ORDER BY r.readers DESC, s.work_id, s.external_id
LIMIT %(limit)s OFFSET %(offset)s
"""


def _query(params):
    with ve.connect() as conn:
        conn.set_session(readonly=True)
        with conn.cursor() as cursor:
            cursor.execute("SELECT set_config('statement_timeout', '2500', true)")
            cursor.execute(_SQL, params)
            return cursor.fetchall()


def _public_item(source, row):
    external_id, title, cover = row
    if (
        not isinstance(external_id, str)
        or not re.fullmatch(ID_PATTERNS[source], external_id)
        or not isinstance(title, str)
        or not title.strip()
    ):
        return None
    # Never return a URL supplied by a user, a different source or an external host.
    thumb = (
        cover
        if isinstance(cover, str) and len(cover) <= 400 and re.fullmatch(COVER_PATTERNS[source], cover)
        else ''
    )
    return {'id': external_id, 'source': source, 'title': title.strip()[:180], 'thumb': thumb, 'r18': False}


def get_local_rank(source, page):
    """Return a safe ranked page, or None if missing, empty or unavailable.

    Selected works get one placement per canonical ID, and each account counts
    once per work. Exact counts, user IDs, event detail and timestamps are never
    returned. Relative popularity can still be inferred from the ordering.
    """
    if not isinstance(source, str) or source not in ID_PATTERNS:
        raise ValueError('不支持此站点的站内热度榜')
    if type(page) is not int or not 1 <= page <= MAX_PAGE:
        raise ValueError('排行榜页码无效')
    now = time.time()
    try:
        rows = _query(
            {
                'source': source,
                'external_pattern': '^' + ID_PATTERNS[source] + '$',
                'adult_pattern': ADULT_PATTERN,
                'cutoff': now - WINDOW_SECONDS,
                'now': now,
                'actions': list(POSITIVE),
                'min_readers': MIN_DISTINCT_READERS,
                'limit': PAGE_SIZE + 1,
                'offset': (page - 1) * PAGE_SIZE,
            }
        )
    except (RuntimeError, OSError):
        return None  # PostgreSQL disabled or unreachable; no DB detail exposed.
    except Exception as exc:
        db_error = getattr(getattr(ve, 'psycopg2', None), 'Error', ())
        if isinstance(exc, db_error):
            return None  # Missing schemas and statement timeouts also use selection.
        raise
    items = [item for row in rows[:PAGE_SIZE] if (item := _public_item(source, row))]
    if not items:
        return None
    return {
        'items': items,
        'more': len(rows) > PAGE_SIZE and page < MAX_PAGE,
        'label': LABEL,
        'kind': 'local_rank',
    }
