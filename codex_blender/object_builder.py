"""Generic JSON composition engine; examples are data, not special engine branches."""
import hashlib
import json
from pathlib import Path
from pydantic import Field
from .models import Model


class PrimitiveParameters(Model):
    width: float = Field(default=1,gt=0,le=1000)
    depth: float = Field(default=1,gt=0,le=1000)
    height: float = Field(default=1,gt=0,le=1000)
    thickness: float = Field(default=.15,gt=0,le=100)
    radius: float | None = Field(default=None,gt=0,le=1000)
    bevel_radius: float = Field(default=.035,ge=0,le=1)
    bevel_segments: int = Field(default=3,ge=1,le=8)
    resolution: int = Field(default=24,ge=6,le=128)
    material: str = 'matte_plastic'
    color: str | None = None
    roughness: float | None = Field(default=None,ge=0,le=1)
    metallic: float | None = Field(default=None,ge=0,le=1)
    transparency: float | None = Field(default=None,ge=0,le=1)


class BlueprintPart(Model):
    name: str = Field(min_length=1,max_length=60)
    kind: str
    asset_id: str | None = None
    parameters: PrimitiveParameters = Field(default_factory=PrimitiveParameters)
    location: tuple[float,float,float] = (0,0,0)
    rotation: tuple[float,float,float] = (0,0,0)
    parent: str | None = None
    pivot: tuple[float,float,float] | None = None
    movable: bool = False


class Blueprint(Model):
    name: str
    category: str = 'composed'
    parts: list[BlueprintPart] = Field(min_length=1,max_length=150)


def compile_description(description,manager,compiler=None):
    from .primitive_generator import KINDS
    from .material_library import PRESETS
    from . import studio
    from .director import call_planner
    from .asset_manager import normalized
    words=set(normalized(description).split())
    assets=manager.read()['assets']
    ranked=sorted(assets,key=lambda a:len(words&set(normalized(a['name']+' '+' '.join(a['tags'])).split())),reverse=True)
    task={'description':description,'primitives':list(KINDS),'materials':list(PRESETS),
          'assets':[{key:a[key] for key in ('asset_id','name','category','dimensions','animation_support')} for a in ranked[:80]]}
    if compiler:return validate_blueprint(compiler(task))
    project=studio.create_project(studio.Draft(prompt=description))
    pid=project['id'];studio.save_project(pid,kind='object-composition',state='planning')
    instructions='''Decompose the described object into a compact reusable rounded, toy-like 3D blueprint.
Search supplied assets FIRST and use asset_id for matches. Compose missing objects from existing
primitives. Never duplicate geometry just to change color or size. Z up, front -Y, meters, rotations
in degrees. Local coordinates for children, explicit meaningful pivots for moving parts. No code/tools.
Respect the supplied primitive and material names. Empty parents use kind=empty. Keep details purposeful.
Return a complete recognizable object, preserving required parts and colors; no unrelated staging.'''
    instructions+='\nFor asset_id parts, use material=original and color=null unless a specific override is requested. Set width/depth/height to the desired physical bounds, preserving proportions of finished models.'
    def valid(value):
        validate_blueprint(value.model_dump(mode='json'))
        allowed={a['asset_id'] for a in assets}
        for part in value.parts:
            if part.asset_id and part.asset_id not in allowed:raise ValueError('Unknown asset ID')
            if part.kind not in {*KINDS,'empty'}:raise ValueError('Unknown primitive')
            if part.parameters.material not in PRESETS and not (part.asset_id and part.parameters.material=='original'):raise ValueError('Unknown material')
    try:
        value=call_planner(pid,studio.Draft(prompt=description),manager.root,Blueprint,task,instructions,'blueprint',valid)
        studio.save_project(pid,state='ready');return value.model_dump(mode='json')
    except Exception as exc:
        studio.save_project(pid,state='error',error=str(exc));raise


def validate_blueprint(blueprint):
    parts=blueprint.get('parts',[])
    if not parts:raise ValueError('Blueprint needs parts')
    names=[p['name'] for p in parts]
    if len(set(names))!=len(names):raise ValueError('Duplicate part names')
    parents={p['name']:p.get('parent') for p in parts}
    for name in names:
        seen={name};parent=parents[name]
        while parent:
            if parent not in parents:raise ValueError('Invalid parent '+parent)
            if parent in seen:raise ValueError('Parent cycle')
            seen.add(parent);parent=parents[parent]
    return blueprint


def build(blueprint,manager=None,*,name=None,collection=None):
    import bpy
    from mathutils import Vector,Matrix
    from .primitive_generator import create_primitive
    from .asset_manager import AssetManager
    if isinstance(blueprint,str):
        if blueprint.lstrip().startswith('{'):blueprint=json.loads(blueprint)
        else:
            manager=manager or AssetManager();matches=manager.search(blueprint)
            if matches:return manager.load(matches[0]['asset_id'],name=name,collection=collection)
            blueprint=compile_description(blueprint,manager)
    validate_blueprint(blueprint)
    manager=manager or AssetManager();target=collection or bpy.context.collection
    root=bpy.data.objects.new(name or blueprint.get('name','Assembly'),None);target.objects.link(root)
    objects={}
    for part in blueprint['parts']:
        options={key:value for key,value in part.get('parameters',{}).items() if value is not None}
        loaded=False
        if part.get('asset_id'):
            obj=manager.load(part['asset_id'],name=root.name+'/'+part['name'],collection=target)
            loaded=True
        elif part.get('search') and manager.search(part['search']):
            obj=manager.load(manager.search(part['search'])[0]['asset_id'],name=root.name+'/'+part['name'],collection=target)
            loaded=True
        elif part.get('kind')=='empty':
            obj=bpy.data.objects.new(root.name+'/'+part['name'],None);target.objects.link(obj)
        else:
            obj=create_primitive(part['kind'],root.name+'/'+part['name'],collection=target,**options)
        if loaded:
            if any(key in options for key in ('width','depth','height')):
                current=manager.get(obj['asset_id'])['dimensions']
                manager.resize(obj,(options.get('width',current[0]),options.get('depth',current[1]),options.get('height',current[2])))
            material=options.get('material','original')
            if material!='original' or 'color' in options:
                manager.apply_material(obj,material if material!='original' else 'matte_plastic',
                    **{key:options[key] for key in ('color','roughness','metallic','transparency') if key in options})
        objects[part['name']]=obj
        obj.location=part.get('location',options.get('location',(0,0,0)))
        import math
        obj.rotation_euler=[math.radians(v) for v in part.get('rotation',options.get('rotation',(0,0,0)))]
        if 'scale' in part:obj.scale=[a*b for a,b in zip(obj.scale,part['scale'])]
        obj['part_name']=part['name'];obj['movable']=bool(part.get('movable'))
        if part.get('pivot') is not None:
            pivot=Vector(part['pivot'])
            # Mesh origin changes use a copy, preserving the shared prototype.
            if obj.type=='MESH':
                obj.data=obj.data.copy();obj.data.transform(Matrix.Translation(-pivot))
                obj.location+=obj.rotation_euler.to_matrix()@Vector([pivot[i]*obj.scale[i] for i in range(3)])
            elif loaded:
                for child in obj.children:
                    child.matrix_basis=Matrix.Translation(-pivot)@child.matrix_basis
                obj.location+=obj.rotation_euler.to_matrix()@Vector([pivot[i]*obj.scale[i] for i in range(3)])
            obj['pivot']=list(pivot)
    for part in blueprint['parts']:
        objects[part['name']].parent=objects.get(part.get('parent'),root)
    root['blueprint']=json.dumps(blueprint,sort_keys=True)
    root['blueprint_hash']=hashlib.sha256(root['blueprint'].encode()).hexdigest()
    root['attachment_points']=json.dumps(blueprint.get('attachment_points',{}))
    bpy.context.view_layer.update()
    from .asset_validation import validate_objects
    diagnostic=validate_objects([root,*root.children_recursive],check_intersections=False)
    if diagnostic['errors'] or not diagnostic['meshes']:
        raise ValueError(diagnostic['errors'] or 'Assembly contains no geometry')
    return root


def save_blueprint(blueprint,path):
    from .jobs import write_json
    validate_blueprint(blueprint);path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    write_json(path,blueprint)
    return path
