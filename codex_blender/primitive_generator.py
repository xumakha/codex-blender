"""Parametric stylized primitives, with shared canonical meshes and local transforms."""
import hashlib
import json
import math

KINDS=('cube','rounded_cube','rectangular_block','horizontal_beam','vertical_beam','thin_plate',
       'thick_plate','slab','cylinder','hollow_cylinder','cone','truncated_cone','sphere','hemisphere',
       'capsule','torus','ring','wedge','triangular_prism','hexagonal_prism','l_shaped_block',
       'u_shaped_block','t_shaped_block','arch','hollow_box','rounded_frame','square_frame',
       'corner_block','step_block','grid_panel','tube','curved_tube','rod','disc','curved_panel')
BOXES={'cube','rounded_cube','rectangular_block','horizontal_beam','vertical_beam','thin_plate','thick_plate','slab'}
THICKNESS_KINDS={'torus','ring','hollow_cylinder','tube','curved_tube','curved_panel','l_shaped_block',
                 'u_shaped_block','t_shaped_block','arch','hollow_box','rounded_frame','square_frame','corner_block','grid_panel'}


def _mesh(name,vertices,faces):
    import bpy
    import bmesh
    mesh=bpy.data.meshes.new(name);mesh.from_pydata(vertices,[],faces);mesh.update()
    bm=bmesh.new();bm.from_mesh(mesh)
    bmesh.ops.remove_doubles(bm,verts=list(bm.verts),dist=1e-6)
    bmesh.ops.dissolve_degenerate(bm,edges=list(bm.edges),dist=1e-7)
    bmesh.ops.recalc_face_normals(bm,faces=list(bm.faces));bm.to_mesh(mesh);bm.free()
    mesh.validate();mesh.update()
    return mesh


def _prism(points):
    n=len(points)
    vertices=[(x,y,z) for y in (-.5,.5) for x,z in points]
    faces=[tuple(range(n-1,-1,-1)),tuple(range(n,2*n))]
    faces += [(i,(i+1)%n,(i+1)%n+n,i+n) for i in range(n)]
    return vertices,faces


def _lathe(profile,resolution):
    vertices=[(r*math.cos(i*math.tau/resolution),r*math.sin(i*math.tau/resolution),z) for r,z in profile for i in range(resolution)]
    faces=[(j*resolution+i,j*resolution+(i+1)%resolution,(j+1)*resolution+(i+1)%resolution,(j+1)*resolution+i) for j in range(len(profile)-1) for i in range(resolution)]
    return vertices,faces


def _sweep(points,radius,resolution):
    from mathutils import Vector
    points=list(map(Vector,points));vertices=[]
    for i,p in enumerate(points):
        tangent=(points[min(i+1,len(points)-1)]-points[max(0,i-1)]).normalized()
        up=Vector((0,0,1)) if abs(tangent.z)<.9 else Vector((0,1,0))
        u=tangent.cross(up).normalized();v=tangent.cross(u).normalized()
        vertices.extend(tuple(p+radius*(u*math.cos(j*math.tau/resolution)+v*math.sin(j*math.tau/resolution))) for j in range(resolution))
    faces=[(i*resolution+j,i*resolution+(j+1)%resolution,(i+1)*resolution+(j+1)%resolution,(i+1)*resolution+j) for i in range(len(points)-1) for j in range(resolution)]
    if (points[0]-points[-1]).length>1e-6:
        faces += [tuple(range(resolution-1,-1,-1)),tuple((len(points)-1)*resolution+j for j in range(resolution))]
    return vertices,faces


def _geometry(kind,t,resolution):
    import bpy
    if kind in BOXES:
        bpy.ops.mesh.primitive_cube_add(size=1)
    elif kind in {'sphere','hemisphere','capsule'}:
        if kind=='sphere':
            bpy.ops.mesh.primitive_uv_sphere_add(segments=resolution,ring_count=max(8,resolution//2),radius=.5)
        else:
            rings=max(4,resolution//4)
            if kind=='hemisphere':
                profile=[(0,0)]+[(.5*math.cos(a),.5*math.sin(a)) for a in [i*math.pi/2/rings for i in range(rings+1)]]
            else:
                profile=[(.25*math.cos(a),-.25+.25*math.sin(a)) for a in [-math.pi/2+i*math.pi/2/rings for i in range(rings+1)]]
                profile += [(.25*math.cos(a),.25+.25*math.sin(a)) for a in [i*math.pi/2/rings for i in range(rings+1)]]
            return _mesh('lathe',*_lathe(profile,resolution))
    elif kind in {'cylinder','rod','disc','hexagonal_prism','cone','truncated_cone'}:
        bpy.ops.mesh.primitive_cone_add(vertices=6 if kind=='hexagonal_prism' else resolution,
            radius1=.5,radius2=0 if kind=='cone' else .28 if kind=='truncated_cone' else .5,depth=1)
    elif kind in {'torus','ring','hollow_cylinder','tube'}:
        if kind=='torus':
            bpy.ops.mesh.primitive_torus_add(major_segments=resolution,minor_segments=12,major_radius=.5-t/2,minor_radius=t/2)
        else:
            return _mesh('ring',*_lathe([(.5-t,-.5),(.5,-.5),(.5,.5),(.5-t,.5),(.5-t,-.5)],resolution))
    elif kind in {'curved_tube','curved_panel','arch','rounded_frame'}:
        if kind=='arch':
            angles=[i*math.pi/resolution for i in range(resolution+1)]
            points=[(-.5,-.5),(-.5,0)]+[(.5*math.cos(a),.5*math.sin(a)) for a in reversed(angles)]+[(.5,-.5),(.5-t,-.5),(.5-t,0)]
            points += [((.5-t)*math.cos(a),(.5-t)*math.sin(a)) for a in angles]+[(-.5+t,-.5)]
            return _mesh('arch',*_prism(points))
        if kind=='rounded_frame':
            points=[]
            for cx,cz,start in [( .35,.35,0),(-.35,.35,90),(-.35,-.35,180),(.35,-.35,270)]:
                points += [(cx+.15*math.cos(math.radians(start+a)),0,cz+.15*math.sin(math.radians(start+a))) for a in range(0,91,15)]
            points.append(points[0])
            return _mesh('frame',*_sweep(points,t/2,12))
        points=[(.5*math.cos(a),.5*math.sin(a),0) for a in [i*math.pi/2/resolution for i in range(resolution+1)]]
        if kind=='curved_tube':return _mesh('elbow',*_sweep(points,t/2,12))
        vertices=[(r*math.cos(a),r*math.sin(a),z) for z in (-.5,.5) for r in (.5-t,.5) for a in [i*math.pi/resolution for i in range(resolution+1)]]
        n=resolution+1;faces=[]
        for i in range(resolution):
            faces += [(i,i+1,n+i+1,n+i),(2*n+i,3*n+i,3*n+i+1,2*n+i+1),
                      (i,2*n+i,2*n+i+1,i+1),(n+i,n+i+1,3*n+i+1,3*n+i)]
        faces += [(0,n,3*n,2*n),(n-1,3*n-1,4*n-1,2*n-1)]
        return _mesh('curved panel',vertices,faces)
    else:
        profiles={
            'wedge':[(-.5,-.5),(.5,-.5),(-.5,.5)],
            'triangular_prism':[(-.5,-.5),(.5,-.5),(0,.5)],
            'l_shaped_block':[(-.5,-.5),(.5,-.5),(.5,-.5+t),(-.5+t,-.5+t),(-.5+t,.5),(-.5,.5)],
            'corner_block':[(-.5,-.5),(.5,-.5),(.5,-.5+t),(-.5+t,-.5+t),(-.5+t,.5),(-.5,.5)],
            'u_shaped_block':[(-.5,.5),(-.5,-.5),(.5,-.5),(.5,.5),(.5-t,.5),(.5-t,-.5+t),(-.5+t,-.5+t),(-.5+t,.5)],
            't_shaped_block':[(-.5,.5),(.5,.5),(.5,.5-t),(t/2,.5-t),(t/2,-.5),(-t/2,-.5),(-t/2,.5-t),(-.5,.5-t)],
            'step_block':[(-.5,-.5),(.5,-.5),(.5,.5),(0,.5),(0,0),(-.5,0)],
        }
        if kind in profiles:return _mesh(kind,*_prism(profiles[kind]))
        # Frames, hollow boxes and grid panels use disconnected watertight bars.
        boxes=[]
        if kind=='hollow_box':
            boxes=[((0,0,-.5+t/2),(1,1,t)),((-.5+t/2,0,0),(t,1,1)),((.5-t/2,0,0),(t,1,1)),((0,-.5+t/2,0),(1-2*t,t,1)),((0,.5-t/2,0),(1-2*t,t,1))]
        elif kind in {'square_frame','grid_panel'}:
            boxes=[((x,0,0),(t,1,1)) for x in (-.5+t/2,.5-t/2)] + [((0,0,z),(1-2*t,1,t)) for z in (-.5+t/2,.5-t/2)]
            if kind=='grid_panel':boxes += [((x,0,0),(t/2,1,1-2*t)) for x in (-.25,0,.25)]+[((0,0,z),(1-2*t,1,t/2)) for z in (-.25,0,.25)]
        else:raise ValueError('Unknown primitive: '+kind)
        vertices=[];faces=[]
        for center,size in boxes:
            start=len(vertices)
            vertices += [tuple(center[k]+corner[k]*size[k]/2 for k in range(3)) for corner in [(-1,-1,-1),(1,-1,-1),(1,1,-1),(-1,1,-1),(-1,-1,1),(1,-1,1),(1,1,1),(-1,1,1)]]
            faces += [tuple(start+i for i in f) for f in [(0,3,2,1),(4,5,6,7),(0,1,5,4),(1,2,6,5),(2,3,7,6),(3,0,4,7)]]
        return _mesh(kind,vertices,faces)
    temporary=bpy.context.object;mesh=temporary.data
    bpy.data.objects.remove(temporary,do_unlink=True)
    return mesh


def create_primitive(kind, name=None, *, width=None,height=None,depth=None,radius=None,thickness=.15,
                     location=(0,0,0),rotation=(0,0,0),scale=(1,1,1),bevel_radius=.035,
                     bevel_segments=3,material='matte_plastic',color=None,origin='center',
                     parent=None,collection=None,resolution=24,path=None,
                     roughness=None,metallic=None,transparency=None):
    import bpy
    from .material_library import get_material
    kind=kind.lower().replace(' ','_').replace('-','_')
    if kind not in KINDS:raise ValueError('Unknown primitive '+kind)
    defaults={'rectangular_block':(1.5,.8,1),'horizontal_beam':(2,.2,.2),'vertical_beam':(.2,.2,2),
              'thin_plate':(1,1,.06),'thick_plate':(1,1,.2),'slab':(2,1,.18),'disc':(1,1,.08),
              'rod':(.1,.1,1),'tube':(.3,.3,1),'ring':(1,1,.18),'torus':(1,1,.15),
              'hemisphere':(1,1,.5),'capsule':(.5,.5,1),'curved_tube':(1,1,.15),
              'square_frame':(1,.12,1),'rounded_frame':(1,.12,1),'grid_panel':(1,.12,1)}
    dw,dd,dh=defaults.get(kind,(1,1,1))
    width=dw if width is None else width;depth=dd if depth is None else depth;height=dh if height is None else height
    if not all(math.isfinite(v) and v>0 for v in (width,height,depth,thickness,*scale)):raise ValueError('Dimensions and scale must be finite and positive')
    if not all(math.isfinite(v) for v in (*location,*rotation)):raise ValueError('Transform must be finite')
    if radius is not None:
        if radius<=0:raise ValueError('radius must be positive')
        width=depth=radius*2
    if not 6<=resolution<=128:raise ValueError('resolution must be 6..128')
    if not 1<=bevel_segments<=8 or bevel_radius<0:raise ValueError('Invalid bevel')
    t=min(.45,thickness/max(width,depth))
    mesh_key=hashlib.sha256(json.dumps([kind,round(t,6) if kind in THICKNESS_KINDS else 0,resolution,path]).encode()).hexdigest()[:24]
    mesh_name='UniversalMesh/'+mesh_key
    mesh=bpy.data.meshes.get(mesh_name)
    if mesh is None:
        mesh=_mesh('path tube',*_sweep(path,t/2,resolution)) if path else _geometry(kind,t,resolution)
        lo=[min(v.co[i] for v in mesh.vertices) for i in range(3)]
        hi=[max(v.co[i] for v in mesh.vertices) for i in range(3)]
        for vertex in mesh.vertices:
            for axis in range(3):vertex.co[axis]=(vertex.co[axis]-(lo[axis]+hi[axis])/2)/max(hi[axis]-lo[axis],1e-9)
        mesh.update()
        mesh.name=mesh_name
    obj=bpy.data.objects.new(name or kind,mesh)
    target=collection or bpy.context.collection
    if isinstance(target,str):
        existing=bpy.data.collections.get(target)
        if existing is None:
            existing=bpy.data.collections.new(target);bpy.context.scene.collection.children.link(existing)
        target=existing
    target.objects.link(obj)
    obj.location=location;obj.rotation_euler=[math.radians(v) for v in rotation]
    obj.scale=tuple(a*b for a,b in zip((width,depth,height),scale))
    if isinstance(parent,str):parent=bpy.data.objects[parent]
    obj.parent=parent
    if origin!='center':
        # Shift canonical vertices once per origin variant, without touching shared center data.
        from mathutils import Matrix,Vector
        offset=(0,0,min(v.co.z for v in mesh.vertices)) if origin=='bottom' else origin
        if not isinstance(offset,(tuple,list)) or len(offset)!=3:raise ValueError('origin must be center, bottom or a local 3-vector')
        shifted=mesh_name+'/'+json.dumps(offset)
        data=bpy.data.meshes.get(shifted)
        if data is None:
            data=mesh.copy();data.name=shifted;data.transform(Matrix.Translation(-Vector(offset)))
        obj.data=data
    if bevel_radius:
        mod=obj.modifiers.new('Soft edges','BEVEL');mod.width=bevel_radius/max(width,depth,height);mod.segments=bevel_segments
    mat=get_material(material,color=color,roughness=roughness,metallic=metallic,transparency=transparency) if isinstance(material,str) else material
    # Object-linked slots let instances share mesh geometry while keeping their own colors.
    if not obj.data.materials:obj.data.materials.append(mat)
    obj.material_slots[0].link='OBJECT';obj.material_slots[0].material=mat
    if kind in {'sphere','hemisphere','capsule','cylinder','cone','torus','ring','tube','curved_tube'}:
        for polygon in mesh.polygons:polygon.use_smooth=True
    obj['primitive_kind']=kind;obj['geometry_key']=mesh_key;obj['origin_policy']=json.dumps(origin)
    # Bevels slightly trim bounds; preserve the requested external dimensions.
    bpy.context.view_layer.update()
    obj.dimensions=tuple(a*b for a,b in zip((width,depth,height),scale))
    return obj
