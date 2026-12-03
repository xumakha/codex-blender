"""Geometry, hierarchy, paths and registry diagnostics; overlap candidates are warnings."""
import math


def validate_objects(objects,*,require_animation=False,check_intersections=True,precise_intersections=False,
                     allow_planar=False):
    import bpy
    from mathutils import Vector
    errors=[];warnings=[];bounds=[];intersections=[]
    objects=list(objects);names={o.name for o in objects}
    bpy.context.view_layer.update()
    for obj in objects:
        if not all(math.isfinite(v) and v>0 for v in obj.scale):errors.append(obj.name+': invalid scale')
        seen={obj.name};parent=obj.parent
        while parent:
            if parent.name in seen:errors.append(obj.name+': parent cycle');break
            seen.add(parent.name);parent=parent.parent
        if obj.parent and obj.parent.name not in names:warnings.append(obj.name+': parent outside validation group')
        if not all(math.isfinite(v) for v in obj.location):errors.append(obj.name+': invalid origin')
        if obj.type!='MESH':continue
        if not obj.data.vertices or not obj.data.polygons:errors.append(obj.name+': empty mesh')
        if any(not all(math.isfinite(v) for v in vertex.co) for vertex in obj.data.vertices):errors.append(obj.name+': invalid vertex')
        if any(len(set(face.vertices))<3 for face in obj.data.polygons):errors.append(obj.name+': degenerate polygon')
        if not obj.material_slots or any(not s.material for s in obj.material_slots):errors.append(obj.name+': missing material')
        for slot in obj.material_slots:
            if not slot.material or not slot.material.use_nodes:continue
            for node in slot.material.node_tree.nodes:
                if node.type=='TEX_IMAGE' and (not node.image or not node.image.packed_file and not __import__('pathlib').Path(bpy.path.abspath(node.image.filepath)).is_file()):errors.append(obj.name+': missing texture')
        points=[obj.matrix_world@Vector(c) for c in obj.bound_box]
        lo=[min(p[i] for p in points) for i in range(3)];hi=[max(p[i] for p in points) for i in range(3)]
        sizes=[b-a for a,b in zip(lo,hi)]
        if min(sizes)<=0:
            planar=(sum(size>0 for size in sizes)==2
                    and any(math.isfinite(face.area) and face.area>0 for face in obj.data.polygons))
            if allow_planar and planar:
                warnings.append(obj.name+': planar surface (zero thickness)')
            else:
                errors.append(obj.name+': zero volume bounds')
        bounds.append((obj,lo,hi))
    if require_animation and not any(o.animation_data and o.animation_data.action for o in objects):errors.append('Missing animation')
    if check_intersections:
        trees={}
        def moving(obj):
            while obj:
                if obj.get('movable'):return True
                obj=obj.parent
            return False
        def tree(obj):
            from mathutils.bvhtree import BVHTree
            if obj not in trees:
                evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=evaluated.to_mesh()
                try:
                    vertices=[evaluated.matrix_world@vertex.co for vertex in mesh.vertices]
                    faces=[tuple(face.vertices) for face in mesh.polygons]
                    trees[obj]=(BVHTree.FromPolygons(vertices,faces,epsilon=1e-6),vertices)
                finally:evaluated.to_mesh_clear()
            return trees[obj]
        def inside(bvh,point):
            direction=Vector((.932,.281,.227)).normalized();origin=point.copy();hits=0
            for _ in range(256):
                location,_,_,_=bvh.ray_cast(origin,direction)
                if location is None:return hits%2==1
                hits+=1;origin=location+direction*1e-5
            return False
        for i,(a,lo,hi) in enumerate(bounds):
            for b,blo,bhi in bounds[i+1:]:
                if not (moving(a) or moving(b)):continue
                if a.get('allow_intersection') or b.get('allow_intersection'):continue
                if all(min(hi[k],bhi[k])-max(lo[k],blo[k])>1e-4 for k in range(3)):
                    kind='bounds_overlap'
                    if precise_intersections:
                        ta,va=tree(a);tb,vb=tree(b)
                        if ta.overlap(tb):kind='surface_intersection'
                        elif any(inside(tb,p) for p in va[::max(1,len(va)//8)]) or any(inside(ta,p) for p in vb[::max(1,len(vb)//8)]):kind='contained_geometry'
                        else:continue
                    intersections.append({'a':a.name,'b':b.name,'kind':kind})
                    warnings.append(f'Check moving-part clearance: {a.name} / {b.name} ({kind})')
    return {'errors':errors,'warnings':warnings,'intersections':intersections,'objects':len(objects),'meshes':len(bounds)}


def validate_registry(manager):
    errors=[];ids=set()
    try:entries=manager.read()['assets']
    except ValueError as exc:return {'errors':[str(exc)],'warnings':[]}
    for entry in entries:
        if entry['asset_id'] in ids:errors.append('Duplicate asset ID '+entry['asset_id'])
        ids.add(entry['asset_id'])
        for key in ('source_file','preview_image','assembly_recipe','blueprint_file'):
            if entry.get(key):
                try:
                    if not manager.path(entry[key]).is_file():errors.append(entry['asset_id']+': missing '+key)
                except ValueError as exc:errors.append(str(exc))
        if len(entry['dimensions'])!=3 or min(entry['dimensions'])<=0:errors.append(entry['asset_id']+': invalid dimensions')
    return {'errors':errors,'warnings':['Duplicate source contents: '+', '.join(ids) for ids in manager.detect_duplicates()],'assets':len(entries)}
