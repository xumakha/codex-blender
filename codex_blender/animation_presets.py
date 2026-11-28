"""Reusable humanoid actions and linked particle instances."""
import math
import random

PRESETS=('idle','walk','run','sit','stand_up','thinking','pointing','explaining','picking_up_object',
 'holding_object','looking_up','looking_down','surprised','happy','confused','disappointed','celebrating')


def apply(armature,preset,*,start=1,duration=60,strength=1,prop=None):
    import bpy
    if preset not in PRESETS:raise ValueError('Unknown animation '+preset)
    if armature.type!='ARMATURE':raise ValueError('Animation requires an armature')
    action=bpy.data.actions.new('Universal / '+preset)
    armature.animation_data_create();armature.animation_data.action=action
    for i in range(5):
        phase=i/4;wave=math.sin(phase*math.tau);poses={}
        if preset in {'walk','run'}:
            amplitude=35 if preset=='walk' else 60
            poses={'upper_leg.L':(amplitude*wave,0,0),'upper_leg.R':(-amplitude*wave,0,0),
                   'lower_leg.L':(max(0,-wave)*45,0,0),'lower_leg.R':(max(0,wave)*45,0,0),
                   'upper_arm.L':(-amplitude*wave*.7,0,0),'upper_arm.R':(amplitude*wave*.7,0,0)}
        elif preset in {'sit','stand_up'}:
            amount=min(1,phase*2) if preset=='sit' else 1-phase
            poses={'upper_leg.L':(-85*amount,0,0),'upper_leg.R':(-85*amount,0,0),
                   'lower_leg.L':(85*amount,0,0),'lower_leg.R':(85*amount,0,0)}
        elif preset in {'pointing','explaining','holding_object','picking_up_object','thinking'}:
            poses={'upper_arm.R':(-65,0,-20),'lower_arm.R':(-35 if preset=='thinking' else -10+wave*8,0,0)}
            if preset=='thinking':poses['head']=(10,0,-10)
            if preset=='holding_object':poses['upper_arm.L']=(-65,0,20)
            if preset=='picking_up_object':poses['spine']=(25*math.sin(phase*math.pi),0,0)
        elif preset in {'looking_up','looking_down','confused','disappointed'}:
            poses={'head':(-20 if preset=='looking_up' else 25 if preset in {'looking_down','disappointed'} else 0,0,wave*15 if preset=='confused' else 0)}
        elif preset in {'surprised','happy','celebrating'}:
            poses={'upper_arm.L':(0,-15,-110-wave*8),'upper_arm.R':(0,15,110+wave*8),'head':(-8,0,wave*6)}
        else:poses={'spine':(wave*2,0,0),'head':(0,0,wave*2)}
        for bone in armature.pose.bones:
            bone.rotation_mode='XYZ';bone.rotation_euler=[math.radians(v*strength) for v in poses.get(bone.name,(0,0,0))]
            bone.keyframe_insert(data_path='rotation_euler',frame=start+round(phase*duration))
    action.use_fake_user=True;action.asset_mark();action.asset_data.description='Reusable '+preset+' pose action; bind by semantic bone names.'
    if prop is not None and preset in {'picking_up_object','holding_object'}:
        attach_prop(armature,prop,start=start,end=start+duration,pickup=preset=='picking_up_object')
    return action


def attach_prop(armature,prop,*,bone='lower_arm.R',start=1,end=60,pickup=False):
    import bpy
    if bone not in armature.pose.bones:raise ValueError('Missing attachment bone '+bone)
    bpy.context.view_layer.update()
    constraint=prop.constraints.new('CHILD_OF');constraint.target=armature;constraint.subtarget=bone
    constraint.inverse_matrix=(armature.matrix_world@armature.pose.bones[bone].matrix).inverted()
    constraint.influence=0 if pickup else 1;constraint.keyframe_insert(data_path='influence',frame=start)
    constraint.influence=1;constraint.keyframe_insert(data_path='influence',frame=start+round((end-start)*.6) if pickup else end)
    return constraint


def particles(prototype,*,count=20,size=.1,color=None,speed=1,direction=(0,0,1),start=1,end=60,spread=1,seed=0):
    from .asset_manager import AssetManager
    if not 1<=count<=10000 or end<=start:raise ValueError('Invalid particle count or interval')
    rng=random.Random(seed);objects=[]
    for i in range(count):
        obj=AssetManager.duplicate(prototype,linked=True,name=f'Particle/{i}')
        obj.scale=[v*size for v in obj.scale]
        if color:AssetManager.apply_material(obj,color=color)
        obj.location=[rng.uniform(-spread,spread) for _ in range(3)]
        obj.keyframe_insert(data_path='location',frame=start)
        for axis in range(3):obj.location[axis]+=direction[axis]*speed*(end-start)/30
        obj.keyframe_insert(data_path='location',frame=end)
        for child in [obj,*obj.children_recursive]:
            for frame,hidden in [(max(0,start-1),True),(start,False),(end,False),(end+1,True)]:
                child.hide_render=hidden;child.keyframe_insert(data_path='hide_render',frame=frame)
        objects.append(obj)
    return objects


def rig_character(root):
    """Rigid weights over existing named reference meshes; retain their geometry/materials."""
    import bpy
    from mathutils import Vector
    from .rigging import build_rigs
    bpy.context.view_layer.update();inv=root.matrix_world.inverted()
    meshes=[obj for obj in [root,*root.children_recursive] if obj.type=='MESH']
    if not meshes:raise ValueError('Character has no meshes')
    points=[inv@obj.matrix_world@Vector(c) for obj in meshes for c in obj.bound_box]
    lo=min(p.z for p in points);height=max(p.z for p in points)-lo
    def pos(x,z):return [x*height,0,lo+z*height]
    specs=[('hips',None,pos(0,.3),pos(0,.4)),('spine','hips',pos(0,.4),pos(0,.6)),('head','spine',pos(0,.6),pos(0,.85))]
    for side,sign in [('L',1),('R',-1)]:
        specs += [(f'upper_arm.{side}','spine',pos(sign*.16,.56),pos(sign*.23,.46)),
                  (f'lower_arm.{side}',f'upper_arm.{side}',pos(sign*.23,.46),pos(sign*.27,.35)),
                  (f'upper_leg.{side}','hips',pos(sign*.07,.33),pos(sign*.07,.19)),
                  (f'lower_leg.{side}',f'upper_leg.{side}',pos(sign*.07,.19),pos(sign*.07,.04))]
    groups={};authored={'root':root}
    for name,_,_,_ in specs:
        obj=bpy.data.objects.new('RigParts/'+name,None);bpy.context.collection.objects.link(obj);obj.parent=root
        groups[name]=obj;authored[name]=obj
    for mesh in meshes:
        center=sum((inv@mesh.matrix_world@Vector(c) for c in mesh.bound_box),Vector())/8
        n=mesh.name.casefold();side='L' if center.x>0 else 'R'
        if any(k in n for k in ('hair','head','eye','ear','nose','mouth','smile','goggle','lens','forelock','cheek','tongue','brow','temple','sideburn','teeth','strap buckle')):bone='head'
        elif any(k in n for k in ('sleeve','forearm','hand','thumb')):bone=('lower_arm.' if any(k in n for k in ('forearm','hand','thumb')) else 'upper_arm.')+side
        elif any(k in n for k in ('boot','sole','trouser','cuff')):bone=('lower_leg.' if center.z<lo+.2*height else 'upper_leg.')+side
        else:bone='spine'
        world=mesh.matrix_world.copy();mesh.parent=groups[bone];mesh.matrix_world=world
    rig={'name':'UniversalHumanoid','root':'root','bones':[{'name':name,'parent':parent,'head':head,'tail':tail,'rotation':[0,0,0],'keyframes':[],'objects':[name]} for name,parent,head,tail in specs]}
    armature=build_rigs([rig],authored,30,1)['UniversalHumanoid']
    root['rig_recipe']=__import__('json').dumps(rig)
    return armature
