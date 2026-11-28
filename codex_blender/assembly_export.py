"""Export editable, shared component recipes for the existing shot/render pipeline."""
import hashlib
import json
import math
from pathlib import Path

from .models import Object,Camera,validate_objects
from .jobs import write_json


def _name(value):
    return value if len(value)<=36 else value[:24]+'_'+hashlib.sha256(value.encode()).hexdigest()[:10]


def _appearance(obj):
    """Single non-emissive materials can be overridden per shared mesh instance."""
    if len(obj.material_slots)!=1:return None
    mat=obj.material_slots[0].material
    shader=mat.node_tree.nodes.get('Principled BSDF') if mat and mat.use_nodes else None
    if shader is None or shader.inputs['Emission Strength'].default_value>0:return None
    if any(shader.inputs[key].is_linked for key in ('Base Color','Metallic','Roughness','Transmission Weight')):return None
    rgb=shader.inputs['Base Color'].default_value[:3]
    def srgb(v):return max(0,min(255,round((12.92*v if v<=.0031308 else 1.055*v**(1/2.4)-.055)*255)))
    return {'recolor':'#'+''.join(f'{srgb(v):02X}' for v in rgb),
            'metallic':shader.inputs['Metallic'].default_value,
            'roughness':shader.inputs['Roughness'].default_value,
            'transmission':shader.inputs['Transmission Weight'].default_value}


def export_recipe(root,destination,asset_root,manager=None):
    """Keep original local coordinates/pivots; export each canonical geometry only once."""
    import bpy
    from mathutils import Matrix
    asset_root=Path(asset_root).resolve();destination=Path(destination).resolve()
    if not destination.is_relative_to(asset_root):raise ValueError('Recipe path escapes asset library')
    from .asset_manager import AssetManager
    manager=manager or AssetManager(asset_root)
    source=json.loads(root.get('blueprint','{}'))
    if not source.get('parts'):raise ValueError('Editable assembly needs its source blueprint')
    authored={obj['part_name']:obj for obj in root.children_recursive if obj.get('part_name')}
    names={part['name']:_name(part['name']) for part in source['parts']}
    if 'AssemblyRoot' in names.values() or len(set(names.values()))!=len(names):raise ValueError('Recipe names collide')
    objects=[Object(name='AssemblyRoot',kind='empty',location=tuple(root.location),
                    rotation=tuple(math.degrees(v) for v in root.rotation_euler),scale=tuple(root.scale))]
    movable=[];components=set()
    for part in source['parts']:
        obj=authored[part['name']]
        common={'name':names[part['name']],'parent':names.get(part.get('parent'),'AssemblyRoot'),
                'location':tuple(obj.location),'rotation':tuple(math.degrees(v) for v in obj.rotation_euler),'scale':tuple(obj.scale)}
        if part.get('movable'):movable.append(names[part['name']])
        if obj.type=='EMPTY' and not part.get('asset_id') and not obj.get('asset_id'):
            objects.append(Object(kind='empty',**common));continue
        if obj.get('asset_id'):
            entry=manager.get(obj['asset_id'])
            if Path(entry['source_file']).suffix.lower()!='.glb':raise ValueError('Recipe components must have GLB sources')
            appearance={}
            parameters=part.get('parameters',{})
            if parameters.get('color') or parameters.get('material','original')!='original':
                meshes=[child for child in obj.children_recursive if child.type=='MESH']
                appearance=(_appearance(meshes[0]) if meshes else None) or {}
            common['asset_pivot']=part.get('pivot') or (0,0,0)
            relative=entry['source_file']
        elif obj.type=='MESH':
            appearance=_appearance(obj)
            evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=evaluated.to_mesh()
            try:
                data={'revision':1,'vertices':[[round(v,7) for v in vertex.co] for vertex in mesh.vertices],
                      'faces':[list(face.vertices) for face in mesh.polygons],
                      'smooth':[face.use_smooth for face in mesh.polygons]}
                if appearance is None:
                    data['materials']=[slot.material.get('universal_material',slot.material.name) for slot in obj.material_slots]
                digest=hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()[:24]
            finally:evaluated.to_mesh_clear()
            output=asset_root/'generated/shared-components'/f'{digest}.glb'
            if not output.is_file():
                output.parent.mkdir(parents=True,exist_ok=True)
                parent=obj.parent;local=obj.matrix_basis.copy()
                try:
                    obj.parent=None;obj.matrix_world=Matrix.Identity(4)
                    bpy.context.view_layer.update();bpy.ops.object.select_all(action='DESELECT')
                    obj.select_set(True);bpy.context.view_layer.objects.active=obj
                    partial=output.with_suffix('.partial.glb')
                    bpy.ops.export_scene.gltf(filepath=str(partial),export_format='GLB',use_selection=True,
                        export_animations=False,export_skins=False,export_apply=True)
                    partial.replace(output)
                finally:
                    obj.parent=parent;obj.matrix_basis=local;bpy.context.view_layer.update()
                lo=[min(vertex[i] for vertex in data['vertices']) for i in range(3)]
                hi=[max(vertex[i] for vertex in data['vertices']) for i in range(3)]
                write_json(output.with_suffix('.asset.json'),{
                    'name':'Shared '+obj.get('primitive_kind','component'),'category':'shared-components',
                    'description':'Canonical geometry; material and transforms are instance properties.',
                    'tags':['procedural','shared-component'],'source':'procedural',
                    'internal':True,
                    'dimensions':[b-a for a,b in zip(lo,hi)]})
            relative=output.relative_to(asset_root).as_posix()
            appearance=appearance or {}
        else:raise ValueError('Unsupported assembly part '+obj.name)
        components.add(relative)
        objects.append(Object(kind='model',asset=relative,**appearance,**common))
    validate_objects(objects,Camera(),1)
    result={'version':1,'objects':[obj.model_dump(mode='json') for obj in objects],
            'rigs':[],'movable_parts':movable,'attachment_points':source.get('attachment_points',{}),
            'component_assets':sorted(components)}
    destination.parent.mkdir(parents=True,exist_ok=True);write_json(destination,result)
    return result
