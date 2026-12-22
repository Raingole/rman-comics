import usage_meter
import os
import json
import time
import threading
import requests
from flask import jsonify, request

_lock = threading.Lock()
_next_ts = 0.0


def register(app):
    @app.get('/api/ai/status')
    def ai_status():
        c = _cfg()
        return jsonify(
            strategy='gemini_first_with_fallback',
            primary={
                'provider': 'gemini',
                'model': c['primary']['model'],
                'configured': bool(c['primary']['api_key']),
            },
            fallback={
                'provider': 'openai_compat',
                'base': c['fallback']['base'],
                'model': c['fallback']['model'],
                'configured': bool(c['fallback']['api_key']),
            },
            endpoints={
                'status': 'GET /api/ai/status',
                'chat': 'POST /api/ai/chat  (body: {prompt, provider?: auto|gemini|fallback, temperature?})',
                'translate_page': 'POST /api/translate-page  (body: {src, force?})',
            },
        )

    @app.post('/api/ai/chat')
    def ai_chat():
        body = request.get_json(silent=True) or {}
        prompt = str(body.get('prompt') or '').strip()
        if not prompt or len(prompt) > 4000:
            raise ValueError('prompt 不能为空')
        provider = str(body.get('provider') or 'auto').strip()
        if provider not in ('auto', 'gemini', 'fallback', 'openai'):
            raise ValueError('provider 无效')
        try:
            temp = max(0.0, min(1.5, float(body.get('temperature', 0.3))))
        except ValueError:
            temp = 0.3
        text, model, used = ai_complete(prompt, temperature=temp, provider=provider)
        return jsonify(text=text, model=model, provider=used)


def _cfg():
    return {
        'primary': {
            'id': 'gemini',
            'api_key': os.environ.get('AI_API_KEY', '').strip(),
            'model': os.environ.get('AI_MODEL', 'gemini-2.5-flash').strip() or 'gemini-2.5-flash',
            'base': 'https://generativelanguage.googleapis.com/v1beta',
        },
        'fallback': {
            'id': 'openai',
            'api_key': os.environ.get('AI_FALLBACK_KEY', '').strip(),
            'model': os.environ.get('AI_FALLBACK_MODEL', 'gpt-6.2-sol').strip() or 'gpt-6.2-sol',
            'base': (
                os.environ.get('AI_FALLBACK_BASE', 'https://fineintime.cn').strip()
                or 'https://fineintime.cn'
            ).rstrip('/'),
        },
    }


def _throttle():
    global _next_ts
    with _lock:
        now = time.monotonic()
        wait = max(0.0, _next_ts - now)
        if wait > 20:
            raise ValueError('AI 请求队列繁忙，请稍后重试')
        if wait:
            time.sleep(wait)
        _next_ts = time.monotonic() + 0.25


def _call_gemini(prompt, image_b64=None, mime='image/jpeg', json_mode=False, temperature=0.2):
    c = _cfg()['primary']
    if not c['api_key']:
        raise ValueError('未配置 Gemini API Key')
    _throttle()
    parts = [{'text': prompt}]
    if image_b64:
        parts.append({'inlineData': {'mimeType': mime, 'data': image_b64}})
    gen_cfg = {'temperature': temperature, 'thinkingConfig': {'thinkingBudget': 0}}
    if json_mode:
        gen_cfg['responseMimeType'] = 'application/json'
    url = f"{c['base']}/models/{c['model']}:generateContent?key={c['api_key']}"
    r = requests.post(
        url,
        json={'contents': [{'role': 'user', 'parts': parts}], 'generationConfig': gen_cfg},
        timeout=(10, 60),
    )
    if r.status_code != 200:
        raise ValueError(f'Gemini 请求失败 ({r.status_code})')
    data = r.json()
    usage_meter.ai('gemini', data)
    text = data['candidates'][0]['content']['parts'][0]['text']
    return text, c['model'], 'gemini'


def _call_openai(prompt, image_b64=None, mime='image/jpeg', json_mode=False, temperature=0.2):
    c = _cfg()['fallback']
    if not c['api_key']:
        raise ValueError('未配置 Fallback OpenAI API Key')
    _throttle()
    if image_b64:
        content = [
            {'type': 'text', 'text': prompt},
            {'type': 'image_url', 'image_url': {'url': f'data:{mime};base64,{image_b64}'}},
        ]
    else:
        content = prompt
    payload = {
        'model': c['model'],
        'temperature': temperature,
        'messages': [{'role': 'user', 'content': content}],
    }
    base = c['base']
    url = (
        base
        if base.endswith('/chat/completions')
        else (base + '/v1/chat/completions' if not base.endswith('/v1') else base + '/chat/completions')
    )
    r = requests.post(
        url,
        json=payload,
        headers={'Authorization': f"Bearer {c['api_key']}", 'Content-Type': 'application/json'},
        timeout=(10, 60),
    )
    if r.status_code != 200:
        raise ValueError(f"Fallback({c['model']}) 请求失败 ({r.status_code})")
    data = r.json()
    usage_meter.ai('fallback', data)
    text = data['choices'][0]['message']['content']
    return text, c['model'], 'fallback'


def ai_complete(
    prompt, image_b64=None, mime='image/jpeg', json_mode=False, temperature=0.2, provider='auto'
):
    """Unified AI entrypoint: primary Gemini -> automatic fallback gpt-6.2-sol."""
    if provider == 'gemini':
        return _call_gemini(prompt, image_b64, mime, json_mode, temperature)
    if provider in ('fallback', 'openai'):
        return _call_openai(prompt, image_b64, mime, json_mode, temperature)
    # auto: try Gemini first, fallback to gpt-6.2-sol on any error
    try:
        return _call_gemini(prompt, image_b64, mime, json_mode, temperature)
    except Exception as primary_err:
        if not _cfg()['fallback']['api_key']:
            raise primary_err
        return _call_openai(prompt, image_b64, mime, json_mode, temperature)


def _strip_json_fences(text):
    s = (text or '').strip()
    if s.startswith('```'):
        lines = s.splitlines()
        if lines and lines[0].startswith('```'):
            lines = lines[1:]
        if lines and lines[-1].strip() == '```':
            lines = lines[:-1]
        s = '\n'.join(lines).strip()
    return s


def ai_json(prompt, image_b64=None, mime='image/jpeg', temperature=0.2, provider='auto'):
    text, model, used = ai_complete(
        prompt, image_b64=image_b64, mime=mime, json_mode=True, temperature=temperature, provider=provider
    )
    cleaned = _strip_json_fences(text)
    return json.loads(cleaned), model, used
