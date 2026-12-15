"""Local, user-supplied Mixamo FBX clips; no scraping or account automation."""
import hashlib
import json
from pathlib import Path
import uuid

from . import config
from .jobs import write_json


# Role contract for the library's two-sided procedural armature.
PROCEDURAL = {'Hips': 'pelvis', 'Spine': 'spine', 'Head': 'head'}
for side, suffix in (('Left', '_L'), ('Right', '_R')):
    for role, bone in (('UpperArm', 'upper_arm'), ('LowerArm', 'forearm'), ('Hand', 'hand'),
                       ('UpperLeg', 'thigh'), ('LowerLeg', 'shin'), ('Foot', 'foot')):
        PROCEDURAL[side + role] = bone + suffix


def rig_profiles(assembly):
    profiles = {}
    for rig, geometry in assembly.get('rig_geometry', {}).items():
        bones = set(assembly.get('rigs', {}).get(rig, [])) & set(geometry)
        if set(PROCEDURAL.values()) <= bones:
            profiles[rig] = {**PROCEDURAL, **({'Neck': 'neck'} if 'neck' in bones else {})}
    return profiles


def review_path(geometry):
    # Cosmetic variants sharing the same joint positions share motion evidence.
    joints = {role: geometry[bone].get('head') for role, bone in PROCEDURAL.items()}
    key = hashlib.sha256(json.dumps(joints, sort_keys=True).encode()).hexdigest()
    return config.DATA/'mixamo-reviews'/(key+'.json')


def motion_review(geometry):
    try:
        value = json.loads(review_path(geometry).read_text(encoding='utf-8'))
        if isinstance(value, dict) and isinstance(value.get('excluded'), dict):
            return value['excluded']
    except (OSError, ValueError):
        pass
    return {}


def planning_context(assemblies):
    profiles = {key: rigs for key, item in assemblies.items() if (rigs := rig_profiles(item))}
    if not profiles:
        return {}
    exclusions = {(key, rig): motion_review(assemblies[key]['rig_geometry'][rig])
                  for key, rigs in profiles.items() for rig in rigs}
    clips = []
    for item in catalog()['clips']:
        if item.get('human_motion') is not True or not item.get('length', 0) > 0:
            continue
        excluded = [pair for pair, blocked in exclusions.items() if item['id'] in blocked]
        if len(excluded) == len(exclusions):
            continue
        clip = {k: item[k] for k in ('id', 'name', 'length')}
        if travels(item):
            clip['locomotion'] = True  # feet travel: pair with match_travel on a moving placement
        if excluded:
            clip['excluded_rigs'] = excluded
        clips.append(clip)
    return {'available_animation_clips': sorted(clips, key=lambda c: (c['name'], c['id'])),
            'humanoid_rigs': profiles} if clips else {}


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
    identity = _store_fbx(stream, filename, name)
    from .unity_sync import sync_once
    sync_once()
    return {'id':identity,'state':'importing','message':'Unity đang nhập FBX và kiểm tra Humanoid Avatar.'}


def import_directory(directory):
    """Reuse identical local FBXs, including earlier uploads, and sync once."""
    source = Path(directory)
    if not source.is_dir():
        raise NotADirectoryError(source)
    folder = config.assets_dir()/'animations/mixamo'
    def digest(path):
        with path.open('rb') as stream:
            return hashlib.file_digest(stream, 'sha256').digest()
    known = {digest(p) for p in folder.glob('*.fbx') if p.with_suffix('.json').is_file()}
    added, reused = [], []
    for path in sorted(source.iterdir()):
        if path.suffix.lower() != '.fbx' or not path.is_file() or path.is_symlink():
            continue
        key = digest(path)
        if key in known:
            reused.append(path.name)
            continue
        with path.open('rb') as stream:
            _store_fbx(stream, path.name, path.stem)
        known.add(key)
        added.append(path.name)
    from .unity_sync import sync_once
    status = sync_once()
    return dict(added=added, reused=reused, enabled=status['enabled'], errors=status.get('errors', []))


def _store_fbx(stream,filename,name):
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
    return identity


STRIDE = .4


def travels(clip):
    """True/False when Unity measured root or stance-foot travel; None for an unmeasured clip.

    Mixamo "in place" cycles have no root speed, so the stance-foot stride decides.
    """
    # Idle shuffles measure up to ~0.25 humanScale/s of stance motion; walks measure ~1.
    if (clip.get('average_speed') or 0) >= .05 or (clip.get('stride_speed') or 0) >= STRIDE:
        return True
    return False if clip.get('stride_speed') is not None else None


def visible_intervals(item, duration):
    visible, start = item.get('visible', True), 0
    for key in sorted(item.get('keyframes', []), key=lambda k: k['time']):
        if key.get('visible') is None or key['visible'] == visible:
            continue
        at = min(duration, key['time'])
        if visible and start < at:
            yield start, at
        visible, start = key['visible'], at
    if visible and start < duration:
        yield start, duration


def idle_uses(shot, objects, duration, clips):
    """Append only unclaimed motion. Planner entries win inclusive boundaries in Unity."""
    from .models import AnimationClipUse
    emotion = (shot.get('direction') or {}).get('emotion', '').strip().casefold().rstrip('.!')
    names = ['breathingidle']
    if emotion in {'happy', 'joyful', 'vui', 'vui vẻ', 'hạnh phúc'}:
        names.insert(0, 'happyidle')
    elif emotion in {'sad', 'sadness', 'buồn', 'buồn bã'}:
        names.insert(0, 'sadidle')
    candidates = sorted((names.index(name), c['id']) for c in clips
                        if c.get('human_motion') is True and c.get('length', 0) > 0
                        and c.get('asset_path') and c.get('clip_name')
                        and (name := ''.join(c.get('name', '').casefold().split())) in names)
    if not candidates:
        return
    planned = shot.get('animation_clips', [])
    props = {u['grip']['prop'] for u in planned if u.get('grip')}
    for item in objects:
        owner = item['name']
        if item['kind'] != 'model' or owner in props:
            continue
        metadata = item.get('assembly_metadata', {})
        profiles = rig_profiles(metadata)
        if not profiles:
            continue
        uses = [u for u in planned if u['object'] == owner]
        # One player and one mapping per placement, including multi-rig assemblies.
        rig = uses[0].get('rig') if uses else next(iter(profiles))
        if rig not in profiles:
            continue
        mapping = uses[0].get('humanoid_bones') if uses else profiles[rig]
        keyed = {t['node'] for t in shot.get('node_tracks', [])
                 if t['object'] == owner and t.get('rig') in (None, rig)}
        if not mapping or keyed.issuperset(mapping.values()):
            continue
        blocked = motion_review(metadata['rig_geometry'][rig])
        clip = next((cid for _, cid in candidates if cid not in blocked), None)
        if not clip:
            continue
        occupied = sorted((u['start'], u['end']) for u in uses)
        for cursor, stop in visible_intervals(item, duration):
            for start, end in [*occupied, (stop, stop)]:
                if cursor < min(start, stop):
                    yield AnimationClipUse(object=owner, rig=rig, humanoid_bones=mapping,
                                           clip=clip, start=cursor, end=min(start, stop),
                                           loop=True, ground_feet=mapping['Hips'] not in keyed).model_dump(mode='json')
                cursor = max(cursor, end)
                if cursor >= stop:
                    break


def validate_uses(uses,objects,duration,*,known=None):
    known={item['id']:item for item in (catalog()['clips'] if known is None else known)}
    lookup={item['name']:item for item in objects}
    ranges={}
    mappings={}
    grips={}
    for use in uses:
        value=use.model_dump(mode='json') if hasattr(use,'model_dump') else use
        owner=lookup.get(value['object']);clip=known.get(value['clip'])
        if not owner or owner.get('kind')!='model':raise ValueError('Clip phải gắn vào model hiện có')
        if not clip or not clip.get('human_motion'):raise ValueError('Chỉ chọn clip Humanoid đã được Unity kiểm tra')
        if value.get('match_travel') and travels(clip) is False:
            raise ValueError('match_travel chỉ dùng cho clip di chuyển (walk/run); clip này đứng yên tại chỗ')
        if value['end']>duration or value['end']<=value['start']:raise ValueError('Clip phải nằm trong thời lượng cảnh')
        for start,end in ranges.setdefault(value['object'],[]):
            if max(start,value['start'])<min(end,value['end']):raise ValueError('Không chồng hai clip trên cùng nhân vật')
        ranges[value['object']].append((value['start'],value['end']))
        metadata=owner.get('assembly_metadata',{})
        geometry=metadata.get('rig_geometry',{})
        mapping=value.get('humanoid_bones',{})
        profile=(value.get('rig'),mapping)
        if mappings.setdefault(value['object'],profile)!=profile:
            raise ValueError('Các clip của một nhân vật phải dùng cùng rig và mapping Humanoid')
        if mapping:
            bones=geometry.get(value.get('rig'),{})
            if len(set(mapping.values()))!=len(mapping) or not set(mapping.values())<=set(bones):
                raise ValueError('Humanoid mapping phải dùng xương thực sự có trong rig')
            if not PROCEDURAL.keys()<=mapping.keys():raise ValueError('Humanoid mapping chưa đủ các khớp bắt buộc')
        elif geometry:
            raise ValueError('Rig procedural cần mapping Humanoid rõ ràng trước khi dùng Mixamo')
        if grip := value.get('grip'):
            prop = lookup.get(grip['prop'])
            if not prop or prop is owner or prop.get('kind') != 'model' or prop.get('parent'):
                raise ValueError('Đạo cụ phải là một model độc lập trong cảnh')
            hand = geometry.get(value.get('rig'), {}).get(mapping.get(grip['hand']), {})
            if not all(len(hand.get(k, [])) == 3 for k in ('head', 'tail')):
                raise ValueError('Thiếu hình học bàn tay để gắn đạo cụ')
            intervals = grips.setdefault(grip['prop'], [])
            if any(max(a, value['start']) < min(b, value['end']) for a,b in intervals):
                raise ValueError('Không gắn cùng đạo cụ vào hai bàn tay đồng thời')
            intervals.append((value['start'], value['end']))
    if grips.keys() & ranges.keys():
        raise ValueError('Không thể dùng nhân vật đang phát clip làm đạo cụ')
    return known
