"""Local, user-supplied Mixamo FBX clips; no scraping or account automation."""
import json
from pathlib import Path
import uuid

from . import config
from .jobs import write_json


def catalog():
    try:
        from .unity_backend import project_directory
        project=project_directory()
        path=project/'FrameStudioJobs/animation-catalog.json'
        data=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {'clips':[]}
        return {'enabled':True,'ready':path.is_file(),'clips':data.get('clips',[]),
                'message':'Nhập FBX tải từ Mixamo để thêm chuyển động.' if not data.get('clips') else ''}
    except (OSError,ValueError,KeyError):
        return {'enabled':True,'ready':False,'clips':[],'message':'Mở project Unity đã liên kết để nhập clip Mixamo.'}


def import_fbx(stream,filename,name=''):
    if Path(filename).suffix.lower()!='.fbx':raise ValueError('Chọn file FBX tải từ Mixamo')
    header=stream.read(4096);stream.seek(0)
    if not header.startswith(b'Kaydara FBX Binary') and b'FBXHeaderExtension' not in header:
        raise ValueError('File chưa có định dạng FBX hợp lệ')
    folder=config.assets_dir()/'animations/mixamo';folder.mkdir(parents=True,exist_ok=True)
    identity=uuid.uuid4().hex;target=folder/(identity+'.fbx');size=0
    try:
        with target.open('xb') as output:
            while chunk:=stream.read(1024*1024):
                size+=len(chunk)
                if size>200*1024*1024:raise ValueError('FBX vượt giới hạn 200 MB')
                output.write(chunk)
        write_json(target.with_suffix('.json'),{'name':str(name or Path(filename).stem)[:120],
            'source':'mixamo','filename':Path(filename).name[:200]})
    except Exception:
        target.unlink(missing_ok=True);raise
    from .unity_sync import sync_once
    sync_once()
    return {'id':identity,'state':'importing','message':'Unity đang nhập FBX và kiểm tra Humanoid Avatar.'}


def validate_uses(uses,objects,duration,*,known=None):
    known={item['id']:item for item in (catalog()['clips'] if known is None else known)}
    lookup={item['name']:item for item in objects}
    ranges={}
    for use in uses:
        value=use.model_dump(mode='json') if hasattr(use,'model_dump') else use
        owner=lookup.get(value['object']);clip=known.get(value['clip'])
        if not owner or owner.get('kind')!='model':raise ValueError('Clip phải gắn vào model hiện có')
        if not clip or not clip.get('human_motion'):raise ValueError('Chỉ chọn clip Humanoid đã được Unity kiểm tra')
        if value['end']>duration or value['end']<=value['start']:raise ValueError('Clip phải nằm trong thời lượng cảnh')
        for start,end in ranges.setdefault(value['object'],[]):
            if max(start,value['start'])<min(end,value['end']):raise ValueError('Không chồng hai clip trên cùng nhân vật')
        ranges[value['object']].append((value['start'],value['end']))
        metadata=owner.get('assembly_metadata',{})
        geometry=metadata.get('rig_geometry',{})
        mapping=value.get('humanoid_bones',{})
        if mapping:
            bones=geometry.get(value.get('rig'),{})
            if len(set(mapping.values()))!=len(mapping) or not set(mapping.values())<=set(bones):
                raise ValueError('Humanoid mapping phải dùng xương thực sự có trong rig')
            required={'Hips','Spine','Head','LeftUpperArm','LeftLowerArm','LeftHand',
                      'RightUpperArm','RightLowerArm','RightHand','LeftUpperLeg','LeftLowerLeg','LeftFoot',
                      'RightUpperLeg','RightLowerLeg','RightFoot'}
            if not required<=set(mapping):raise ValueError('Humanoid mapping chưa đủ các khớp bắt buộc')
        elif geometry:
            raise ValueError('Rig procedural cần mapping Humanoid rõ ràng trước khi dùng Mixamo')
    return known
