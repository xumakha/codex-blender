"""Plan placements and motion without asking the planner to copy prepared geometry."""
from pydantic import Field

from .asset_preparation import PreparedRequirement
from .models import Model, Object, ShotDesign, ElementBinding, Color, AssemblyMotion, Repetition
from .shot_repairs import ObjectEdit, ShotVisualRepair, apply_repair, repair_context


class PreparedCopy(Model):
    name: str = Field(min_length=1, max_length=40)
    # None creates an invisible pivot at the origin. A name copies an existing
    # prepared component, including its source model, materials and local pivot.
    source: str | None = None


class PreparedObjectEdit(ObjectEdit):
    color: Color | None = None
    recolor: Color | None = None
    metallic: float | None = Field(default=None, ge=0, le=1)
    roughness: float | None = Field(default=None, ge=0, le=1)
    transmission: float | None = Field(default=None, ge=0, le=1)
    repeat: Repetition | None = None
    clear_repeat: bool = False


class PreparedShotLayout(ShotVisualRepair):
    object_edits: list[PreparedObjectEdit] = Field(default_factory=list, max_length=150)
    additions: list[PreparedCopy] = Field(default_factory=list, max_length=150)
    background: Color | None = None
    floor: Color | None = None
    assembly_motions: list[AssemblyMotion] = Field(default_factory=list, max_length=30)


INSTRUCTIONS = '''
The output schema is PreparedShotLayout. All scene_base objects and rigs ALREADY EXIST.
Return only object_edits and bone_edits needed for staging and motion, plus camera,
lighting and action/element bindings. Never copy unchanged objects, models, materials,
bone rest positions or entire rigs into the response. Null means keep the existing
value, [] clears a track. Keep ground=false and every prepared component, including
hidden expression variants. Set bindings for every action and element_bindings for
every physical shot element, with exactly its requested parts. The base element
bindings identify each prepared assembly; fill in its part references when needed.
Use the actual existing object/rig/bone names. Transform edits use local coordinates
and degrees; retain required parent links and rig rest geometry. Place the existing
root groups, then animate their named parts/bones. Keep real support and prop contact.
additions is only for necessary extra instances or invisible pivots: source is the
exact scene_base object name to copy, or null for an empty at [0,0,0]. Copies retain
their source's parent/local transform until object_edits changes them. Copy each
needed component explicitly; children/rigs are not implicitly copied. Set transforms,
parenting and keys of new objects through object_edits. Do not add geometry or paths.
Instance color/recolor, roughness, metallic and transmission can change through
object_edits without creating geometry. repeat changes an instance recipe;
clear_repeat=true removes it. Keep all quantities required by the storyboard.
Static components need no edit. Return assembly_motions only when requested.
'''


def prepared_base(task):
    """Use complete, unambiguous recipes; retain the legacy path for other inputs."""
    elements = [item for item in task.get('shot', {}).get('elements', [])
                if item.get('construction') != 'overlay']
    rows = {row.get('id'): row for row in task.get('prepared_requirements', [])}
    if not elements or any(item.get('requirement_id') not in rows for item in elements):
        return None
    objects, rigs, bindings = [], [], []
    for element in elements:
        try:
            requirement = PreparedRequirement.model_validate(rows[element['requirement_id']])
        except ValueError:
            return None
        if requirement.missing or not requirement.objects:
            return None
        objects.extend(obj.model_copy(deep=True) for obj in requirement.objects)
        rigs.extend(rig.model_copy(deep=True) for rig in requirement.rigs)
        roots = [obj.name for obj in requirement.objects if obj.parent is None]
        if not roots or len(roots) > 100:
            return None
        bindings.append(ElementBinding(element_id=element['id'], objects=roots))
    if (len({obj.name for obj in objects}) != len(objects)
            or len({rig.name for rig in rigs}) != len(rigs)
            or {obj.name for obj in objects} & {rig.name for rig in rigs}):
        return None  # Do not guess how to rename explicitly authored links.
    return ShotDesign(ground=False, objects=objects, rigs=rigs, element_bindings=bindings)


def layout_context(task, base):
    result = dict(task)
    result['prepared_requirements'] = [
        {key: value for key, value in row.items() if key not in {'objects', 'rigs'}}
        for row in task.get('prepared_requirements', [])]
    result['scene_base'] = repair_context(base)
    if isinstance(result.get('repair_feedback'), dict):
        result['repair_feedback'] = {key: value for key, value in result['repair_feedback'].items()
                                     if key != 'previous_design'}
    return result


def apply_layout(base, layout):
    updated = base.model_copy(deep=True)
    sources = {obj.name: obj for obj in base.objects}
    names = set(sources)
    for addition in layout.additions:
        if addition.name in names:
            raise ValueError('Prepared copy needs a unique object name: ' + addition.name)
        if addition.source is None:
            obj = Object(name=addition.name, kind='empty', location=(0, 0, 0))
        else:
            if addition.source not in sources:
                raise ValueError('Prepared copy needs an existing source: ' + addition.source)
            obj = sources[addition.source].model_copy(deep=True, update={'name': addition.name})
        updated.objects.append(obj)
        names.add(addition.name)
    patch_data = layout.model_dump(mode='json', include=set(ShotVisualRepair.model_fields))
    patch_data['object_edits'] = [edit.model_dump(mode='json', include=set(ObjectEdit.model_fields))
                                for edit in layout.object_edits]
    patch = ShotVisualRepair.model_validate(patch_data)
    updated = apply_repair(updated, patch)
    value = updated.model_dump(mode='json')
    objects = {obj['name']: obj for obj in value['objects']}
    for edit in layout.object_edits:
        if edit.clear_repeat and edit.repeat is not None:
            raise ValueError('Choose repeat or clear_repeat, not both: ' + edit.name)
        for field in ('color', 'recolor', 'metallic', 'roughness', 'transmission', 'repeat'):
            child = edit.model_dump(mode='json')[field]
            if child is not None:
                objects[edit.name][field] = child
        if edit.clear_repeat:
            objects[edit.name]['repeat'] = None
    for field in ('background', 'floor'):
        if getattr(layout, field) is not None:
            value[field] = getattr(layout, field)
    value['assembly_motions'] = [motion.model_dump(mode='json') for motion in layout.assembly_motions]
    return ShotDesign.model_validate(value)
