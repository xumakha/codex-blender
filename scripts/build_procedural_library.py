"""Build/resume the reusable library once; never called per video."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import sys
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))

import bpy
from codex_blender.asset_manager import AssetManager
from codex_blender.primitive_generator import KINDS,create_primitive
from codex_blender.procedural_library import MECHANICAL,ARCHITECTURE,EFFECTS,blueprint
from codex_blender.procedural_examples import examples
from codex_blender.object_builder import build
from codex_blender.scene_builder import bounds,configure
from codex_blender.asset_validation import validate_objects,validate_registry
from codex_blender.material_library import PRESETS,get_material
from codex_blender.animation_presets import rig_character,apply,PRESETS as ACTIONS

CATALOG_NAMESPACE=uuid.UUID('f1fed71e-c356-4b0b-b037-f9764799d196')
LIBRARY_REVISION=2


def export(root,path):
    bpy.ops.object.select_all(action='DESELECT')
    for obj in [root,*root.children_recursive]:obj.select_set(True)
    bpy.context.view_layer.objects.active=root
    partial=path.with_suffix('.partial.glb')
    bpy.ops.export_scene.gltf(filepath=str(partial),export_format='GLB',use_selection=True,export_animations=False,export_skins=True)
    partial.replace(path)


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root');parser.add_argument('--resolution',type=int,default=640)
    parser.add_argument('--samples',type=int,default=8);parser.add_argument('--only',nargs='+');parser.add_argument('--resume',action='store_true')
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None);manager=AssetManager(args.root);root=manager.root
    pack=root/'procedural-v1';pack.mkdir(parents=True,exist_ok=True)
    bpy.context.preferences.filepaths.save_version=0
    manager.sync_existing()
    groups={'primitives':KINDS,'mechanical':MECHANICAL,'architecture':ARCHITECTURE,'effects':EFFECTS,'examples':tuple(examples()),'character':('inventor',),'materials':tuple(PRESETS)}
    catalogs=['# Blender Asset Catalog Definition File','VERSION 1']
    report={'python':sys.version,'blender':bpy.app.version_string,'groups':{},'errors':[],'warnings':[]}
    for category,kinds in groups.items():
        if args.only and category not in args.only:continue
        category_id=str(uuid.uuid5(CATALOG_NAMESPACE,category));catalogs.append(f'{category_id}:{category}:{category}')
        blend=pack/(category+'.blend');preview=pack/(category+'-contact.png');manifest=pack/(category+'-report.json')
        if args.resume and blend.exists() and preview.exists() and manifest.exists():
            previous=json.loads(manifest.read_text(encoding='utf-8'))
            if previous.get('revision')==LIBRARY_REVISION:
                report['groups'][category]=previous
                report['errors']+=previous['errors'];report['warnings']+=previous['warnings'];continue
        bpy.ops.wm.read_factory_settings(use_empty=True)
        source=bpy.data.collections.new('Universal/'+category);bpy.context.scene.collection.children.link(source)
        gallery=bpy.context.collection;roots=[];entries=[];group_errors=[];group_warnings=[]
        if category=='materials':
            for index,kind in enumerate(kinds):
                mat=get_material(kind);mat.asset_mark();mat.asset_data.catalog_id=category_id
                obj=create_primitive('rounded_cube',kind,material=mat,collection=source)
                roots.append(obj)
        else:
            for index,kind in enumerate(kinds):
                if category=='primitives':obj=create_primitive(kind,kind,collection=source)
                elif category=='character':
                    candidates=[a for a in manager.search('inventor') if 'core-inventor' in a['source_file']]
                    if not candidates:candidates=manager.search('inventor')
                    if not candidates:raise ValueError('Missing inventor reference asset; build the existing reference pack first')
                    obj=manager.load(candidates[0]['asset_id'],name='inventor',collection=source)
                    armature=rig_character(obj)
                    for preset in ACTIONS:
                        action=apply(armature,preset);action.asset_data.catalog_id=category_id
                    armature.animation_data.action=None
                    for bone in armature.pose.bones:bone.rotation_euler=(0,0,0)
                    # Put all newly created rig objects in the character source collection.
                    for child in obj.children_recursive:
                        if child.name not in source.objects:source.objects.link(child)
                        for collection in list(child.users_collection):
                            if collection!=source:collection.objects.unlink(child)
                else:
                    recipe=examples()[kind] if category=='examples' else blueprint(category,kind)
                    obj=build(recipe,manager,collection=source)
                    recipe_path=pack/(kind+'.blueprint.json');recipe_path.write_text(json.dumps(recipe,indent=2),encoding='utf-8')
                roots.append(obj)
                obj.asset_mark();obj.asset_data.catalog_id=category_id;obj.asset_data.description='Reusable stylized '+category+' / '+kind
                objects=[obj,*obj.children_recursive]
                diagnostic=validate_objects(objects)
                group_errors+=diagnostic['errors'];group_warnings+=diagnostic['warnings']
                if diagnostic['errors']:continue
                path=pack/(category+'-'+kind+'.glb')
                # Reuse equivalent original Core files when available; keep their originals intact.
                existing=next((a for a in manager.read()['assets'] if Path(a['source_file']).stem=='core-'+kind.replace('_','-')),None) if category=='primitives' else None
                if existing:path=manager.path(existing['source_file'])
                elif not args.resume or not path.exists():export(obj,path)
                assembly_recipe=None
                if category=='character':
                    from codex_blender.models import Object
                    rig=json.loads(obj['rig_recipe']);rig['root']='CharacterRoot'
                    recipe_objects=[Object(name='CharacterRoot',kind='empty',location=(0,0,0)).model_dump(mode='json')]
                    for bone in rig['bones']:
                        group=next(child for child in obj.children_recursive if child.name=='RigParts/'+bone['name'])
                        selectors=[mesh.name for mesh in group.children_recursive if mesh.type=='MESH']
                        bone['objects']=[bone['name']] if selectors else []
                        if selectors:recipe_objects.append(Object(name=bone['name'],kind='model',asset=path.relative_to(root).as_posix(),
                            asset_nodes=selectors,parent='CharacterRoot',location=(0,0,0)).model_dump(mode='json'))
                    assembly_recipe=pack/'inventor-rig.recipe.json'
                    assembly_recipe.write_text(json.dumps({'objects':recipe_objects,'rigs':[rig]},indent=2),encoding='utf-8')
                elif obj.get('blueprint'):
                    from codex_blender.assembly_export import export_recipe
                    assembly_recipe=pack/(category+'-'+kind+'.recipe.json')
                    editable=export_recipe(obj,assembly_recipe,root,manager)
                lo,hi=bounds(objects)
                entry={'asset_id':'universal-'+category+'-'+kind,'name':kind.replace('_',' ').title(),'category':category,
                    'description':'Soft voxel, rounded modular '+kind.replace('_',' '),'tags':[category,kind,'procedural','stylized'],
                    'source_file':path.relative_to(root).as_posix(),'object_name':obj.name,'dimensions':list(hi-lo),
                    'default_material':'matte_plastic','available_parameters':['location','rotation','scale','color','roughness','metallic','transparency'],
                    'attachment_points':json.loads(obj.get('attachment_points','{}')),'pivot':[0,0,0],
                    'animation_support':['transform']+(['skeletal',*ACTIONS] if category=='character' else []),
                    'preview_image':preview.relative_to(root).as_posix(),'version':1,
                    'blend_file':blend.relative_to(root).as_posix()}
                if assembly_recipe:
                    entry['assembly_recipe']=assembly_recipe.relative_to(root).as_posix()
                    entry['rigged']=category=='character'
                    if category!='character':
                        entry['component_assets']=editable['component_assets']
                        entry['movable_parts']=editable['movable_parts']
                        if editable['movable_parts']:entry['animation_support'].append('articulated')
                # Studio reads GLB sidecars. Never overwrite metadata on an existing original model.
                if not existing:
                    metadata={**entry,'source':'procedural','preview':entry['preview_image']}
                    path.with_suffix('.asset.json').write_text(json.dumps(metadata,indent=2),encoding='utf-8')
                entries.append(entry)
                if category=='examples':
                    source.hide_render=False
                    for other in roots:
                        for child in [other,*other.children_recursive]:child.hide_render=other!=obj
                    scene=configure(obj,width=512,height=512);scene.cycles.samples=args.samples
                    scene.render.filepath=str(pack/(kind+'-preview.png'));bpy.ops.render.render(write_still=True)
                    for other in roots:
                        for child in [other,*other.children_recursive]:child.hide_render=False
                print('BUILT',category,kind,flush=True)
        # A separate linked gallery keeps canonical source dimensions and origins intact.
        gallery_roots=[]
        for index,obj in enumerate(roots):
            duplicate=AssetManager.duplicate(obj,linked=True,name='Gallery/'+obj.name)
            for child in [duplicate,*duplicate.children_recursive]:child.hide_render=False
            lo,hi=bounds([duplicate,*duplicate.children_recursive]);extent=max(hi-lo);factor=1.5/max(extent,.01)
            duplicate.scale=[v*factor for v in duplicate.scale]
            duplicate.location=(index%6*2.2,index//6*2.2,0)
            bpy.context.view_layer.update();lo,hi=bounds([duplicate,*duplicate.children_recursive]);duplicate.location.z-=lo.z
            gallery_roots.append(duplicate)
        source.hide_render=True
        gallery_root=bpy.data.objects.new('GalleryRoot',None);gallery.objects.link(gallery_root)
        for obj in gallery_roots:obj.parent=gallery_root
        scene=configure(gallery_root,width=args.resolution,height=max(384,round(args.resolution*.8)))
        scene.cycles.samples=args.samples;scene.render.filepath=str(preview);bpy.ops.render.render(write_still=True)
        for obj in [gallery_root,*gallery_root.children_recursive]:bpy.data.objects.remove(obj,do_unlink=True)
        source.hide_render=False
        source.asset_mark();source.asset_data.catalog_id=category_id
        for mat in bpy.data.materials:
            if mat.get('universal_material'):mat.asset_mark();mat.asset_data.catalog_id=category_id
        bpy.ops.wm.save_as_mainfile(filepath=str(blend))
        for entry in entries:manager.register(entry)
        group_report={'revision':LIBRARY_REVISION,'count':len(roots),'errors':group_errors,'warnings':group_warnings,'blend':str(blend),'preview':str(preview)}
        manifest.write_text(json.dumps(group_report,indent=2),encoding='utf-8')
        report['groups'][category]=group_report;report['errors']+=group_errors;report['warnings']+=group_warnings
        print('CATEGORY READY',category,len(roots),flush=True)
    catalogs_path=pack/'blender_assets.cats.txt'
    old=catalogs_path.read_text(encoding='utf-8').splitlines() if catalogs_path.exists() else []
    catalog_lines={line.split(':',1)[0]:line for line in old+catalogs if ':' in line}
    catalogs_path.write_text('# Blender Asset Catalog Definition File\nVERSION 1\n'+'\n'.join(catalog_lines.values())+'\n',encoding='utf-8')
    # Metadata-only upgrade also runs when --resume reuses completed category files.
    for entry in manager.read()['assets']:
        prefix='universal-'+entry['category']+'-'
        if not entry['asset_id'].startswith(prefix):continue
        blueprint_file=pack/(entry['asset_id'][len(prefix):]+'.blueprint.json')
        if not blueprint_file.is_file():continue
        value=json.loads(blueprint_file.read_text(encoding='utf-8'))
        entry['blueprint_hash']=hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
        entry['blueprint_file']=blueprint_file.relative_to(root).as_posix()
        manager.register(entry)
        source=manager.path(entry['source_file'])
        if source.parent==pack and source.with_suffix('.asset.json').is_file():
            metadata=json.loads(source.with_suffix('.asset.json').read_text(encoding='utf-8'))
            metadata.update(blueprint_hash=entry['blueprint_hash'],blueprint_file=entry['blueprint_file'])
            source.with_suffix('.asset.json').write_text(json.dumps(metadata,indent=2),encoding='utf-8')
    (pack/'validation-report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    manager.sync_existing()
    print('LIBRARY READY',sum(g['count'] for g in report['groups'].values()),'assets; errors:',len(report['errors']),flush=True)
    if report['errors']:raise SystemExit(1)


if __name__=='__main__':main()
