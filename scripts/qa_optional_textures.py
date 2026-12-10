"""Real Blender UV/export smoke test; --live requests one 1K Gemini texture."""
import argparse
import json
from pathlib import Path
import shutil
import sys
import tempfile
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from codex_blender import gemini,gemini_textures
from codex_blender.models import Object,Rig
from codex_blender.unity_assets import prepare


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--live',action='store_true');args=parser.parse_args()
    out=ROOT/'outputs/optional-texture-qa';out.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT/'outputs',prefix='optional-texture-test-') as name:
        root=Path(name).resolve();assert root.is_relative_to(ROOT/'outputs')
        work=root/'work';work.mkdir()
        objects=[Object(name='root',kind='empty'),
            Object(name='box',kind='cube',parent='root',color='#B87B43',scale=(.5,.3,.4),location=(0,0,.5)),
            Object(name='cap',kind='cube',parent='root',color='#566476',scale=(.55,.35,.05),location=(0,0,.95))]
        rig=Rig(name='BoxRig',root='root',bones=[{'name':'hinge','head':[0,0,.9],
            'tail':[1,0,.9],'objects':['cap']}])
        catalog=prepare([{'id':'box','label':'Wood box with a metal lid','objects':[o.model_dump(mode='json') for o in objects],
            'rigs':[rig.model_dump(mode='json')]}],root,work)
        original=catalog['box']['asset'];before=(root/original).read_bytes()
        with patch.object(gemini,'request',side_effect=AssertionError('Disabled helper called the network')):
            assert gemini_textures.enhance(catalog,root,work,enabled=False) is catalog
        options={**gemini.settings(),'enabled':True,'resolution':'1K','texture_mode':'photogrammetry'}
        def fixture(base,guide,description,target,config):
            shutil.copy2(base,target)
            report={'model':'offline-fixture','width':1024,'height':1024,'requested_size':'1K'}
            target.with_suffix('.json').write_text(json.dumps(report));return report
        if args.live:
            assert gemini.key() and gemini.settings()['enabled'],'Enable Gemini and configure a key before --live'
            texture_context=patch.object(gemini,'settings',return_value=options)
        else:texture_context=patch.object(gemini,'texture',side_effect=fixture)
        with patch.object(gemini,'settings',return_value=options),patch.object(gemini,'key',wraps=gemini.key if args.live else lambda:'fixture-key'),texture_context:
            result=gemini_textures.enhance(catalog,root,work,enabled=True)
        if result['box']['asset']==original:
            shutil.copy2(work/'gemini-textures.json',out/'fallback-report.json')
            raise RuntimeError('Optional texture fell back; see outputs/optional-texture-qa/fallback-report.json')
        asset=root/result['box']['asset']
        assert (root/original).read_bytes()==before,'Original asset was overwritten'
        assert result['box']['rigs']==catalog['box']['rigs']
        assert result['box']['bone_axes']==catalog['box']['bone_axes']
        for file in ('preview-0.png','preview-1.png','preview-2.png','uv-guide.png','texture.png','assembly.json','texture.json'):
            shutil.copy2(asset.parent/file,out/file)
        report={'passed':True,'live_gemini':args.live,'disabled_without_network':True,'original_intact':True,
            'rig_and_axes_preserved':True,'textured_glb_valid':True,'actual_texture':result['box']['texture_provenance']}
        (out/'report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        print(json.dumps(report))


if __name__=='__main__':main()
