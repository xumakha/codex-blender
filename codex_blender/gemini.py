"""Optional Gemini image helper. The normal video pipeline never requires it."""
import base64
import io
import json
import os
import threading
import urllib.error
import urllib.request

from PIL import Image

from . import config
from .jobs import write_json

MODEL = 'gemini-nano-banana-3'
API = 'https://generativelanguage.googleapis.com/v1beta'
LOCK = threading.RLock()
DEFAULTS = {'enabled': False, 'resolution': '2K', 'texture_mode': 'photogrammetry'}


class GeminiUnavailable(RuntimeError):
    pass


def settings():
    path = config.DATA/'gemini-settings.json'
    with LOCK:
        value = json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
        return {**DEFAULTS, **{k:v for k,v in value.items() if k in DEFAULTS}}


def key():
    path = config.DATA/'gemini-credentials.json'
    with LOCK:
        value = json.loads(path.read_text(encoding='utf-8')).get('api_key','') if path.is_file() else ''
    return value or os.environ.get('GEMINI_API_KEY','').strip()


def status():
    return {**settings(), 'model': MODEL, 'configured': bool(key()),
            'saved': (config.DATA/'gemini-credentials.json').is_file()}


def configure(changes):
    if not isinstance(changes,dict) or set(changes)-{*DEFAULTS,'api_key'}:
        raise ValueError('Cấu hình Gemini không hợp lệ')
    with LOCK:
        config.DATA.mkdir(parents=True,exist_ok=True)
        value = {**settings(), **{k:v for k,v in changes.items() if k in DEFAULTS}}
        if type(value['enabled']) is not bool or value['resolution'] not in {'1K','2K','4K','8K'} or value['texture_mode'] not in {'photogrammetry','splats'}:
            raise ValueError('Chọn độ phân giải và kiểu texture Gemini hợp lệ')
        secret = changes.get('api_key')
        if secret is not None:
            if not isinstance(secret,str) or not 8 <= len(secret.strip()) <= 1024 or any(c.isspace() or ord(c)<33 for c in secret.strip()):
                raise ValueError('API key Gemini không hợp lệ')
            write_json(config.DATA/'gemini-credentials.json',{'api_key':secret.strip()})
        write_json(config.DATA/'gemini-settings.json',value)
    return status()


def delete_key():
    with LOCK:
        (config.DATA/'gemini-credentials.json').unlink(missing_ok=True)
    return status()


def request(path, payload=None, *, timeout=20):
    secret = key()
    if not secret:
        raise GeminiUnavailable('Chưa có key Gemini; tiếp tục bằng luồng dựng thông thường.')
    body = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(API+path, data=body, headers={
        'x-goog-api-key':secret, 'Content-Type':'application/json','Api-Revision':'2026-05-20'})
    try:
        with urllib.request.urlopen(req,timeout=timeout) as response:
            raw = response.read(160*1024*1024+1)
        if len(raw)>160*1024*1024:
            raise GeminiUnavailable('Ảnh Gemini vượt giới hạn dung lượng; dùng vật liệu hiện có.')
        return json.loads(raw)
    except urllib.error.HTTPError as exc:
        messages = {400:'Gemini không chấp nhận key hoặc cấu hình yêu cầu.',
                    401:'Key Gemini chưa được xác thực.',403:'Key Gemini chưa có quyền dùng model này.',
                    404:'Nano Banana 3 chưa khả dụng cho API này.',429:'Gemini đã hết hạn mức hoặc đang giới hạn yêu cầu.'}
        # Provider diagnostics can contain credentials. Never return raw bodies or URLs.
        raise GeminiUnavailable(messages.get(exc.code,f'Gemini tạm không dùng được (HTTP {exc.code}).')) from None
    except (OSError, ValueError, TimeoutError):
        raise GeminiUnavailable('Chưa kết nối được Gemini; tiếp tục bằng luồng dựng thông thường.') from None


def check():
    request('/models/'+MODEL)
    return {**status(),'reachable':True}


def texture(base_color, uv_guide, description, output, options):
    """Generate only an albedo atlas for an existing UV mesh, never pretend it is a 3D scan."""
    if not settings()['enabled']:
        raise GeminiUnavailable('Gemini đang tắt; dùng asset và vật liệu gốc.')
    mode, size = options['texture_mode'], options['resolution']
    if mode not in {'photogrammetry','splats'} or size not in {'1K','2K','4K','8K'}:
        raise ValueError('Cấu hình texture không hợp lệ')
    prompt = (f'Create a {mode}-inspired realistic base-color texture atlas for this existing 3D mesh. '
        'The first image is its baked base-color atlas, the second is its exact UV wire guide. '
        'Keep every UV island, material region, border and orientation in exactly the same position. '
        'Preserve the original palette and recognizable identity. Add plausible fine material detail. '
        'Flat albedo only: no lighting, shadows, reflections, ambient occlusion, labels or visible UV lines. '
        'Dilate colors outside island borders to avoid seams. Return one square texture image. '
        'This is a texture for a real mesh, not a photogrammetry reconstruction or Gaussian splat scene. '
        'Asset description: '+str(description)[:2000])
    inputs = [{'type':'image','mime_type':'image/png','data':base64.b64encode(path.read_bytes()).decode()}
              for path in (base_color,uv_guide)]
    inputs.append({'type':'text','text':prompt})
    result = request('/interactions',{'model':MODEL,'input':inputs,
        'response_format':{'type':'image','mime_type':'image/png','aspect_ratio':'1:1','image_size':size}},timeout=360)
    images = [part for step in result.get('steps',[]) if step.get('type')=='model_output'
              for part in step.get('content',[]) if part.get('type')=='image' and part.get('data')]
    if not images and result.get('output_image',{}).get('data'):
        images = [result['output_image']]
    if not images:
        raise GeminiUnavailable('Gemini chưa trả về texture; dùng vật liệu hiện có.')
    try:
        raw = base64.b64decode(images[0]['data'],validate=True)
        with Image.open(io.BytesIO(raw)) as image:
            width,height = image.size
            if width!=height or width>8192 or width<256:
                raise ValueError('Unexpected atlas dimensions')
            image.load()
            # File encoding is normalized; image detail and resolution are not rescaled.
            image.convert('RGB').save(output,format='PNG')
    except (ValueError, OSError, KeyError):
        raise GeminiUnavailable('Texture Gemini không hợp lệ; dùng vật liệu hiện có.') from None
    report = {'model':MODEL,'requested_size':size,'width':width,'height':height,
              'texture_mode':mode,'kind':'base_color','eight_k_uses_model_upsampling':size=='8K',
              'usage':result.get('usage',result.get('usage_metadata',{}))}
    write_json(output.with_suffix('.json'),report)
    return report
