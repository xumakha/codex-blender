"""Import each GLB once per Blender scene; clone object hierarchies with shared mesh data."""
from pathlib import Path

_CACHE={}


def clone_objects(originals,collection=None,*,linked=True):
    import bpy
    target=collection or bpy.context.collection
    copies={}
    for original in originals:
        copy=original.copy()
        if original.data and not linked:copy.data=original.data.copy()
        if original.animation_data and original.animation_data.action:
            copy.animation_data.action=original.animation_data.action.copy()
        target.objects.link(copy);copies[original]=copy
    for original,copy in copies.items():
        copy.parent=copies.get(original.parent,original.parent)
        for modifier in copy.modifiers:
            if modifier.type=='ARMATURE' and modifier.object in copies:modifier.object=copies[modifier.object]
        for constraint in copy.constraints:
            if hasattr(constraint,'target') and constraint.target in copies:constraint.target=copies[constraint.target]
        if copy.type=='ARMATURE':
            for bone in copy.pose.bones:
                for constraint in bone.constraints:
                    if hasattr(constraint,'target') and constraint.target in copies:constraint.target=copies[constraint.target]
    return copies


def import_gltf(path,collection=None):
    import bpy
    path=Path(path).resolve();stat=path.stat()
    key=(str(path),stat.st_mtime_ns,stat.st_size)
    originals=_CACHE.get(key)
    try:
        valid=originals and all(bpy.data.objects.get(obj.name)==obj for obj in originals)
    except ReferenceError:valid=False
    if not valid:
        before=set(bpy.data.objects);bpy.ops.import_scene.gltf(filepath=str(path))
        originals=list(set(bpy.data.objects)-before)
        hidden=bpy.data.collections.get('Universal / source prototypes')
        if hidden is None:
            hidden=bpy.data.collections.new('Universal / source prototypes')
            bpy.context.scene.collection.children.link(hidden)
            hidden.hide_render=True;hidden.hide_viewport=True
        for obj in originals:
            for old in list(obj.users_collection):old.objects.unlink(obj)
            hidden.objects.link(obj)
        _CACHE[key]=originals
    return set(clone_objects(originals,collection).values())
