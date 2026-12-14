"""Local model routing for bounded JSON planning; never an extra classifier request."""
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import threading
import time
import unicodedata


SPEED_GUIDANCE = '''
Prioritize a fast, correct, readable result over visual polish. Reuse finished assets first.
Use the fewest reusable parts needed for a recognizable silhouette and correct function.
Omit cosmetic micro-detail, decorative repetitions, elaborate materials and extra scenery.
Keep required quantities, functional parts, moving pivots, compatible rigs and scientific
relationships accurate. Preserve every requested scene, action and spoken sentence. Do not
shorten speech or accelerate animation. Use simple readable staging and few camera moves.
Output concise descriptions. Avoid redundant prose and unnecessary geometry or keyframes.
'''
TIERS = (('gpt-6-luna',), ('gpt-6.1-terra',), ('gpt-6.2-sol', 'gpt-6.1-sol', 'gpt-6-sol'),
         ('gpt-6.3-astra',))
ASTRA_TIER = 3
_UNAVAILABLE = {}
_LOCK = threading.RLock()


@dataclass(frozen=True)
class PlannerChoice:
    model: str
    effort: str
    purpose: str
    reason: str
    tier: int

    def as_dict(self):
        return asdict(self)


def model_catalog():
    home = Path(os.environ.get('CODEX_HOME', str(Path.home()/'.codex')))
    try:
        data = json.loads((home/'models_cache.json').read_text(encoding='utf-8'))
        return {item['slug']: item for item in data['models'] if item.get('visibility') == 'list'}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def suppress_model(model):
    with _LOCK:
        _UNAVAILABLE[(os.environ.get('CODEX_HOME', str(Path.home()/'.codex')), model)] = time.monotonic()+600


def clear_model_suppressions():
    """A newly selected account can have different model access."""
    home = os.environ.get('CODEX_HOME', str(Path.home()/'.codex'))
    with _LOCK:
        for key in list(_UNAVAILABLE):
            if key[0] == home:
                del _UNAVAILABLE[key]


def model_unavailable(message):
    text = message.casefold()
    if 'usage limit' in text or 'rate limit' in text:
        return False
    return bool(re.search(r'model[^\n]{0,180}(?:not supported|not available|not found|does not exist)', text)
                or 'model_not_found' in text or 'not supported when using codex' in text
                or model_at_capacity(message))


def model_at_capacity(message):
    """Provider overload only; quota and account limits must not start more calls."""
    text = message.casefold()
    if any(value in text for value in ('usage limit', 'rate limit', 'insufficient_quota')):
        return False
    return bool(re.search(r'(?:selected\s+)?model[^\n]{0,100}(?:at capacity|overloaded)', text)
                or 'model_overloaded' in text or 'overloaded_error' in text)


def transient_rate_limit(message):
    """An unqualified HTTP 429 may be temporary; explicit quota exhaustion is not."""
    text = message.casefold()
    if any(value in text for value in ('usage limit', 'insufficient_quota', 'quota_exceeded',
                                       'exceeded your current quota', 'out of credits')):
        return False
    return 'too many requests' in text or bool(re.search(r'(?:status[:=]?\s*|http\s+)429\b', text))


def _text(value):
    return ''.join(c for c in unicodedata.normalize('NFKD', str(value).casefold().replace('đ', 'd'))
                   if not unicodedata.combining(c))


def _purpose(stage, schema):
    if schema in {'ShotVisualRepair', 'UnityShotRepair'}:
        return 'scene_patch'
    if schema in {'UnityLayout', 'UnityLayouts', 'ChannelUnityLayout', 'ChannelUnityLayouts', 'Compositions', 'UnityRepairs'}:
        return 'scene_batch'
    if schema in {'PreviewReview','UnityQualityReview'} or stage.endswith('-review'):
        return 'review'
    if stage.startswith('screenplay'):
        return 'screenplay'
    if stage.startswith('shot-'):
        return 'scene'
    if schema == 'GeneratedAssembly' or stage.startswith('generate-'):
        return 'asset'
    if schema == 'AssetDesign' or stage.startswith('item-'):
        return 'image_asset'
    if schema == 'AssetInventory' or stage == 'inventory':
        return 'image_inventory'
    if stage.startswith('assets'):
        return 'inventory'
    return 'assembly'


def _difficulty(purpose, task, has_images):
    if purpose == 'scene_patch':
        return 1, 'Sửa cục bộ bố cục và chuyển động, giữ nguyên geometry và rig đã có'
    if purpose == 'scene_batch':
        return 1, 'Bố cục nhiều cảnh Unity với asset và rig đã chuẩn bị sẵn'
    shot = task.get('shot', {})
    requirement = task.get('requirement', {})
    previous = (task.get('repair_feedback') or {}).get('previous_design') or {}
    prepared = task.get('prepared_requirements', [])
    if purpose == 'review':
        return 1, 'Kiểm tra hình ảnh đã render'
    if purpose in ('image_inventory', 'image_asset'):
        return 1, 'Đọc ảnh tham khảo và dựng hình đơn giản'
    if purpose == 'screenplay':
        if task.get('scenes'):
            if len(task['scenes']) == 1 and len(task['scenes'][0].get('source', '')) < 8000:
                return 0, 'Viết hoặc sửa riêng một cảnh kịch bản'
            return 1, 'Viết nhóm cảnh ngắn; timeline và asset do tool điền'
        contract = task.get('required_timeline', {})
        if len(contract.get('intervals', [])) > 12 or len(task.get('prompt', '')) > 24000:
            return 2, 'Kịch bản dài có nhiều ràng buộc thời gian'
        if len(task.get('prompt', '')) > 3500 or len(prepared) > 6:
            return 1, 'Lập kịch bản nhiều cảnh, giữ nguyên lời đọc'
        return 0, 'Kịch bản ngắn có yêu cầu rõ'
    if purpose == 'inventory':
        invalid = task.get('invalid_requirements', [])
        if invalid and len(invalid) <= 3 and not has_images:
            rows = [item.get('requirement') for item in invalid]
            if all(isinstance(row, dict) and not row.get('rigs') for row in rows):
                return 0, 'Chỉ sửa vài mục kiểm kê, giữ nguyên các asset đã hợp lệ'
        if has_images or len(task.get('models', [])) > 100 or len(task.get('prompt', '')) > 5000:
            return 1, 'Đối chiếu thư viện hoặc prompt lớn'
        return 0, 'Tìm và kiểm kê asset có sẵn'
    rigs = [*requirement.get('rigs', []), *previous.get('rigs', []), *task.get('rigs', [])]
    rigs += [rig for item in prepared for rig in item.get('rigs', [])]
    if rigs:
        if purpose == 'scene' and len(rigs) == 1 and len(shot.get('actions', [])) <= 3 and len(rigs[0].get('bones', [])) <= 24:
            return 1, 'Dựng chuyển động đơn giản bằng rig đã có'
        return 2, 'Cần giữ hierarchy, rig và bộ phận chuyển động chính xác'
    if any(element.get('rigged') for element in shot.get('elements', [])):
        return 2, 'Cảnh cần dựng rig mới cho chuyển động được yêu cầu'
    if requirement:
        scope = ' '.join(str(requirement.get(key, '')) for key in ('label', 'missing', 'source'))
    elif shot:
        scope = ' '.join([str(shot.get('title', '')), *shot.get('actions', []),
                          *[str(e.get('appearance', '')) for e in shot.get('elements', [])]])
    else:
        scope = str(task.get('description', task.get('prompt', '')))
    scope = _text(scope)
    scope = re.sub(r'(?:khong can|khong co|no|without)\s+(?:them\s+|tao\s+|new\s+)?(?:rig|skeleton|armature)\b', '', scope)
    if re.search(r'\b(?:skeletal|skeleton|armature|inverse kinematics|rig|xuong|cat lop|cutaway|co cau|mechanism)\b', scope):
        return 2, 'Có yêu cầu rig hoặc cơ cấu, cắt lớp cần chính xác'
    objects = [*requirement.get('objects', []), *previous.get('objects', [])]
    if len(objects) > 40 or len(shot.get('actions', [])) > 5 or len(shot.get('elements', [])) > 6:
        return 1, 'Lắp ráp hoặc phối hợp nhiều bộ phận'
    if has_images and purpose != 'asset':
        return 1, 'Cần đọc hình và chọn bộ phận từ nguồn'
    return 0, 'Asset hoặc cảnh đơn giản, ưu tiên tái sử dụng'


def choose_model(stage, task, *, schema='', has_images=False, retry=0, available=None, excluded=()):
    purpose = _purpose(stage, schema)
    tier, reason = _difficulty(purpose, task, has_images)
    feedback = task.get('repair_feedback') or {}
    repair = feedback.get('repair_attempt', len(feedback.get('rejected_designs', [])))
    repair = max(0, repair) if isinstance(repair, int) else 0
    escalation = max(retry, repair, int(bool(feedback.get('error'))))
    demand = tier + escalation
    if purpose == 'scene_patch':
        # Existing poses and geometry are supplied. Raising reasoning effort
        # on each visual pass spends its deadline on unchanged context.
        demand = tier + max(retry, repair)
    if escalation:
        reason += ' · tăng năng lực sau lỗi'
    catalog = model_catalog() if available is None else available
    unavailable = set(excluded)
    with _LOCK:
        home = os.environ.get('CODEX_HOME', str(Path.home()/'.codex'))
        unavailable.update(model for (owner, model), until in _UNAVAILABLE.items()
                           if owner == home and until > time.monotonic())
    # Never guess Astra access when the local CLI catalog is missing or stale.
    highest = ASTRA_TIER if any(name in catalog for name in TIERS[ASTRA_TIER]) else ASTRA_TIER-1
    wanted = min(highest, demand)
    order = [wanted, *range(wanted+1, highest+1), *range(wanted-1, -1, -1)]
    for actual in order:
        # When no CLI catalog exists, use the documented stable Sol identifier.
        candidates = TIERS[actual] if catalog or actual != 2 else ('gpt-6.1-sol', 'gpt-6-sol')
        for model in candidates:
            if model in unavailable or catalog and model not in catalog:
                continue
            metadata = catalog.get(model, {})
            if has_images and 'input_modalities' in metadata and 'image' not in metadata['input_modalities']:
                continue
            supported = {v.get('effort') for v in metadata.get('supported_reasoning_levels', [])}
            # Try Astra at medium before increasing effort. Retain the previous
            # Sol high retry if Astra is unavailable or cannot read the input.
            selected = 'medium'
            if purpose in ('review', 'image_inventory') and not escalation:
                selected = 'low'
            elif purpose != 'scene_patch' and demand > max(2, actual):
                selected = 'high'
            if supported and selected not in supported:
                selected = next((e for e in ('medium', 'low', 'high') if e in supported), None)
                if selected is None:
                    continue
            suffix = '' if actual == wanted else ' · dùng model khả dụng'
            return PlannerChoice(model, selected, purpose, reason+suffix, actual)
    raise ValueError('Không còn model Codex khả dụng cho bước này; kiểm tra model của tài khoản rồi Tiếp tục.')


def scene_context(task):
    """Send only the current shot's prepared assemblies; keep the full user prompt."""
    shot = task.get('shot', {})
    if not shot or 'prepared_requirements' not in task:
        return task
    ids = {e.get('requirement_id') for e in shot.get('elements', []) if e.get('requirement_id')}
    paths = {p for e in shot.get('elements', []) for p in e.get('asset_paths', [])}
    required = [item for item in task['prepared_requirements'] if item.get('id') in ids or
                any(obj.get('asset') in paths for obj in item.get('objects', []))]
    # Keep legacy or incompletely bound contexts intact rather than drop needed parts.
    if not required or ids-{item.get('id') for item in required}:
        return task
    result = dict(task)
    result['prepared_requirements'] = required
    paths.update(obj.get('asset') for item in required for obj in item.get('objects', []) if obj.get('asset'))
    result['assets'] = [asset for asset in task.get('assets', []) if asset.get('path') in paths]
    return result


def compact_scene_context(task):
    """Preserve parts, rigs and paths while removing duplicate recipe data."""
    from .asset_preparation import PreparedRequirement
    from .asset_context import compact_model

    result = dict(task)
    # Voice and music are already paced and bound by the screenplay. In a
    # populated library the cached narration clips dominate the shot request.
    for key in ('voices', 'preferred_voice_id', 'preferred_voice_rate', 'support_assets',
                'narration_override', 'audio_policy', 'voice_mode'):
        result.pop(key, None)
    elements = [element for element in task.get('shot', {}).get('elements', [])
                if element.get('construction') != 'overlay']
    identities = {element.get('requirement_id') for element in elements}
    rows = task['prepared_requirements']
    if elements and None not in identities and identities <= {row.get('id') for row in rows}:
        # Shared primitives appear in many assemblies. An explicit requirement
        # ID restricts the scene to what is in the storyboard, not every other
        # assembly that happens to use the same cube or sphere.
        rows = [row for row in rows if row.get('id') in identities]
    requirements = []
    for row in rows:
        try:
            requirements.append(PreparedRequirement.model_validate(row).model_dump(mode='json', exclude_defaults=True))
        except ValueError:
            requirements.append(row)
    result['prepared_requirements'] = requirements
    paths = {obj.get('asset') for row in rows for obj in row.get('objects', []) if obj.get('asset')}
    paths.update(path for element in elements for path in element.get('asset_paths', []))
    result['assets'] = [compact_model({key: value for key, value in asset.items()
                                      if key not in {'prepared_assembly', 'component_assets', 'assembly_recipe'}})
                        for asset in task.get('assets', []) if asset.get('path') in paths]
    return result
