"""Small, validated edits to a rendered shot; unchanged geometry and rigs stay local."""
from pydantic import Field
from .models import (Model, Vec3, Keyframe, BoneKeyframe, Camera, AreaLight,
                     ActionBinding, ElementBinding, ShotDesign)


class ObjectEdit(Model):
    name: str = Field(min_length=1,max_length=100)
    location: Vec3 | None = None
    rotation: Vec3 | None = None
    scale: Vec3 | None = None
    parent: str | None = None
    detach: bool = False
    asset_pivot: Vec3 | None = None
    visible: bool | None = None
    opacity: float | None = Field(default=None,ge=0,le=1)
    keyframes: list[Keyframe] | None = Field(default=None,max_length=100)


class BoneEdit(Model):
    rig: str
    bone: str
    rotation: Vec3 | None = None
    keyframes: list[BoneKeyframe] | None = Field(default=None,max_length=100)


class ShotVisualRepair(Model):
    object_edits: list[ObjectEdit] = Field(default_factory=list,max_length=150)
    bone_edits: list[BoneEdit] = Field(default_factory=list,max_length=300)
    camera: Camera | None = None
    ambient: float | None = Field(default=None,ge=0,le=10)
    lights: list[AreaLight] | None = Field(default=None,max_length=10)
    bindings: list[ActionBinding] | None = None
    element_bindings: list[ElementBinding] | None = None


INSTRUCTIONS = '''Repair only the demonstrated defects in this rendered shot.
Return a SMALL ShotVisualRepair, not the complete scene. object_edits contains only
existing object names whose transforms, visibility or keyframes need to change.
Null leaves a field unchanged; keyframes=[] clears that track. parent=null leaves
parenting unchanged; detach=true explicitly removes the parent. Use local coordinates
and degrees. Keep positive scales, actual support contact and physical moving pivots.
bone_edits changes only existing named bones' pose/keys; their rest geometry and
bindings stay intact. Do not rename, add, delete or replace geometry, models or rigs.
Keep working parts, quantities, narration, timings and unaffected bindings unchanged.
Return camera only if framing must change; use subjects to frame the actual subject,
excluding distant terrain. Return lights/ambient only when illumination needs repair.
Return bindings/element_bindings only if changed tracks require corresponding updates.
Inspect the actual supplied images. Prefer a simple pose or before/after states when
a complicated interaction is unnecessary. Never remove a required action to hide a defect.
'''


def repair_context(design):
    """Keep placement/motion data, omit unused geometry and redundant null fields."""
    value=design.model_dump(mode='json')
    keys={'name','kind','asset','parent','location','rotation','scale','visible','opacity',
          'repeat','asset_nodes','asset_pivot','keyframes'}
    value['objects']=[{key:item for key,item in obj.items() if key in keys} for obj in value['objects']]
    def compact(item):
        if isinstance(item,dict):
            return {key:compact(child) for key,child in item.items() if child is not None and child!=[]}
        if isinstance(item,list):return [compact(child) for child in item]
        return item
    return compact(value)


def apply_repair(design, patch):
    """Apply atomically to a copy; the caller validates its prepared-asset contract."""
    updated=design.model_dump(mode='json')
    objects={obj['name']:obj for obj in updated['objects']}
    seen=set()
    for edit in patch.object_edits:
        if edit.name not in objects or edit.name in seen:
            raise ValueError('Shot repair must edit each existing object at most once: '+edit.name)
        seen.add(edit.name)
        if edit.detach and edit.parent is not None:
            raise ValueError('Choose parent or detach, not both: '+edit.name)
        for field,value in edit.model_dump(mode='json').items():
            if field not in {'name','detach'} and value is not None:
                objects[edit.name][field]=value
        if edit.detach:objects[edit.name]['parent']=None
    bones={(rig['name'],bone['name']):bone for rig in updated['rigs'] for bone in rig['bones']}
    seen=set()
    for edit in patch.bone_edits:
        key=(edit.rig,edit.bone)
        if key not in bones or key in seen:
            raise ValueError('Shot repair must edit each existing bone at most once: '+str(key))
        seen.add(key)
        for field in ('rotation','keyframes'):
            value=edit.model_dump(mode='json')[field]
            if value is not None:bones[key][field]=value
    for field in ('camera','ambient','lights','bindings','element_bindings'):
        value=patch.model_dump(mode='json')[field]
        if value is not None:updated[field]=value
    return ShotDesign.model_validate(updated)
