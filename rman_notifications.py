"""Private incident reports and explicitly opted-in MangaDex update outbox.

Outbound transport is off unless RMAN_NOTIFICATION_DELIVERY=1; delivery is
manual, after preview. Workers/pollers are not started by this module.
RMAN_UPDATE_WEBHOOK must be an administrator-configured exact HTTPS URL.
SMTP requires RMAN_UPDATE_SMTP_HOST, RMAN_UPDATE_EMAIL_FROM and
RMAN_UPDATE_EMAIL_TO. Optional RMAN_UPDATE_SMTP_USER/PASSWORD authenticate
to the implicit TLS SMTP server (port 465). Never send a client-supplied URL.
RMAN_REPORT_AI_PROVIDER=gemini or fallback opts in to that one configured
AI gateway provider. Reports' free text is never sent to it.
"""

from contextlib import closing
from datetime import datetime
from email.message import EmailMessage
import hashlib
import hmac
import http.client
import ipaddress
import json
import logging
import math
import os
from pathlib import Path
import re
import smtplib
import socket
import sqlite3
import ssl
import time
from urllib.parse import urlsplit
from uuid import UUID

from flask import Blueprint, abort, jsonify, request, session

from ai_gateway import ai_complete

LANGS = {'zh', 'zh-hk', 'en', 'ja', 'ko', 'all'}
AREAS = {'catalogue': '章节目录', 'reader': '阅读器', 'download': '下载', 'other': '其他'}
KINDS = {'unavailable': '不可用', 'incorrect': '结果有误', 'slow': '响应缓慢', 'other': '其他'}
CHANNELS = ('webhook', 'email')
CONFIG = {
    'webhook': ('RMAN_UPDATE_WEBHOOK',),
    'email': ('RMAN_UPDATE_SMTP_HOST', 'RMAN_UPDATE_EMAIL_FROM', 'RMAN_UPDATE_EMAIL_TO'),
}
MAIL = re.compile(r'[A-Za-z0-9.!#$%&*+/=?^_{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}')
HOST = re.compile(r'[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+')
LOG = logging.getLogger(__name__)
PROMPT = (
    '用简明中文给出 R漫故障排查建议，不超过 3 步。'
    '明确说明这些是根据现象推测的建议，不能认定根因。'
    '不要建议提交密钥、Cookie、账号、私有日志或文件。'
    '仅结合以下故障分类：{} / {}。'
)


def register(app, root, seal, unseal):
    svc = NotificationService(root, seal, unseal)
    app.extensions['rman_notifications'] = svc
    bp = Blueprint('rman_notifications', __name__, url_prefix='/api/rman/notifications')

    @bp.before_request
    def authenticate():
        if not session.get('logged'):
            return jsonify(error='请先登录'), 401
        if request.method not in ('GET', 'HEAD', 'OPTIONS'):
            expected = session.get('csrf')
            supplied = request.headers.get('X-CSRF-Token', '')
            if (
                not isinstance(expected, str)
                or not expected
                or not hmac.compare_digest(expected.encode(), supplied.encode())
            ):
                return jsonify(error='请求验证失败'), 403

    @bp.errorhandler(ValueError)
    def bad(e):
        return jsonify(error=str(e)), 400

    @bp.errorhandler(413)
    def large(_):
        return jsonify(error='请求内容过长'), 413

    def uid():
        return int(session.get('uid', 0))

    def admin():
        # Legacy password-only sessions are account 0, as in auth_admin.
        return session.get('role', 'admin' if uid() == 0 else 'user') == 'admin'

    def statuses(c):
        assigned = dict(c.execute('SELECT channel,target FROM consent WHERE uid=?', (uid(),)))
        return {
            channel: {
                'configured': bool(target),
                'enabled': bool(target and hmac.compare_digest(assigned.get(channel, ''), target[1])),
                'destination': (
                    (_webhook_parts(target[0][0]).hostname if channel == 'webhook' else target[0][2])
                    if admin() and target
                    else None
                ),
            }
            for channel in CHANNELS
            for target in (_target(channel),)
        }

    def get_report(row):
        return {
            'id': row['id'],
            'created': row['created'],
            'area': row['area'],
            'kind': row['kind'],
            'note': unseal(row['note']).decode(),
            'analysis': unseal(row['analysis']).decode() if row['analysis'] else None,
        }

    @bp.get('')
    def overview():
        with closing(svc.connect()) as c:
            events = []
            for e in c.execute('SELECT * FROM event WHERE uid=? ORDER BY id DESC LIMIT 30', (uid(),)):
                channels = dict(c.execute('SELECT channel,state FROM delivery WHERE event=?', (e['id'],)))
                events.append(dict(id=e['id'], created=e['created'], channels=channels, **_payload(e)))
            return jsonify(
                admin=admin(),
                deliveryEnabled=os.getenv('RMAN_NOTIFICATION_DELIVERY') == '1',
                aiEnabled=os.getenv('RMAN_REPORT_AI_PROVIDER') in ('gemini', 'fallback'),
                channels=statuses(c),
                events=events,
                areas=AREAS,
                kinds=KINDS,
                reports=[
                    get_report(r)
                    for r in c.execute(
                        'SELECT * FROM report WHERE uid=? ORDER BY id DESC LIMIT 20', (uid(),)
                    )
                ],
                subscriptions=[
                    dict(s)
                    for s in c.execute(
                        'SELECT work,lang,baseline IS NOT NULL AS observed FROM subscription WHERE uid=? ORDER BY work,lang',
                        (uid(),),
                    )
                ],
            )

    @bp.route('/subscriptions', methods=['POST', 'DELETE'])
    def subscriptions():
        data = _body()
        work, lang = _uuid(data.get('work')), data.get('lang')
        if not isinstance(lang, str) or lang not in LANGS:
            raise ValueError('请选择受支持的语言')
        with closing(svc.connect()) as c, c:
            c.execute('BEGIN IMMEDIATE')
            if request.method == 'DELETE':
                c.execute(
                    "DELETE FROM delivery WHERE state='pending' AND event IN (SELECT id FROM event WHERE uid=? AND work=? AND lang=?)",
                    (uid(), work, lang),
                )
                c.execute('DELETE FROM subscription WHERE uid=? AND work=? AND lang=?', (uid(), work, lang))
            else:
                if c.execute('SELECT COUNT(*) FROM subscription WHERE uid=?', (uid(),)).fetchone()[0] >= 50:
                    return jsonify(error='订阅数量已达上限'), 409
                c.execute(
                    'INSERT OR IGNORE INTO subscription (uid,work,lang) VALUES(?,?,?)', (uid(), work, lang)
                )
        return jsonify(ok=True)

    @bp.put('/channels/<channel>')
    def channel_config(channel):
        if channel not in CHANNELS:
            return jsonify(error='未知渠道'), 404
        if not admin():
            return jsonify(error='仅管理员可启用站点预设渠道'), 403
        data = _body()
        enabled = data.get('enabled')
        if type(enabled) is not bool:
            raise ValueError('需要明确开启或关闭')
        if set(data) != {'enabled'}:
            raise ValueError('渠道地址只能由服务器管理员配置')
        target = _target(channel)
        with closing(svc.connect()) as c, c:
            c.execute('BEGIN IMMEDIATE')
            if enabled:
                if not target:
                    return jsonify(error='服务器没有配置此渠道'), 409
                c.execute(
                    "DELETE FROM delivery WHERE channel=? AND state='pending' AND target<>? AND event IN (SELECT id FROM event WHERE uid=?)",
                    (channel, target[1], uid()),
                )
                c.execute('INSERT OR REPLACE INTO consent VALUES(?,?,?)', (uid(), channel, target[1]))
            else:
                c.execute('DELETE FROM consent WHERE uid=? AND channel=?', (uid(), channel))
                c.execute(
                    "DELETE FROM delivery WHERE channel=? AND state='pending' AND event IN (SELECT id FROM event WHERE uid=?)",
                    (channel, uid()),
                )
        return jsonify(ok=True)

    @bp.get('/events/<int:event>/preview')
    def preview(event):
        with closing(svc.connect()) as c:
            e = c.execute('SELECT * FROM event WHERE id=? AND uid=?', (event, uid())).fetchone()
            if e is None:
                return jsonify(error='未找到该通知'), 404
            payload = _payload(e)
            channels = {
                row['channel'] for row in c.execute('SELECT channel FROM delivery WHERE event=?', (event,))
            }
            return jsonify(
                payload=payload, emailPreview=_email_content(payload) if 'email' in channels else None
            )

    @bp.post('/events/<int:event>/deliver/<channel>')
    def deliver(event, channel):
        if channel not in CHANNELS:
            return jsonify(error='未知渠道'), 404
        if not admin():
            return jsonify(error='仅管理员可使用站点预设渠道'), 403
        if _body().get('confirm') is not True:
            raise ValueError('请先预览并确认发送')
        if os.getenv('RMAN_NOTIFICATION_DELIVERY') != '1':
            return jsonify(error='服务器未开启外部发送'), 409
        target = _target(channel)
        if not target:
            return jsonify(error='渠道没有配置'), 409
        with closing(svc.connect()) as c, c:
            c.execute('BEGIN IMMEDIATE')
            e = c.execute(
                '''SELECT e.*,d.target,d.state,k.target AS consent FROM event e
                JOIN delivery d ON e.id=d.event AND d.channel=?
                JOIN consent k ON k.uid=e.uid AND k.channel=d.channel
                WHERE e.id=? AND e.uid=?''',
                (channel, event, uid()),
            ).fetchone()
            if (
                e is None
                or e['state'] != 'pending'
                or e['target'] != target[1]
                or e['consent'] != target[1]
            ):
                return jsonify(error='通知不可发送（未授权、渠道已变更或已处理）'), 409
            # Claim durably before network access. Ambiguous failures do not auto-retry.
            c.execute("UPDATE delivery SET state='claimed' WHERE event=? AND channel=?", (event, channel))
        ok = False
        try:
            if channel == 'webhook':
                _webhook(target[0][0], _payload(e))
            else:
                _email(target[0], _payload(e))
            ok = True
        except Exception:
            pass  # URLs, SMTP errors or API response data may contain credentials.
        with closing(svc.connect()) as c, c:
            c.execute(
                'UPDATE delivery SET state=? WHERE event=? AND channel=?',
                ('sent' if ok else 'unknown', event, channel),
            )
        if not ok:
            return jsonify(error='未能确认送达，为避免重复通知请先核查渠道'), 502
        return jsonify(ok=True)

    @bp.post('/reports')
    def report():
        data = _body()
        area, kind, note = data.get('area'), data.get('kind'), data.get('note', '')
        if not isinstance(area, str) or area not in AREAS or not isinstance(kind, str) or kind not in KINDS:
            raise ValueError('请选择问题位置和类型')
        if not isinstance(note, str) or len(note) > 600:
            raise ValueError('问题说明不得超过 600 字')
        with closing(svc.connect()) as c, c:
            c.execute('BEGIN IMMEDIATE')
            now = time.time()
            if (
                c.execute(
                    'SELECT COUNT(*) FROM report WHERE uid=? AND created>?', (uid(), now - 60)
                ).fetchone()[0]
                >= 4
            ):
                return jsonify(error='提交过快，请稍后再试'), 429
            x = c.execute(
                'INSERT INTO report(uid,created,area,kind,note) VALUES(?,?,?,?,?)',
                (uid(), now, area, kind, seal(note.strip().encode())),
            )
            report_id = x.lastrowid
            c.execute(
                'DELETE FROM report WHERE uid=? AND id NOT IN (SELECT id FROM report WHERE uid=? ORDER BY id DESC LIMIT 50)',
                (uid(), uid()),
            )
        return jsonify(id=report_id), 201

    @bp.post('/reports/<int:report_id>/analyze')
    def analyze(report_id):
        if _body().get('confirm') is not True:
            raise ValueError('请先确认仅将分类发送给 AI')
        provider = os.getenv('RMAN_REPORT_AI_PROVIDER')
        if provider not in ('gemini', 'fallback'):
            return jsonify(error='服务器尚未授权报告 AI'), 409
        with closing(svc.connect()) as c, c:
            c.execute('BEGIN IMMEDIATE')
            r = c.execute('SELECT * FROM report WHERE id=? AND uid=?', (report_id, uid())).fetchone()
            if r is None:
                return jsonify(error='未找到该报告'), 404
            if r['analysis']:
                return jsonify(report=get_report(r))
            now = time.time()
            if c.execute(
                "SELECT COUNT(*) FROM report WHERE ai_attempt>? AND (uid=? OR id=?)",
                (now - 120, uid(), report_id),
            ).fetchone()[0]:
                return jsonify(error='AI 分析处理中或操作太快，请稍后重试'), 429
            if c.execute('SELECT COUNT(*) FROM report WHERE ai_attempt>?', (now - 60,)).fetchone()[0] >= 3:
                return jsonify(error='AI 分析繁忙，请稍后重试'), 429
            c.execute('UPDATE report SET ai_attempt=? WHERE id=?', (now, report_id))
        try:
            text, _, _ = ai_complete(PROMPT.format(AREAS[r['area']], KINDS[r['kind']]), provider=provider)
            text = text.strip()[:1000]
            if not text:
                raise ValueError('empty result')
        except Exception:
            return jsonify(error='AI 暂时无法分析，报告仍已保存'), 502
        with closing(svc.connect()) as c, c:
            c.execute(
                'UPDATE report SET analysis=? WHERE id=? AND uid=?', (seal(text.encode()), report_id, uid())
            )
            r = c.execute('SELECT * FROM report WHERE id=? AND uid=?', (report_id, uid())).fetchone()
            if r is None:
                return jsonify(error='未找到该报告'), 404
            return jsonify(report=get_report(r))

    app.register_blueprint(bp)
    return svc


def _uuid(value):
    if not isinstance(value, str) or len(value) != 36:
        raise ValueError('需要有效的 MangaDex UUID')
    try:
        if str(UUID(value)) == value.lower():
            return value.lower()
    except ValueError:
        pass
    raise ValueError('需要有效的 MangaDex UUID')


def _webhook_parts(value):
    if len(value) > 2048 or re.search(r'[\x00-\x20\x7f\\]', value):
        raise ValueError('Webhook 配置无效')
    u = urlsplit(value)
    if (
        u.scheme != 'https'
        or not HOST.fullmatch(u.hostname or '')
        or u.port not in (None, 443)
        or u.username is not None
        or u.password is not None
        or u.fragment
        or '#' in value
    ):
        raise ValueError('Webhook 配置无效')
    return u


class _PinnedHTTPS(http.client.HTTPSConnection):
    """Connect to the IP we checked, but verify the original TLS name."""

    def __init__(self, host, ip):
        super().__init__(host, timeout=5, context=ssl.create_default_context())
        self.ip = ip

    def connect(self):
        sock = socket.create_connection((self.ip, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise


def _is_public(ip):
    addr = ipaddress.ip_address(ip)
    return (
        addr.is_global
        and not addr.is_multicast
        and not addr.is_reserved
        and not addr.is_loopback
        and not addr.is_link_local
        and not getattr(addr, 'scope_id', None)
        and not getattr(addr, 'ipv4_mapped', None)
        and not (
            addr.version == 6
            and (
                addr in ipaddress.IPv6Network('64:ff9b::/96') or addr in ipaddress.IPv6Network('2002::/16')
            )
        )
    )


def _webhook(url, payload):
    u = _webhook_parts(url)
    ips = list(
        dict.fromkeys(addr[4][0] for addr in socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM))
    )
    if not ips or not all(_is_public(ip) for ip in ips):
        raise ValueError('Webhook 地址不可用')
    # Do not follow redirects, honor proxy env vars or consume response data.
    with closing(_PinnedHTTPS(u.hostname, ips[0])) as client:
        path = (u.path or '/') + ('?' + u.query if u.query else '')
        client.request(
            'POST',
            path,
            body=json.dumps(payload, ensure_ascii=True).encode('utf-8'),
            headers={'Content-Type': 'application/json'},
        )
        with closing(client.getresponse()) as response:
            if not 200 <= response.status < 300:
                raise RuntimeError('Webhook 未确认')


def _email_content(payload):
    return {
        'subject': 'R漫：有订阅章节更新',
        'text': '\n'.join((payload['message'], f"https://mangadex.org/title/{payload['workId']}")),
    }


def _email(values, payload):
    host, sender, recipient = values
    msg = EmailMessage()
    msg['From'] = sender
    msg['To'] = recipient
    content = _email_content(payload)
    msg['Subject'] = content['subject']
    msg.set_content(content['text'])
    with smtplib.SMTP_SSL(host, 465, timeout=5, context=ssl.create_default_context()) as smtp:
        if user := os.getenv('RMAN_UPDATE_SMTP_USER'):
            smtp.login(user, os.getenv('RMAN_UPDATE_SMTP_PASSWORD', ''))
        smtp.send_message(msg)


def _target(channel):
    values = tuple(os.getenv(k, '').strip() for k in CONFIG[channel])
    if not all(values):
        return None
    try:
        if channel == 'webhook':
            _webhook_parts(values[0])
        elif not HOST.fullmatch(values[0]) or not all(
            len(v) <= 254 and MAIL.fullmatch(v) for v in values[1:]
        ):
            return None
    except ValueError:
        return None
    signature = hashlib.sha256(json.dumps(values).encode()).hexdigest()
    return values, signature


class NotificationService:
    def __init__(self, root, seal, unseal):
        self.path = Path(root) / 'rman_notifications.db'
        self.seal, self.unseal = seal, unseal
        # SQLite also stores private subscription IDs; restrict the file before opening.
        self.path.touch(mode=0o600, exist_ok=True)
        self.path.chmod(0o600)
        with closing(self.connect()) as c, c:
            c.executescript("""
                CREATE TABLE IF NOT EXISTS report (
                    id INTEGER PRIMARY KEY, uid INTEGER NOT NULL, created REAL NOT NULL,
                    area TEXT NOT NULL, kind TEXT NOT NULL, note BLOB NOT NULL,
                    analysis BLOB, ai_attempt REAL
                );
                CREATE INDEX IF NOT EXISTS report_uid ON report(uid, created);
                CREATE TABLE IF NOT EXISTS subscription (
                    uid INTEGER NOT NULL, work TEXT NOT NULL, lang TEXT NOT NULL,
                    baseline TEXT, stamp REAL, PRIMARY KEY(uid, work, lang)
                );
                CREATE INDEX IF NOT EXISTS subscription_work ON subscription(work, lang);
                CREATE TABLE IF NOT EXISTS consent (
                    uid INTEGER NOT NULL, channel TEXT NOT NULL, target TEXT NOT NULL,
                    PRIMARY KEY(uid, channel)
                );
                CREATE TABLE IF NOT EXISTS event (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, uid INTEGER NOT NULL,
                    work TEXT NOT NULL, lang TEXT NOT NULL, chapter TEXT NOT NULL, created REAL NOT NULL,
                    UNIQUE(uid, work, lang, chapter)
                );
                CREATE INDEX IF NOT EXISTS event_uid ON event(uid, id);
                CREATE TABLE IF NOT EXISTS delivery (
                    event INTEGER NOT NULL, channel TEXT NOT NULL, target TEXT NOT NULL,
                    state TEXT NOT NULL, PRIMARY KEY(event, channel),
                    FOREIGN KEY(event) REFERENCES event(id) ON DELETE CASCADE
                );
            """)

    def connect(self):
        c = sqlite3.connect(self.path, timeout=3)
        c.execute('PRAGMA foreign_keys=ON')
        c.row_factory = sqlite3.Row
        return c

    def observe_mangadex_page(self, work_id, lang, page, response_json, allowed_items):
        """Best-effort observer for the existing ascending MangaDex catalogue."""
        if (
            page != 0
            or not isinstance(response_json, dict)
            or response_json.get('result') != 'ok'
            or not allowed_items
        ):
            return 0
        total, data = response_json.get('total'), response_json.get('data')
        if type(total) is not int or not isinstance(data, list) or not 0 < total == len(data) <= 100:
            return 0
        try:
            ids = {_uuid(item['id']) for item in allowed_items}
            seen = {}
            for item in data:
                chapter = item['id']
                if not isinstance(chapter, str) or chapter.lower() not in ids:
                    continue
                stamp = datetime.fromisoformat(item['attributes']['publishAt'].replace('Z', '+00:00'))
                if stamp.tzinfo is None:
                    return 0
                seen[chapter.lower()] = stamp.timestamp()
            if set(seen) != ids:
                return 0
            chapter, timestamp = max(seen.items(), key=lambda value: (value[1], value[0]))
            return self.observe_latest('mangadex', work_id, lang, chapter, timestamp)
        except (AttributeError, KeyError, OverflowError, OSError, TypeError, ValueError):
            return 0  # No notification on malformed upstream metadata.
        except sqlite3.Error:
            LOG.warning('Chapter notification observation unavailable')
            return 0

    def observe_latest(self, source, work_id, lang, chapter_id, timestamp):
        """Call only after a complete successful trustworthy chapter query.
        A subscription's first sighting records its baseline without delivery.
        A stale publication cannot move the baseline backward.
        """
        if source != 'mangadex' or lang not in LANGS:
            return 0
        try:
            work, chapter = _uuid(work_id), _uuid(chapter_id)
            if (
                isinstance(timestamp, bool)
                or not isinstance(timestamp, (float, int))
                or not math.isfinite(timestamp)
                or not 0 < timestamp <= time.time() + 60
            ):
                return 0
        except ValueError:
            return 0
        count = 0
        with closing(self.connect()) as c, c:
            c.execute('BEGIN IMMEDIATE')
            for sub in c.execute(
                'SELECT uid,baseline,stamp FROM subscription WHERE work=? AND lang=?', (work, lang)
            ).fetchall():
                uid, old, stamp = sub
                if old is not None and (chapter == old or timestamp <= stamp):
                    continue
                c.execute(
                    'UPDATE subscription SET baseline=?,stamp=? WHERE uid=? AND work=? AND lang=?',
                    (chapter, timestamp, uid, work, lang),
                )
                if old is None:
                    continue
                evt = c.execute(
                    'INSERT OR IGNORE INTO event(uid,work,lang,chapter,created) VALUES(?,?,?,?,?)',
                    (uid, work, lang, chapter, time.time()),
                )
                if not evt.rowcount:
                    continue
                for consent in c.execute('SELECT channel,target FROM consent WHERE uid=?', (uid,)):
                    channel, previous = consent
                    target = _target(channel)
                    if target and hmac.compare_digest(target[1], previous):
                        c.execute(
                            "INSERT INTO delivery VALUES(?,?,?,'pending')",
                            (evt.lastrowid, channel, previous),
                        )
                c.execute(
                    'DELETE FROM event WHERE uid=? AND id NOT IN (SELECT id FROM event WHERE uid=? ORDER BY id DESC LIMIT 100)',
                    (uid, uid),
                )
                count += 1
        return count


def _payload(row):
    return {
        'event': 'chapter_update',
        'source': 'mangadex',
        'workId': row['work'],
        'chapterId': row['chapter'],
        'language': row['lang'],
        'message': '你订阅的 MangaDex 作品有新章节。',
    }


def _body():
    request.max_content_length = 4096
    if request.content_length and request.content_length > 4096:
        abort(413)
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        raise ValueError('需要 JSON 参数')
    return d
