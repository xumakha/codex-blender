"""Compose JSON or a description (Codex only for unknown descriptions), validate, save and register."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent.parent))
import bpy
from codex_blender.asset_manager import AssetManager
from codex_blender.object_builder import build
from codex_blender.asset_validation import validate_objects
from codex_blender.scene_builder import configure,bounds
from scripts.build_procedural_library import export


def main():
    parser=argparse.ArgumentParser();parser.add_argument('input',help='Blueprint JSON path or description')
    parser.add_argument('--root');parser.add_argument('--resolution',type=int,default=512)
    args=parser.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else None)
    manager=AssetManager(args.root)
    try:path=Path(args.input);is_file=path.is_file()
    except OSError:is_file=False
    value=json.loads(path.read_text(encoding='utf-8')) if is_file else args.input
    blueprint_hash=hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
    digest=blueprint_hash[:20]
    existing=next((a for a in manager.read()['assets'] if a['asset_id']=='composed-'+digest or a.get('blueprint_hash')==blueprint_hash),None)
    if existing:
        print(json.dumps(existing,indent=2));return
    folder=manager.root/'composed'/digest;folder.mkdir(parents=True,exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    root=build(value,manager);result=validate_objects([root,*root.children_recursive])
    if result['errors']:raise ValueError(result['errors'])
    scene=configure(root,width=args.resolution,height=args.resolution);scene.render.filepath=str(folder/'preview.png')
    bpy.ops.render.render(write_still=True)
    root.asset_mark();bpy.ops.wm.save_as_mainfile(filepath=str(folder/'asset.blend'));export(root,folder/'asset.glb')
    lo,hi=bounds([root,*root.children_recursive])
    editable=None
    if root.get('blueprint'):
        from codex_blender.assembly_export import export_recipe
        editable=export_recipe(root,folder/'assembly.recipe.json',manager.root,manager)
    entry={'asset_id':'composed-'+digest,'name':root.name,'category':'composed','description':args.input[:1000],
        'tags':['procedural','composed'],'source_file':(folder/'asset.glb').relative_to(manager.root).as_posix(),
        'object_name':root.name,'dimensions':list(hi-lo),'default_material':'original',
        'available_parameters':['location','rotation','scale','recolor'],'attachment_points':json.loads(root.get('attachment_points','{}')),
        'pivot':[0,0,0],'animation_support':['transform'],'preview_image':(folder/'preview.png').relative_to(manager.root).as_posix(),'version':1}
    entry['blueprint_hash']=blueprint_hash
    if isinstance(value,dict):
        blueprint_path=folder/'blueprint.json';blueprint_path.write_text(json.dumps(value,indent=2),encoding='utf-8')
        entry['blueprint_file']=blueprint_path.relative_to(manager.root).as_posix()
    if editable:
        entry.update(assembly_recipe=(folder/'assembly.recipe.json').relative_to(manager.root).as_posix(),
                     movable_parts=editable['movable_parts'],component_assets=editable['component_assets'])
        if editable['movable_parts']:entry['animation_support'].append('articulated')
    (folder/'asset.asset.json').write_text(json.dumps({**entry,'preview':entry['preview_image'],'source':'procedural'},indent=2),encoding='utf-8')
    manager.register(entry);print(json.dumps(entry,indent=2))


if __name__=='__main__':main()
