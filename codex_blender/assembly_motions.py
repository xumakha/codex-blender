"""Compile reusable assembly actions to ordinary local keyframes, without Blender."""
from copy import deepcopy
import math


def _dot(a,b):return sum(x*y for x,y in zip(a,b))
def _cross(a,b):return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def _apply(matrix,vector):return [_dot(row,vector) for row in matrix]
def _multiply(a,b):return [[sum(a[i][k]*b[k][j] for k in range(3)) for j in range(3)] for i in range(3)]


def _inverse_apply(matrix,vector):
    a,b,c=zip(*matrix)
    det=_dot(a,_cross(b,c))
    if abs(det)<1e-12:raise ValueError('Assembly motion requires nonsingular positive scales')
    return [_dot(vector,v)/det for v in (_cross(b,c),_cross(c,a),_cross(a,b))]


def _rotation_scale(obj):
    x,y,z=[math.radians(v) for v in obj.get('rotation',(0,0,0))]
    cx,sx,cy,sy,cz,sz=math.cos(x),math.sin(x),math.cos(y),math.sin(y),math.cos(z),math.sin(z)
    matrix=[[cz*cy,cz*sy*sx-sz*cx,cz*sy*cx+sz*sx],
            [sz*cy,sz*sy*sx+cz*cx,sz*sy*cx-cz*sx],[-sy,cy*sx,cy*cx]]
    scale=obj.get('scale',(1,1,1))
    if min(scale)<=0:raise ValueError('Assembly motion requires positive scales')
    return [[v*scale[j] for j,v in enumerate(row)] for row in matrix]


def compile_motions(objects,motions,rigs=()):
    """Only component roots move; descendants retain their original local pivots."""
    result=deepcopy(objects)
    lookup={obj['name']:obj for obj in result}
    if len(lookup)!=len(result):raise ValueError('Assembly object names must be unique')
    rest={name:deepcopy(obj) for name,obj in lookup.items()}
    children={}
    for obj in result:
        parent=obj.get('parent')
        if parent is not None and parent not in lookup:raise ValueError('Assembly parent does not exist')
        children.setdefault(parent,[]).append(obj['name'])
    def subtree(name,chain=()):
        if name in chain:raise ValueError('Assembly hierarchy contains a cycle')
        return {name}.union(*(subtree(child,(*chain,name)) for child in children.get(name,[])))
    for name in lookup:subtree(name)
    for motion in motions:
        root=motion['root']
        if root not in lookup or lookup[root]['kind']!='empty':
            raise ValueError('Assembly motion root must name an existing empty component group')
        _rotation_scale(rest[root])
        members=subtree(root)-{root}
        parts=motion.get('parts') or children.get(root,[])
        if len(parts)<2 or len(parts)!=len(set(parts)):
            raise ValueError('Assembly motion needs at least two distinct component roots')
        if not set(parts)<=members:raise ValueError('Assembly parts must belong to the declared root')
        for part in parts:
            if (subtree(part)-{part}) & set(parts):raise ValueError('Do not select both a component and its descendant')
            for rig in rigs:
                bound={name for bone in rig['bones'] for name in [*bone['objects'],*bone.get('attachments',[])]}
                if bound & subtree(part) and rig['root'] not in subtree(part):
                    raise ValueError('Move the complete rig group, not a bone-bound component')
        start,end=motion['start'],motion['end']
        if end<=start:raise ValueError('Assembly motion end must follow start')
        identity=[[1,0,0],[0,1,0],[0,0,1]]
        matrices={root:identity};positions={root:[0,0,0]}
        def transform(name):
            if name not in matrices:
                obj=rest[name];parent=obj.get('parent')
                if parent not in members|{root}:raise ValueError('Component is outside assembly')
                transform(parent)
                matrices[name]=_multiply(matrices[parent],_rotation_scale(obj))
                positions[name]=[a+b for a,b in zip(positions[parent],_apply(matrices[parent],obj['location']))]
            return matrices[name],positions[name]
        for part in parts:transform(part)
        center=[sum(positions[p][i] for p in parts)/len(parts) for i in range(3)]
        axis=motion.get('axis',(0,0,1));length=math.sqrt(_dot(axis,axis))
        if length<1e-8:raise ValueError('Assembly axis must be nonzero')
        axis=[v/length for v in axis]
        for index,part in enumerate(parts):
            obj=lookup[part];parent=obj['parent']
            ancestor=parent
            while ancestor!=root:
                if any(k.get(prop) is not None for k in rest[ancestor].get('keyframes',[]) for prop in ('location','rotation','scale')):
                    raise ValueError('Use a static component parent for an assembly motion')
                ancestor=rest[ancestor]['parent']
            if motion.get('layout','radial')=='axis':
                offset=[v*motion['distance']*(index-(len(parts)-1)/2) for v in axis]
            else:
                delta=[a-b for a,b in zip(positions[part],center)]
                length=math.sqrt(_dot(delta,delta))
                if length<1e-8:
                    angle=math.tau*index/len(parts);delta=[math.cos(angle),math.sin(angle),0];length=1
                offset=[v*motion['distance']/length for v in delta]
            offset=_inverse_apply(matrices[parent],offset)
            base=rest[part]['location']
            separated=[a+b for a,b in zip(base,offset)]
            before,after=(base,separated) if motion['mode']=='explode' else (separated,base)
            delay=(end-start)*motion.get('stagger',0)*index/max(1,len(parts)-1)
            finish=min(end,start+delay+(end-start)*(1-motion.get('stagger',0)))
            keys=obj.setdefault('keyframes',[])
            if not any(k.get('location') is not None and k['time']<start for k in keys):
                obj['location']=list(before)
            proposed={start:before,start+delay:before,finish:after}
            for key in keys:
                if key.get('location') is not None and start<=key['time']<=finish:
                    expected=proposed.get(key['time'])
                    if expected is None or any(abs(a-b)>1e-7 for a,b in zip(expected,key['location'])):
                        raise ValueError('Assembly motion overlaps an existing location animation')
            for time,value in proposed.items():
                key=next((k for k in keys if k['time']==time),None)
                if key is None:key={'time':time};keys.append(key)
                key['location']=list(value)
            obj['keyframes']=sorted(keys,key=lambda k:k['time'])
    return result
