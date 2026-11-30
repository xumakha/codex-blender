"""Camera, lighting and educational scene composition over arbitrary assets."""
import math

CAMERAS=('isometric_45','front','side','top','close_up','macro','dolly_in','dolly_out','orbit','tracking')
LIGHTS={'soft_studio':('#FFF1DC',.65,1200),'daylight':('#E6F1FF',.8,1500),
        'indoor_warm':('#FFD7A0',.5,950),'scientific':('#DDF3FF',.7,1200),
        'neutral_product':('#FFFFFF',.65,1200)}


def bounds(objects):
    import bpy
    from mathutils import Vector
    bpy.context.view_layer.update()
    points=[obj.matrix_world@Vector(c) for obj in objects if obj.type=='MESH' for c in obj.bound_box]
    if not points:raise ValueError('Scene has no mesh geometry')
    return Vector([min(p[i] for p in points) for i in range(3)]),Vector([max(p[i] for p in points) for i in range(3)])


def camera(preset='isometric_45',*,target=(0,0,.5),radius=2,start=1,end=90,tracking_object=None):
    import bpy
    from mathutils import Vector
    if preset not in CAMERAS:raise ValueError(preset)
    target=Vector(target);directions={'front':(0,-1,.02),'side':(1,0,.02),'top':(0,.001,1),'isometric_45':(1,-1,.82)}
    direction=Vector(directions.get(preset,(1,-2,1))).normalized()
    bpy.ops.object.camera_add(location=target+direction*radius*3)
    obj=bpy.context.object;obj.name='Universal Camera';obj.rotation_euler=(target-obj.location).to_track_quat('-Z','Y').to_euler()
    obj.data.type='ORTHO' if preset in {'isometric_45','front','side','top'} else 'PERSP'
    obj.data.ortho_scale=radius*2.5;obj.data.lens=65 if preset in {'close_up','macro'} else 45
    obj.data.clip_start=.001;obj.data.clip_end=max(1000,radius*100)
    if preset in {'close_up','macro'}:obj.location=target+direction*radius*2.5
    if preset in {'dolly_in','dolly_out'}:
        obj.keyframe_insert(data_path='location',frame=start)
        obj.location=target+direction*radius*(1.8 if preset=='dolly_in' else 5)
        obj.keyframe_insert(data_path='location',frame=end)
    if preset=='orbit':
        for i in range(9):
            a=i*math.tau/8;obj.location=target+Vector((math.cos(a)*3,math.sin(a)*3,1.6))*radius
            obj.rotation_euler=(target-obj.location).to_track_quat('-Z','Y').to_euler()
            obj.keyframe_insert(data_path='location',frame=start+round((end-start)*i/8));obj.keyframe_insert(data_path='rotation_euler',frame=start+round((end-start)*i/8))
    if preset=='tracking':
        if tracking_object is None:raise ValueError('Tracking requires a target object')
        constraint=obj.constraints.new('TRACK_TO');constraint.target=tracking_object;constraint.track_axis='TRACK_NEGATIVE_Z';constraint.up_axis='UP_Y'
    bpy.context.scene.camera=obj
    return obj


def lighting(preset='soft_studio',*,target=(0,0,0),radius=2):
    import bpy
    from mathutils import Vector
    from .material_library import linear_color
    color,ambient,power=LIGHTS[preset];scene=bpy.context.scene
    if not scene.world:scene.world=bpy.data.worlds.new('Universal World')
    scene.world.use_nodes=True;scene.world.node_tree.nodes['Background'].inputs[0].default_value=linear_color('#EFE5DF')
    scene.world.node_tree.nodes['Background'].inputs[1].default_value=ambient
    for location,factor,size in [((3,-4,5),1,4),((-4,-1,3),.55,5),((1,4,4),.7,3)]:
        bpy.ops.object.light_add(type='AREA',location=Vector(target)+Vector(location)*radius)
        obj=bpy.context.object;obj.name='Universal softbox';obj.data.energy=power*factor*radius**2;obj.data.shape='DISK';obj.data.size=radius*size
        obj.data.color=linear_color(color)[:3];obj.rotation_euler=(Vector(target)-obj.location).to_track_quat('-Z','Y').to_euler()


def configure(root,*,view='isometric_45',light='soft_studio',width=1080,height=1920,fps=30):
    import bpy
    lo,hi=bounds([root,*root.children_recursive]);center=(lo+hi)/2;radius=max((hi-lo).length/2,.3)
    scene=bpy.context.scene;scene.render.resolution_x=width;scene.render.resolution_y=height;scene.render.resolution_percentage=100;scene.render.fps=fps
    scene.render.engine='CYCLES';scene.cycles.samples=16;scene.cycles.use_denoising=True
    from .render_device import configure_cycles_device
    configure_cycles_device(scene)
    scene.view_settings.view_transform='AgX';scene.render.image_settings.file_format='PNG'
    cam=camera(view,target=center,radius=radius)
    if cam.data.type=='ORTHO':
        from .camera_framing import fit_orthographic
        fit_orthographic(scene,cam,[root,*root.children_recursive],margin=1.2)
    lighting(light,target=center,radius=radius)
    return scene


def compose(objects,mode='interior',*,amount=1,start=1,end=60,highlight=None):
    """Cutaways/explosions operate on explicitly selected components, not guessed meshes."""
    import bpy
    from mathutils import Vector
    if mode not in {'interior','exterior','scientific','cutaway','exploded','transformation','construction'}:raise ValueError(mode)
    if mode=='cutaway':
        for obj in objects:obj.hide_render=True
    elif mode in {'exploded','construction','transformation'}:
        center=sum((obj.location for obj in objects),Vector())/max(len(objects),1)
        for i,obj in enumerate(objects):
            base=obj.location.copy();direction=base-center
            if direction.length<.001:direction=Vector((0,0,1))
            offset=direction.normalized()*amount
            obj.location=base+offset if mode=='construction' else base;obj.keyframe_insert(data_path='location',frame=start)
            obj.location=base if mode=='construction' else base+offset;obj.keyframe_insert(data_path='location',frame=end)
    if highlight:
        from .asset_manager import AssetManager
        AssetManager.apply_material(highlight,'emission')
