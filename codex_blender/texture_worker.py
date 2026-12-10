"""Blender-only UV/texture compiler. No provider credentials enter this process."""
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Matrix

sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
from codex_blender.jobs import write_json
from codex_blender.render_device import configure_cycles_device, render_still


def prepare(request):
    from PIL import Image, ImageDraw
    folder=Path(request['folder'])
    bpy.ops.wm.open_mainfile(filepath=request['blend'])
    selected=list(bpy.context.selected_objects)
    meshes=[obj for obj in selected if obj.type=='MESH' and obj.data.polygons]
    if not meshes:raise ValueError('Asset không có bề mặt mesh để tạo UV')
    # UV edits require mesh copies. Equal geometry/material instances share the
    # same UV mesh, so repeated shapes do not become independent geometry.
    copies={}; representatives=[]
    for obj in meshes:
        identity=(obj.data.as_pointer(),tuple(slot.material.as_pointer() if slot.material else 0 for slot in obj.material_slots))
        if identity not in copies:
            copies[identity]=obj.data.copy();representatives.append(obj)
        obj.data=copies[identity]
    bpy.ops.object.select_all(action='DESELECT')
    for obj in representatives:obj.select_set(True)
    bpy.context.view_layer.objects.active=representatives[0]
    bpy.ops.object.mode_set(mode='EDIT');bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.smart_project(angle_limit=math.radians(66),island_margin=.015,scale_to_bounds=True)
    bpy.ops.object.mode_set(mode='OBJECT')
    atlas=bpy.data.images.new('FrameStudio base atlas',width=1024,height=1024,alpha=False)
    for obj in representatives:
        if not obj.material_slots:
            material=bpy.data.materials.new('Base material');material.diffuse_color=(.7,.7,.7,1)
            obj.data.materials.append(material)
        for slot in obj.material_slots:
            material=(slot.material.copy() if slot.material else bpy.data.materials.new('Base material'))
            slot.link='OBJECT';slot.material=material;material.use_nodes=True
            node=material.node_tree.nodes.new('ShaderNodeTexImage');node.name='FrameStudio Atlas Target';node.image=atlas
            material.node_tree.nodes.active=node
    # Propagate object-linked materials to identical instances of each prototype.
    for obj in meshes:
        prototype=next(rep for rep in representatives if rep.data==obj.data)
        for index,slot in enumerate(obj.material_slots):
            slot.link='OBJECT';slot.material=prototype.material_slots[index].material
    scene=bpy.context.scene;scene.render.engine='CYCLES';scene.cycles.samples=1
    scene.cycles.device='CPU';scene.render.bake.use_pass_direct=False;scene.render.bake.use_pass_indirect=False
    scene.render.bake.use_pass_color=True;scene.render.bake.margin=12
    bpy.ops.object.bake(type='DIFFUSE')
    atlas.filepath_raw=str(folder/'base-color.png');atlas.file_format='PNG';atlas.save()
    guide=Image.open(folder/'base-color.png').convert('RGB');draw=ImageDraw.Draw(guide)
    for obj in representatives:
        uv=obj.data.uv_layers.active.data
        for face in obj.data.polygons:
            points=[(float(uv[i].uv.x)*1023,(1-float(uv[i].uv.y))*1023) for i in face.loop_indices]
            draw.line(points+[points[0]],fill=(18,18,18),width=1)
    guide.save(folder/'uv-guide.png')
    bpy.ops.object.select_all(action='DESELECT')
    for obj in selected:obj.select_set(True)
    bpy.context.view_layer.objects.active=meshes[0]
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/'uv-source.blend'))
    write_json(folder/'uv-layout.json',{'objects':[obj.name for obj in selected],
        'mesh_count':len(meshes),'unique_uv_meshes':len(representatives),'resolution':1024})


def apply(request):
    folder=Path(request['folder']);bpy.ops.wm.open_mainfile(filepath=str(folder/'uv-source.blend'))
    layout=json.loads((folder/'uv-layout.json').read_text(encoding='utf-8'))
    objects=[bpy.data.objects[name] for name in layout['objects']]
    image=bpy.data.images.load(str(folder/'texture.png'));image.pack()
    materials=set()
    for obj in objects:
        if obj.type!='MESH':continue
        for slot in obj.material_slots:
            material=slot.material
            if not material or material in materials:continue
            materials.add(material);material.use_nodes=True
            shader=next((node for node in material.node_tree.nodes if node.type=='BSDF_PRINCIPLED'),None)
            if shader is None:continue
            node=material.node_tree.nodes.new('ShaderNodeTexImage');node.image=image
            material.node_tree.links.new(node.outputs['Color'],shader.inputs['Base Color'])
    bpy.ops.object.select_all(action='DESELECT')
    for obj in objects:obj.select_set(True)
    bpy.context.view_layer.update()
    bpy.ops.export_scene.gltf(filepath=str(folder/'assembly.glb'),export_format='GLB',
        use_selection=True,export_animations=False,export_skins=True,export_apply=True)
    bpy.ops.wm.save_as_mainfile(filepath=str(folder/'assembly.blend'))
    # Editable component models retain local origins; their source models stay intact.
    metadata=json.loads(Path(request['metadata']).read_text(encoding='utf-8'))
    recipe=json.loads(Path(request['recipe']).read_text(encoding='utf-8'))
    aliases=metadata['node_aliases'];logical=set(aliases.values());cache={}
    for spec in recipe['objects']:
        if spec['kind']=='empty':continue
        obj=bpy.data.objects[aliases[spec['name']]]
        owned=[]
        def visit(node):
            if node!=obj and node.name in logical:return
            owned.append(node)
            for child in node.children:visit(child)
        visit(obj)
        meshes=[node for node in owned if node.type=='MESH']
        if not meshes:raise ValueError('Textured component has no mesh: '+spec['name'])
        key=tuple((node.data.as_pointer(),tuple(slot.material.as_pointer() if slot.material else 0 for slot in node.material_slots)) for node in meshes)
        if key not in cache:
            target=folder/'parts'/f'part-{len(cache):03d}.glb';target.parent.mkdir(exist_ok=True)
            parent,basis=obj.parent,obj.matrix_basis.copy()
            try:
                obj.parent=None;obj.matrix_world=Matrix.Identity(4);bpy.context.view_layer.update()
                bpy.ops.object.select_all(action='DESELECT')
                for node in owned:node.select_set(True)
                bpy.context.view_layer.objects.active=obj
                bpy.ops.export_scene.gltf(filepath=str(target),export_format='GLB',use_selection=True,
                    export_animations=False,export_skins=False,export_apply=True)
            finally:
                obj.parent=parent;obj.matrix_basis=basis
            cache[key]=target.relative_to(Path(request['library'])).as_posix()
        spec.update(asset=cache[key],asset_nodes=[],asset_pivot=[0,0,0],recolor=None)
    write_json(folder/'assembly.json',recipe)
    # The saved blend/GLB preserve the original rig. Only UVs and materials changed.
    from codex_blender.unity_assets import validate_node_metadata,_read_document
    validate_node_metadata(_read_document(folder/'assembly.glb'),metadata)
    write_json(folder/'assembly.unity.json',metadata)
    # Render three static material/UV previews; animation is reviewed later in Unity.
    from mathutils import Vector
    points=[obj.matrix_world@Vector(corner) for obj in objects if obj.type=='MESH' for corner in obj.bound_box]
    low=Vector([min(p[i] for p in points) for i in range(3)]);high=Vector([max(p[i] for p in points) for i in range(3)])
    center=(low+high)/2;radius=max((high-low).length/2,.1)
    scene=bpy.context.scene;scene.render.engine='CYCLES';scene.cycles.samples=4
    configure_cycles_device(scene);scene.cycles.use_denoising=True
    scene.render.resolution_x=384;scene.render.resolution_y=384;scene.render.resolution_percentage=100
    scene.render.image_settings.file_format='PNG';scene.world=bpy.data.worlds.new('Texture preview')
    scene.world.use_nodes=True;scene.world.node_tree.nodes['Background'].inputs[0].default_value=(.2,.2,.2,1)
    for direction in ((3,-4,5),(-4,-2,3)):
        bpy.ops.object.light_add(type='AREA',location=center+Vector(direction)*radius)
        lamp=bpy.context.object;lamp.data.energy=900*radius**2;lamp.data.size=radius*3
        lamp.rotation_euler=(center-lamp.location).to_track_quat('-Z','Y').to_euler()
    bpy.ops.object.camera_add();camera=bpy.context.object;camera.data.lens=45;scene.camera=camera
    for index,direction in enumerate(((3,-7,3),(1,-.7,.1),(1,-1,4))):
        camera.location=center+Vector(direction).normalized()*radius*3.8
        camera.rotation_euler=(center-camera.location).to_track_quat('-Z','Y').to_euler()
        scene.render.filepath=str(folder/f'preview-{index}.png');render_still(scene)


if __name__=='__main__':
    args=sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else sys.argv[1:]
    request=json.loads(Path(args[0]).read_text(encoding='utf-8'))
    {'prepare':prepare,'apply':apply}[request['action']](request)
