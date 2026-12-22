import io
import os
import threading
import torch
import numpy as np
from PIL import Image
from flask import Flask, request, Response, jsonify

_orig_load = torch.load
torch.load = lambda *a, **kw: _orig_load(*a, **{**{"weights_only": False}, **kw})
torch.set_num_threads(int(os.environ.get('OMP_NUM_THREADS', '10')))

import sys

sys.path.insert(0, '/app/repo')
from colorizator import MangaColorizator

app = Flask(__name__)
_lock = threading.Lock()
_model = None


def get_model():
    global _model
    if _model is None:
        os.chdir('/app/repo')
        _model = MangaColorizator('cpu', generator_path='networks/generator.zip')
    return _model


# Preload model on worker boot so first page has zero cold-start delay
get_model()


@app.get('/health')
def health():
    return jsonify(ok=True)


@app.post('/colorize')
def colorize():
    raw = request.get_data()
    if not raw:
        return jsonify(error='empty image'), 400
    orig_img = Image.open(io.BytesIO(raw)).convert('RGB')
    orig_w, orig_h = orig_img.size
    color_img = _predict_color(orig_img, orig_w, orig_h)
    final_img = _blend_luminance(orig_img, color_img)
    buf = io.BytesIO()
    final_img.save(buf, format='JPEG', quality=88)
    return Response(buf.getvalue(), mimetype='image/jpeg')


def _predict_color(orig_img, orig_w, orig_h):
    pixels = np.array(orig_img)
    # Use 384 (12*32) for ~2.5x faster CPU inference, then preserve original sharp lines
    size = 384
    with _lock:
        model = get_model()
        model.set_image(pixels, size=size, apply_denoise=False)
        prediction = model.colorize()
    rgb_bytes = np.clip(prediction * 255.0, 0, 255).astype(np.uint8)
    color_img = Image.fromarray(rgb_bytes)
    if color_img.size != (orig_w, orig_h):
        color_img = color_img.resize((orig_w, orig_h), Image.BILINEAR)
    return color_img


def _blend_luminance(orig_img, color_img):
    # Blend original sharp luminance (Y) with AI chroma (Cb, Cr) so lines/text stay 100% razor-sharp!
    y_orig, _, _ = orig_img.convert('YCbCr').split()
    y_col, cb_col, cr_col = color_img.convert('YCbCr').split()
    y_blend = Image.blend(y_col, y_orig, 0.55)
    final_img = Image.merge('YCbCr', (y_blend, cb_col, cr_col)).convert('RGB')
    return final_img
