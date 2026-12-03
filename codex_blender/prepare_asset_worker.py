"""Bake generated/reference-based assemblies into editable reusable component GLBs before screenplay."""
import json
import math
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
print('Asset worker: importing Blender runtime',flush=True)
import bpy
print('Asset worker: Blender '+bpy.app.version_string,flush=True)
from mathutils import Vector,Matrix
import render_scene as R
from render_device import configure_cycles_device, render_still
from rigging import build_rigs
from component_reuse import primitive_key, reuse_prototype

def add_export_object(data, root, output_root=None):
    source = root
    if data['kind'] == 'model' and output_root is not None and (output_root/data['asset']).is_file():
        source = output_root
    obj = R.add_object(data, source, None)
    # glTF exports meshes; bake renderable curves before measuring/exporting.
    # Only the working scene changes; source models and the design stay intact.
    if obj.type == 'CURVE':
        bpy.ops.object.select_all(action='DESELECT')
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.convert(target='MESH')
        obj = bpy.context.object
    return obj


def main(options):
    root=Path(options['root']);folder=Path(options['folder']);folder.mkdir(parents=True,exist_ok=True)
    output_root=Path(options.get('output_root',root))
    design=options['design'];bpy.ops.wm.read_factory_settings(use_empty=True)
    authored={};owned={}
    for data in design['objects']:
        obj=add_export_object(data,root);authored[data['name']]=obj
        owned[data['name']]={obj,*obj.children_recursive}
    for data in design['objects']:
        if data['parent']:authored[data['name']].parent=authored[data['parent']]
    bpy.context.view_layer.update()
    prototypes=[];component_paths=[]
    for index,data in enumerate(design['objects']):
        prototype=dict(data);prototype['keyframes']=[]
        if data['kind']=='empty':prototypes.append(prototype);continue
        # Existing models already support transforms, extraction and material overrides.
        # Keep their path instead of baking an identical copy into every assembly.
        if data['kind']=='model':
            prototypes.append(prototype)
            component_paths.append(data['asset'])
            continue
        obj=authored[data['name']];parent=obj.parent;local=obj.matrix_basis.copy()
        key=primitive_key(data)
        existing=(root/'generated'/'shared-geometry'/f'{key}.glb') if key else None
        output=(existing if existing.is_file() else output_root/'generated'/'shared-geometry'/f'{key}.glb') if key else folder/f'part-{index:03d}.glb'
        output.parent.mkdir(parents=True,exist_ok=True)
        if key and output.is_file():
            relative=output.relative_to(root if output==existing else output_root).as_posix()
            prototypes.append(reuse_prototype(data,relative));component_paths.append(relative)
            continue
        partial=output.with_suffix('.partial.glb')
        try:
            obj.parent=None;obj.matrix_world=Matrix.Identity(4)
            bpy.context.view_layer.update();bpy.ops.object.select_all(action='DESELECT')
            points=[child.matrix_world@Vector(corner) for child in owned[data['name']] if child.type=='MESH' for corner in child.bound_box]
            if not points:
                raise ValueError(f"{data['name']}: no exportable geometry in component")
            lower=[min(p[i] for p in points) for i in range(3)];upper=[max(p[i] for p in points) for i in range(3)]
            for child in owned[data['name']]:child.select_set(True)
            bpy.context.view_layer.objects.active=obj
            bpy.ops.export_scene.gltf(filepath=str(partial),export_format='GLB',use_selection=True,
                export_animations=False,export_skins=False,export_apply=True)
            partial.replace(output)
        finally:
            obj.parent=parent;obj.matrix_basis=local
        relative=output.relative_to(output_root).as_posix();component_paths.append(relative)
        meta={'name':options['name']+' · '+data['name'],'description':design['description'],
              'source':'blender','tags':['auto-prepared','component',options['requirement']],
              'dimensions':[b-a for a,b in zip(lower,upper)],'local_bounds':[lower,upper],
              'component_of':(folder/'assembly.glb').relative_to(output_root).as_posix(),
              'reference_assets':design['reference_assets'],'preview':(folder/'preview.png').relative_to(output_root).as_posix()}
        if key:
            meta.update(name='Shared '+data['kind'],
                        description='Reusable unit geometry; set color, scale and material per instance.',
                        tags=['shared-geometry',data['kind']],category='Core')
            meta.pop('component_of',None)
        output.with_suffix('.asset.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
        prototype=reuse_prototype(data,relative) if key else prototype
        if not key:
            prototype.update(kind='model',mesh=None,curve=None,asset=relative,asset_nodes=[],asset_pivot=[0,0,0],recolor=None,transmission=0,bevel=0)
        prototypes.append(prototype)
    # Rebuild the full assembly with repetitions after exporting each reusable template once.
    bpy.ops.wm.read_factory_settings(use_empty=True)
    expanded=R.expand_objects(prototypes);authored={}
    for data in expanded:authored[data['name']]=add_export_object(data,root,output_root)
    for data in expanded:
        if data['parent']:authored[data['name']].parent=authored[data['parent']]
    bpy.context.view_layer.update()
    build_rigs(design['rigs'],authored,1,1)
    R.animate_visibility(expanded,authored,1,1)
    R.animate_opacity(expanded,authored,1,1)
    # Keep a complete, rigged model as well as the separately controllable parts.
    bpy.ops.object.select_all(action='SELECT')
    complete=folder/'assembly.glb'
    bpy.ops.export_scene.gltf(filepath=str(complete),export_format='GLB',use_selection=True,export_animations=False,export_skins=True,export_apply=True)
    recipe={'objects':prototypes,'rigs':design['rigs']}
    if design.get('component_repairs'):
        recipe['component_repairs']=design['component_repairs']
    (folder/'assembly.json').write_text(json.dumps(recipe,ensure_ascii=False,indent=2),encoding='utf-8')
    complete.with_suffix('.asset.json').write_text(json.dumps({'name':options['name'],'description':design['description'],
        'source':'blender','tags':['auto-prepared','assembly',options['requirement']],
        'preview':(folder/'preview.png').relative_to(output_root).as_posix(),'reference_assets':design['reference_assets'],
        'assembly_recipe':(folder/'assembly.json').relative_to(output_root).as_posix(),'rigged':bool(design['rigs']),
        'component_assets':list(dict.fromkeys(component_paths))},ensure_ascii=False,indent=2),encoding='utf-8')
    # Imported models also keep hidden source meshes in the scene cache.
    # Frame the authored assembly, excluding those unused library originals.
    meshes={child for obj in authored.values() for child in {obj,*obj.children_recursive} if child.type=='MESH'}
    points=[o.matrix_world@Vector(c) for o in meshes for c in o.bound_box]
    if not points:
        raise ValueError('No exportable geometry in assembly')
    lo=Vector([min(p[i] for p in points) for i in range(3)]);hi=Vector([max(p[i] for p in points) for i in range(3)])
    metadata_path=complete.with_suffix('.asset.json')
    metadata=json.loads(metadata_path.read_text(encoding='utf-8'))
    metadata.update(dimensions=[b-a for a,b in zip(lo,hi)], local_bounds=[list(lo),list(hi)])
    metadata_path.write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
    center=(lo+hi)/2;radius=max((hi-lo).length/2,.15)
    scene=bpy.context.scene;scene.render.engine='CYCLES';scene.cycles.samples=4
    configure_cycles_device(scene)
    preview_resolution=options.get('preview_resolution',256)
    if type(preview_resolution) is not int or not 128<=preview_resolution<=1024:
        raise ValueError('Asset preview resolution must be an integer from 128 to 1024')
    scene.cycles.use_denoising=True;scene.render.resolution_x=preview_resolution;scene.render.resolution_y=preview_resolution
    scene.render.resolution_percentage=100;scene.render.image_settings.file_format='PNG'
    scene.world=bpy.data.worlds.new('Preview world');scene.world.use_nodes=True
    scene.world.node_tree.nodes['Background'].inputs[0].default_value=(.22,.22,.22,1)
    scene.world.node_tree.nodes['Background'].inputs[1].default_value=.6
    for loc,power in [((3,-4,5),1200),((-4,-2,3),800),((2,3,4),1000)]:
        bpy.ops.object.light_add(type='AREA',location=center+Vector(loc)*radius)
        lamp=bpy.context.object;lamp.data.energy=power*radius**2;lamp.data.shape='DISK';lamp.data.size=radius*4;R.track(lamp,center)
    bpy.ops.object.camera_add(location=center+Vector((3,-7,2.8)).normalized()*radius*3.8)
    camera=bpy.context.object;camera.data.lens=45;R.track(camera,center);scene.camera=camera
    # Preserve the authored projection for comparisons: perspective can make
    # identical instances at different heights appear to have different sizes.
    if design.get('camera',{}).get('projection')=='orthographic':
        camera.data.type='ORTHO';camera.data.ortho_scale=radius*2.2
    scene.render.filepath=str(folder/'preview.png')
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/'assembly.blend'))
    render_still(scene)
    # A side view exposes disconnected interfaces and false solid containers
    # hidden by a hero angle. Keep the original preview and editable blend.
    # A slight front offset keeps adjacent assemblies visible in the side view.
    camera.location = center+Vector((1,-.65,.12)).normalized()*radius*3.8
    R.track(camera,center)
    scene.render.filepath=str(folder/'preview-side.png')
    render_still(scene)
    camera.location = center+Vector((1,-1,4)).normalized()*radius*3.8
    R.track(camera,center)
    scene.render.filepath=str(folder/'preview-top.png')
    render_still(scene)
    (folder/'result.json').write_text(json.dumps(recipe,ensure_ascii=False,indent=2),encoding='utf-8')
    print('PREPARED',options['requirement'],len(component_paths),'parts',flush=True)

if __name__=='__main__':
    args=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else sys.argv[1:]
    main(json.loads(Path(args[0]).read_text(encoding='utf-8')))
