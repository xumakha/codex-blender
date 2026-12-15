"""Persistent registry and lazy Blender loading for reusable library assets."""
import hashlib
import json
from pathlib import Path
import threading
import unicodedata
import math
import os
import time
from contextlib import contextmanager

LOCK=threading.RLock()
FIELDS=('asset_id','name','category','description','tags','source_file','object_name','dimensions',
        'default_material','available_parameters','attachment_points','pivot','animation_support','preview_image','version')


@contextmanager
def registry_transaction(path):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.with_suffix('.lock').open('a+b') as stream:
        if stream.tell()==0:stream.write(b'\0');stream.flush()
        deadline=time.monotonic()+15
        while True:
            try:
                stream.seek(0)
                if os.name=='nt':
                    import msvcrt
                    msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic()>=deadline:raise TimeoutError('Asset registry is busy')
                time.sleep(.05)
        try:yield
        finally:
            stream.seek(0)
            if os.name=='nt':msvcrt.locking(stream.fileno(),msvcrt.LK_UNLCK,1)
            else:fcntl.flock(stream.fileno(),fcntl.LOCK_UN)


def normalized(text):
    text=unicodedata.normalize('NFKD',str(text).casefold().replace('đ','d'))
    return ''.join(c for c in text if not unicodedata.combining(c))


class AssetManager:
    def __init__(self,root=None):
        from .config import assets_dir
        self.root=Path(root or assets_dir()).resolve()
        self.registry=self.root/'asset_registry.json'

    def read(self):
        if not self.registry.exists():return {'version':1,'assets':[]}
        value=json.loads(self.registry.read_text(encoding='utf-8'))
        if len({a['asset_id'] for a in value['assets']})!=len(value['assets']):raise ValueError('Duplicate asset ID')
        return value

    def path(self,relative):
        path=(self.root/relative).resolve()
        if not path.is_relative_to(self.root):raise ValueError('Asset path escapes library')
        return path

    def register(self,entry):
        from .jobs import write_json
        missing=set(FIELDS)-set(entry)
        if missing:raise ValueError('Missing registry metadata: '+', '.join(sorted(missing)))
        if not isinstance(entry['asset_id'],str) or not entry['asset_id']:raise ValueError('Invalid asset ID')
        if len(entry['dimensions'])!=3 or not all(math.isfinite(v) and v>0 for v in entry['dimensions']):raise ValueError('Invalid asset dimensions')
        if not self.path(entry['source_file']).is_file():raise ValueError('Missing source asset')
        with LOCK,registry_transaction(self.registry):
            document=self.read();assets=document['assets']
            existing=next((a for a in assets if a['asset_id']==entry['asset_id']),None)
            if existing and existing['source_file']!=entry['source_file']:raise ValueError('Duplicate asset ID with different source')
            if existing:assets[assets.index(existing)]=entry
            else:assets.append(entry)
            self.root.mkdir(parents=True,exist_ok=True);write_json(self.registry,document)
        return entry

    def search(self,name='',*,tags=None,category=None):
        query=normalized(name).split();required={normalized(t) for t in tags or []}
        scored=[]
        for entry in self.read()['assets']:
            if entry.get('superseded_by'):continue
            if category and normalized(entry['category'])!=normalized(category):continue
            if required and not required<={normalized(t) for t in entry['tags']}:continue
            text=normalized(' '.join([entry['name'],entry['description'],*entry['tags']]))
            score=sum(word in text for word in query)
            if query and score!=len(query):continue
            scored.append((normalized(entry['name'])==normalized(name),score,entry))
        return [e for _,_,e in sorted(scored,key=lambda item:item[:2],reverse=True)]

    def get(self,asset_id):
        entry=next((a for a in self.read()['assets'] if a['asset_id']==asset_id),None)
        if entry is None:raise ValueError('Unknown asset ID '+asset_id)
        return entry

    def sync_existing(self):
        with LOCK,registry_transaction(self.registry):
            return self._sync_existing()

    def _sync_existing(self):
        from .library import catalog
        from .jobs import write_json
        entries={a['asset_id']:a for a in self.read()['assets']}
        for item in catalog(self.root):
            if item['kind']!='model':continue
            path=self.path(item['path']);sidecar=path.with_suffix('.asset.json')
            try:meta=json.loads(sidecar.read_text(encoding='utf-8'))
            except (ValueError,OSError):meta={}
            entry={'asset_id':meta.get('asset_id') or 'model-'+hashlib.sha256(item['path'].encode()).hexdigest()[:20],
                'name':item['name'],'category':meta.get('category') or item.get('category') or 'Imported','description':item['description'],
                'tags':item['tags'],'source_file':item['path'],'object_name':meta.get('object_name',path.stem),
                'dimensions':meta.get('dimensions',[1,1,1]),'default_material':meta.get('default_material','original'),
                'available_parameters':meta.get('available_parameters',['location','rotation','scale','recolor']),
                'attachment_points':meta.get('attachment_points',{}),'pivot':meta.get('pivot',[0,0,0]),
                'animation_support':meta.get('animation_support',['transform']),
                'preview_image':item['preview'],'version':meta.get('version',1)}
            for key in ('assembly_recipe','reuse_key','reuse_sources','component_assets','rigged',
                        'preview_images','role','style','standard_set','validated_glb_sha256'):
                if meta.get(key):entry[key]=meta[key]
            previous=entries.get(entry['asset_id'])
            if previous and previous['source_file']!=entry['source_file']:raise ValueError('Duplicate asset ID with different source')
            if previous and previous.get('superseded_by'):continue  # Original sidecars stay immutable.
            entries[entry['asset_id']]={**(previous or {}),**entry}
        with LOCK:
            document={'version':1,'assets':list(entries.values())}
            self.root.mkdir(parents=True,exist_ok=True);write_json(self.registry,document)
        return document

    def detect_duplicates(self):
        groups={}
        for entry in self.read()['assets']:
            path=self.path(entry['source_file'])
            if path.is_file():groups.setdefault(hashlib.sha256(path.read_bytes()).hexdigest(),[]).append(entry['asset_id'])
        return [ids for ids in groups.values() if len(ids)>1]

    def load(self,asset_id,*,name=None,collection=None):
        import bpy
        entry=self.get(asset_id);path=self.path(entry['source_file'])
        before=set(bpy.data.objects)
        if path.suffix.lower()=='.blend':
            with bpy.data.libraries.load(str(path),link=False) as (source,target):
                target.objects=[entry['object_name']]+[n for n in source.objects if n.startswith(entry['object_name']+'/')]
            objects=[o for o in target.objects if o]
            for obj in objects:
                if not obj.users_collection:(collection or bpy.context.collection).objects.link(obj)
        elif path.suffix.lower()=='.glb':
            from .blender_instances import import_gltf
            objects=list(import_gltf(path,collection))
        else:raise ValueError('Unsupported asset source')
        root=bpy.data.objects.new(name or entry['name'],None);(collection or bpy.context.collection).objects.link(root)
        for obj in objects:
            if obj.parent is None:obj.parent=root
        root['asset_id']=asset_id
        return root

    @staticmethod
    def duplicate(obj,*,linked=True,name=None,collection=None):
        from .blender_instances import clone_objects
        copies=clone_objects([obj,*obj.children_recursive],collection,linked=linked)
        if name:copies[obj].name=name
        return copies[obj]

    instantiate=duplicate

    @staticmethod
    def apply_material(obj,material='matte_plastic',**overrides):
        from .material_library import get_material
        mat=get_material(material,**overrides)
        for child in [obj,*obj.children_recursive]:
            if child.type!='MESH':continue
            if not child.data.materials:child.data.materials.append(mat)
            for slot in child.material_slots:slot.link='OBJECT';slot.material=mat
        return mat

    @staticmethod
    def resize(obj,dimensions):
        import bpy
        from mathutils import Vector
        bpy.context.view_layer.update()
        inv=obj.matrix_world.inverted()
        points=[inv@child.matrix_world@Vector(c) for child in [obj,*obj.children_recursive] if child.type=='MESH' for c in child.bound_box]
        if not points:raise ValueError('No mesh bounds')
        current=[max(p[i] for p in points)-min(p[i] for p in points) for i in range(3)]
        if min(*dimensions,*current)<=0:raise ValueError('Invalid resize dimensions')
        obj.scale=[dimensions[i]/current[i] for i in range(3)]
        return obj
