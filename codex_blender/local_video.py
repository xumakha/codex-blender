"""Validate declarative video documents locally; never call an AI or execute code."""
import json
from copy import deepcopy
from .models import SceneSpec
from .config import ROOT, validate_assets

FORMAT = 'local-video-v1'


def inventory(root, query=''):
    from .library import catalog
    from .asset_preparation import model_inventory
    from .asset_context import select_models
    models = model_inventory(catalog(root), root)
    return select_models(models, query, limit=24)


def parse_document(text):
    text = text.strip()
    if text.startswith('```'):
        lines = text.splitlines()
        if lines[0] not in ('```json', '```') or lines[-1] != '```':
            raise ValueError('Dán một JSON hoàn chỉnh, có thể bọc trong khối ```json.')
        text = '\n'.join(lines[1:-1])
    try:
        value = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise ValueError('Chế độ local cần JSON local-video-v1. Hãy dùng nút sao chép prompt cho ChatGPT.') from exc
    if not isinstance(value, dict) or set(value) != {'format', 'scene'} or value['format'] != FORMAT:
        raise ValueError('JSON cần đúng hai trường: format="local-video-v1" và scene.')
    if not isinstance(value['scene'], dict):
        raise ValueError('scene phải là một object JSON.')
    # Reject programs before SceneSpec validation could interpret mesh expressions.
    def check(item):
        if isinstance(item, dict):
            if item.get('program') is not None:
                raise ValueError('Local JSON không nhận code/program; dùng vertices/faces hoặc các khối có sẵn.')
            for child in item.values():
                check(child)
        elif isinstance(item, list):
            for child in item:
                check(child)
    check(value)
    return value


def compile_document(text, root, defaults):
    # Discover the current configured library on every compilation, without rebuilding it.
    from .library import catalog
    from .asset_preparation import model_inventory
    from .component_reuse import primitive_key, reuse_prototype
    models = model_inventory(catalog(root), root)
    data = deepcopy(parse_document(text)['scene'])
    for key in ('fps', 'width', 'height', 'samples'):
        data.setdefault(key, getattr(defaults, key))
    data['font'] = defaults.font or data.get('font')
    if data.get('font') or data.get('captions'):
        from .fonts import ensure_font
        data['font'] = ensure_font(root, data.get('font'))
    # Reuse validated shared unit geometry when it already exists in this library.
    paths = {model['path'] for model in models}
    for group in data.get('shots') or [data]:
        for index, obj in enumerate(group.get('objects', [])):
            if not isinstance(obj, dict):
                continue  # Let schema validation report malformed objects.
            key = primitive_key(obj) if obj.get('kind') in {'cube','sphere','cylinder','cone','torus','plane'} else None
            relative = f'generated/shared-geometry/{key}.glb'
            if key and relative in paths:
                original = deepcopy(obj)
                original.setdefault('color', '#4F8CFF')
                group['objects'][index] = {**reuse_prototype(original, relative),
                                          'keyframes': original.get('keyframes', [])}
    scene = SceneSpec.model_validate(data)
    groups = scene.shots or [scene]
    for group in groups:
        for obj in group.objects:
            if len(obj.name) > 40 or not obj.name.isascii():
                raise ValueError(f'{obj.name}: dùng tên object ASCII tối đa 40 ký tự.')
            if min(obj.scale) <= 0 or any(key.scale is not None and min(key.scale) <= 0 for key in obj.keyframes):
                raise ValueError(f'{obj.name}: scale phải dương; dùng visible/opacity để ẩn.')
    validate_assets(scene, root)
    return scene, models


def generator_prompt(root, query=''):
    from .library import catalog
    schema = deepcopy(SceneSpec.model_json_schema())
    schema['$defs']['MeshGeometry']['properties'].pop('program', None)
    template = (ROOT / 'codex_blender' / 'local_video_prompt.txt').read_text(encoding='utf-8')
    support = [{key: item[key] for key in ('path', 'kind', 'name')} for item in catalog(root)
               if item['kind'] in {'font', 'audio'}]
    # Recipes already include their component paths; avoid duplicating hundreds of dependencies.
    candidates = inventory(root, query)
    selected = candidates[:24]
    selected_paths = {item['path'] for item in selected}
    core = [item for item in candidates if '/core-' in item['path'].lower()
            and item['path'] not in selected_paths][:12]
    selected += core
    return (template + '\n\nSCENE_JSON_SCHEMA:\n' + json.dumps(schema, ensure_ascii=False)
            + '\n\nCURRENT_LIBRARY:\n' + json.dumps(selected, ensure_ascii=False)
            + '\n\nAVAILABLE_FONT_AUDIO:\n' + json.dumps(support, ensure_ascii=False))


def plan_project(pid, draft, root, auto_render=False, render_mode='video'):
    from .studio import save_project, project_path, LOCK, render_project
    from .process_control import checkpoint
    from .progress import update
    from .planning import signature
    from .jobs import write_json
    checkpoint(pid)
    update(pid, 'inventory', 0, 1, 'Đang kiểm tra JSON và thư viện trên máy; không gọi Codex')
    scene, models = compile_document(draft.prompt, root, draft)
    checkpoint(pid)
    latest = draft.model_copy(deep=True)
    latest.scene = scene
    from .project_naming import topic_name
    scene.project_name = topic_name(scene.title, scene.project_name)
    latest.title, latest.duration = scene.project_name, scene.duration
    latest.fps, latest.width, latest.height = scene.fps, scene.width, scene.height
    latest.font = draft.font or scene.font
    latest.source_signature = signature(latest)
    write_json(project_path(pid) / 'local-video.json', parse_document(draft.prompt))
    with LOCK:
        save_project(pid, draft=latest.model_dump(mode='json'), state='ready', error=None,
                     planning_detail=None, failed_plan=None, asset_preparation=None,
                     screenplay=scene.model_dump(mode='json'), screenplay_signature=latest.source_signature,
                     local_validation={'format': FORMAT, 'models_discovered': len(models), 'codex_calls': 0})
    update(pid, 'assets', 1, 1, 'Đã kiểm tra các đường dẫn và bộ phận khai báo trong JSON')
    update(pid, 'screenplay', 0, 1, 'Kịch bản được nhập sẵn; không cần planner', state='skipped')
    update(pid, 'scenes', len(scene.shots) or 1, len(scene.shots) or 1)
    update(pid, 'inventory', 1, 1)
    if auto_render:
        render_project(pid, render_mode)


def demo(root):
    """Use an existing fridge first, keeping the source intact."""
    models = inventory(root, 'refrigerator fridge tu lanh')
    fridge = next((m for m in models if any(word in m['path'].lower() for word in ('fridge', 'refrigerator'))), None)
    if fridge is None:
        raise ValueError('Chưa có model tủ lạnh. Sao chép prompt kèm thư viện để ChatGPT lắp từ các bộ phận có sẵn.')
    return {'format': FORMAT, 'scene': {
        'title': 'Tủ lạnh — thử render local', 'duration': 6,
        'background': '#EFE5DF', 'floor': '#E6D5BF',
        'camera': {'location': [4, -7, 3], 'target': [0, 0, 1],
                   'projection': 'orthographic', 'ortho_scale': 4.8, 'auto_fit': True},
        'objects': [{'name': 'fridge', 'kind': 'model', 'asset': fridge['path'],
                     'location': [0, 0, 0], 'keyframes': [
                         {'time': 0, 'rotation': [0, 0, -20]},
                         {'time': 6, 'rotation': [0, 0, 20]}]}],
        'music_style': 'none', 'captions': False}}
