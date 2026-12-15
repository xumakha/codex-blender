"""Optional texture variants: failures preserve and return the original prepared assets."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from . import config, gemini
from .jobs import write_json
from .process_control import ProcessPaused


def _worker(options,work):
    request=Path(work)/('texture-'+options['action']+'.json');write_json(request,options)
    with (Path(work)/'texture-worker.log').open('a',encoding='utf-8') as log:
        subprocess.run(config.blender_command()+[str(config.ROOT/'codex_blender/texture_worker.py'),'--',str(request)],
            cwd=config.ROOT,stdout=log,stderr=log,check=True,timeout=180,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)


def enhance(catalog,root,work,*,enabled=False,checkpoint=None):
    if not enabled:return catalog
    try:
        return _enhance(catalog,root,work,enabled=True,checkpoint=checkpoint)
    except ProcessPaused:
        raise
    except Exception:
        # An optional helper must never become a requirement of ordinary video
        # creation, including corrupt helper configuration or unavailable tools.
        try:write_json(Path(work)/'gemini-textures.json',{'optional':True,'state':'fallback',
            'reason':'Không dùng được hỗ trợ Gemini; tiếp tục với asset và vật liệu gốc.'})
        except OSError:pass
        return catalog


def _enhance(catalog,root,work,*,enabled=False,checkpoint=None):
    # This return precedes credentials, provider/network and Blender access.
    if not enabled:return catalog
    options=gemini.settings()
    if not options['enabled'] or not gemini.key():return catalog
    from .unity_assets import _run_bakes,_read_document,validate_node_metadata,validate_export_attributes
    root,work=Path(root).resolve(),Path(work);work.mkdir(parents=True,exist_ok=True)
    result={key:dict(value) for key,value in catalog.items()};report=[]
    for identity,item in result.items():
        if not gemini.settings()['enabled']:break
        if checkpoint:checkpoint()
        original=config.asset_path(item['asset'],root)
        digest=hashlib.sha256(json.dumps({'version':1,'source':hashlib.sha256(original.read_bytes()).hexdigest(),
            'options':options,'model':gemini.MODEL},sort_keys=True).encode()).hexdigest()[:24]
        folder=root/'generated/unity-prepared'/digest
        state=folder/'texture-status.json'
        try:
            if state.exists():
                saved=json.loads(state.read_text(encoding='utf-8'))
                credential=config.DATA/'gemini-credentials.json'
                revision=credential.stat().st_mtime_ns if credential.is_file() else 0
                if (saved.get('state')=='fallback' and saved.get('retry_at',0)>time.time()
                        and saved.get('credential_revision')==revision):
                    report.append({'id':identity,**saved});continue
            folder.mkdir(parents=True,exist_ok=True)
            target=folder/'assembly.glb'
            if not target.is_file() or not (folder/'assembly.unity.json').is_file():
                source=folder/'source/assembly.glb'
                if not source.with_suffix('.blend').is_file():
                    recipe=json.loads(original.with_name('assembly.json').read_text(encoding='utf-8'))
                    _run_bakes([{**recipe,'name':item['name'],'output':str(source),'save_blend':True,
                        'calibration':str(folder/'source/calibration.glb')}],root,folder)
                if not (folder/'uv-source.blend').is_file():
                    _worker({'action':'prepare','folder':str(folder),'blend':str(source.with_suffix('.blend'))},folder)
                if checkpoint:checkpoint()
                if not (folder/'texture.png').is_file():
                    gemini.texture(folder/'base-color.png',folder/'uv-guide.png',item['name'],folder/'texture.png',options)
                if checkpoint:checkpoint()
                _worker({'action':'apply','folder':str(folder),'library':str(root),
                    'metadata':str(source.with_suffix('.unity.json')),'recipe':str(source.with_name('assembly.json'))},folder)
            config.validate_glb(target)
            metadata=json.loads(target.with_suffix('.unity.json').read_text(encoding='utf-8'))
            document=_read_document(target)
            validate_export_attributes(document)
            validate_node_metadata(document,metadata)
            recipe=json.loads(target.with_name('assembly.json').read_text(encoding='utf-8'))
            for obj in recipe['objects']:
                if obj.get('asset'):config.validate_glb(config.asset_path(obj['asset'],root))
            item.update(metadata,asset=target.relative_to(root).as_posix(),texture_provenance=json.loads((folder/'texture.json').read_text(encoding='utf-8')))
            write_json(state,{'state':'completed','source':original.relative_to(root).as_posix()})
            report.append({'id':identity,'state':'completed','asset':item['asset']})
        except ProcessPaused:
            raise
        except (gemini.GeminiUnavailable,OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
            # No secret/provider body is written. Pauses/deletion are different
            # exceptions and deliberately propagate to the normal checkpoint flow.
            detail=str(exc) if isinstance(exc,gemini.GeminiUnavailable) else 'Chưa hoàn tất UV/texture; dùng asset và vật liệu gốc.'
            credential=config.DATA/'gemini-credentials.json'
            record={'state':'fallback','reason':detail,'source':original.relative_to(root).as_posix(),
                    'retry_at':time.time()+300,'credential_revision':credential.stat().st_mtime_ns if credential.is_file() else 0}
            write_json(state,record);report.append({'id':identity,**record})
            if isinstance(exc,gemini.GeminiUnavailable):break
    write_json(work/'gemini-textures.json',{'optional':True,'assets':report})
    write_json(work/'unity-asset-catalog.json',result)
    return result
