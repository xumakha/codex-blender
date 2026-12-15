"""Deterministic library retrieval; the complete inventory remains authoritative."""
import re
import unicodedata

from .planner_input import TASK_BUDGET_BYTES, input_bytes, task_json


def words(text):
    text=unicodedata.normalize('NFKD',text.casefold().replace('đ','d'))
    return set(re.findall(r'[a-z0-9]+',''.join(c for c in text if not unicodedata.combining(c)))) - {
        'the','and','with','from','cho','cua','cac','nhung','mot','va','co','can','tao','bo','model','asset'}


def compact_model(model):
    keys=('path','name','dimensions','category','rigged','movable_parts','animation_support',
          'attachment_points','pivot','component_assets','assembly_recipe','prepared_assembly','recipe_summary')
    item={k:model[k] for k in keys if k in model}
    if model.get('description'):item['description']=model['description'][:200]
    if model.get('tags'):item['tags']=model['tags'][:10]
    if isinstance(item.get('prepared_assembly'), dict):
        # Recipes remain editable and complete. The schema supplies omitted
        # defaults; repeating every null/default field for every part made the
        # expanded inventory unnecessarily large.
        from .models import Object, Rig
        recipe = dict(item['prepared_assembly'])
        for key, schema in (('objects', Object), ('rigs', Rig)):
            if isinstance(recipe.get(key), list):
                compact = []
                for raw in recipe[key]:
                    try:
                        compact.append(schema.model_validate(raw).model_dump(mode='json', exclude_defaults=True))
                    except (ValueError, TypeError):
                        compact.append(raw)
                recipe[key] = compact
        item['prepared_assembly'] = recipe
    return item


def model_index(model):
    """Searchable identity and capabilities; detailed recipes stay on disk."""
    item = {key: model[key] for key in ('path', 'name', 'dimensions', 'category', 'rigged',
            'animation_support', 'pivot') if key in model}
    if model.get('description'):
        item['description'] = model['description'][:200]
    if model.get('tags'):
        item['tags'] = model['tags'][:10]
    recipe = model.get('prepared_assembly')
    if isinstance(recipe, dict):
        objects, rigs = recipe.get('objects', []), recipe.get('rigs', [])
        item['recipe_summary'] = {'object_count': len(objects),
            'parts': [obj.get('name') for obj in objects[:32]],
            'rigs': [{'name': rig.get('name'), 'bone_count': len(rig.get('bones', []))} for rig in rigs],
            'detail_available': True}
    return item


def catalog_batches(models, task, *, budget=None):
    """Page complete recipes by serialized size without dropping library entries."""
    budget = TASK_BUDGET_BYTES if budget is None else budget
    base = input_bytes(task_json({**task, 'models': []}))
    if base >= budget:
        raise ValueError('Ngữ cảnh kiểm kê vượt giới hạn an toàn; cần chia nhỏ các mục kiểm kê. '
                         'Các asset và checkpoint đã được giữ lại.')
    batches, batch, size = [], [], base
    for model in models:
        item = compact_model(model)
        length = input_bytes(task_json(item))
        if base + length > budget:
            raise ValueError(f'Asset {item.get("path", "")} có recipe vượt giới hạn an toàn; '
                             'giữ nguyên recipe và checkpoint, cần chia asset thành các thành phần tái sử dụng.')
        if batch and size + length + 1 > budget:
            batches.append(batch)
            batch, size = [], base
        size += length + bool(batch)
        batch.append(item)
    return batches + [batch]


def select_models(models,query,limit=64):
    """Rank the entire registry, retain basic parts and all recipe dependencies."""
    # Keep archived paths available as explicit dependencies of retained recipes.
    current = [model for model in models if not model.get('superseded_by')]
    tokens=words(query)
    def score(model):
        return (4*len(tokens & words(model.get('name','')+' '+model['path']))
                +len(tokens & words(str(model.get('tags',[]))+' '+model.get('description',''))))
    # Ties between a complete asset and its similarly named parts go to the
    # finished asset. Keep relevance first so unrelated assemblies cannot win.
    ranked=sorted(current,key=lambda m:(-score(m),not bool(m.get('prepared_assembly')),
                                      bool(m.get('internal')),m['path']))
    selected={m['path']:m for m in ranked[:limit]}
    for model in current:
        path=model['path'].casefold()
        if ('core-' in path or '/primitives-' in path or path.startswith('primitives-')):
            selected[model['path']]=model
    by_path={m['path']:m for m in models}
    pending=list(selected.values())
    while pending:
        model=pending.pop()
        recipe=model.get('prepared_assembly',{})
        for obj in recipe.get('objects',[]):
            if not isinstance(obj,dict):continue
            path=obj.get('asset')
            if path in by_path and path not in selected:
                selected[path]=by_path[path];pending.append(by_path[path])
    return [compact_model(m) for m in selected.values()]
