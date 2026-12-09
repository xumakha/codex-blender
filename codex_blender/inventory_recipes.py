"""Small inventory responses reference completed recipes without rewriting their rigs."""
from copy import deepcopy

from pydantic import Field

from .asset_context import compact_model, model_index
from .asset_preparation import AssetPreparation, PreparedRequirement
from .models import Model


class RecipeRequirement(PreparedRequirement):
    recipe_asset: str = ''


class RecipeAssetPreparation(Model):
    requirements: list[RecipeRequirement] = Field(min_length=1, max_length=200)
    constraints: list[str] = Field(default_factory=list, max_length=100)


RECIPE_PREPARE = '''
COMPACT RECIPE REFERENCES: the supplied models contain recipe summaries instead of full recipes.
For a suitable existing assembly, set recipe_asset to its exact catalog path and leave objects,
rigs and required_links empty. The app copies its COMPLETE objects, transforms, materials, rigs,
bones, bindings and parent links locally. Do not transcribe or reconstruct any of these parts.
Keep id, label, exact source excerpt, role, count and a concise reason for each requirement.
If the existing recipe needs an additional component or articulation, retain recipe_asset and
describe ONLY that gap in missing; the app preserves the existing assembly while completing it.
Recipe summaries describe available parts, not proof that a module is a complete requested object.
For a new assembly of simple library components use objects as usual and recipe_asset="".
Do not reference an unrelated assembly merely because it shares a word with the prompt.
This compact reference rule replaces the instruction to copy prepared_assembly objects and rigs
into the response. Shot placement and animation are handled later. JSON only, concise output.
'''


def recipe_catalog(models):
    """Retain identity and all part names; the exact geometry stays on disk."""
    result = []
    for model in models:
        recipe = model.get('prepared_assembly')
        item = model_index(model) if isinstance(recipe, dict) else compact_model(model)
        if isinstance(recipe, dict):
            summary = item['recipe_summary']
            summary['parts'] = [obj.get('name') for obj in recipe.get('objects', [])]
            summary['rigs'] = [
                {'name': rig.get('name'), 'root': rig.get('root'),
                 'bones': [bone.get('name') for bone in rig.get('bones', [])]}
                for rig in recipe.get('rigs', [])]
            for key in ('movable_parts', 'attachment_points'):
                if recipe.get(key):
                    summary[key] = deepcopy(recipe[key])
        result.append(item)
    return result


def _path_key(path):
    return str(path).strip().replace('\\', '/').casefold()


def _model_lookup(models):
    """Exact path first, then a separator/case-insensitive match (Windows paths)."""
    exact = {model['path']: model for model in models}
    loose = {}
    for model in models:
        loose.setdefault(_path_key(model['path']), model)
    return exact, loose


def hydrate_requirement(raw, models, lookup=None):
    row = deepcopy(raw)
    path = row.pop('recipe_asset', '')
    if not path:
        return row
    exact, loose = lookup or _model_lookup(models)
    model = exact.get(path) or loose.get(_path_key(path))
    recipe = model.get('prepared_assembly') if model else None
    if not isinstance(recipe, dict) or not recipe.get('objects'):
        raise ValueError(f'Recipe không thuộc thư viện đã nạp: {path}')
    if any(row.get(key) for key in ('objects', 'rigs', 'required_links')):
        raise ValueError('Dùng recipe_asset để giữ nguyên assembly; mô tả phần cần bổ sung trong missing.')
    row['objects'] = deepcopy(recipe['objects'])
    row['rigs'] = deepcopy(recipe.get('rigs', []))
    row['required_links'] = [
        {'child': obj['name'], 'parent': obj['parent']}
        for obj in row['objects'] if obj.get('parent')]
    return row


def hydrate_inventory(data, models, *, retain_invalid=False):
    """Expand references before the ordinary inventory validation and durable merge."""
    result = deepcopy(data)
    if not isinstance(result, dict):
        raise ValueError('Kiểm kê cần một JSON object.')
    rows = result.get('requirements')
    if not isinstance(rows, list):
        return result
    expanded = []
    lookup = _model_lookup(models)
    for raw in rows:
        try:
            if not isinstance(raw, dict):
                raise ValueError('Mục kiểm kê cần một JSON object.')
            expanded.append(hydrate_requirement(raw, models, lookup))
        except ValueError:
            if not retain_invalid:
                raise
            # Keep valid siblings even if one reference is invalid. The normal
            # row repair sees the invalid recipe_asset and repairs only that row.
            expanded.append(raw)
    result['requirements'] = expanded
    return result


def prepared_inventory(value, models):
    return AssetPreparation.model_validate(hydrate_inventory(value.model_dump(mode='json'), models))
