"""Reusable mechanical, architectural and effect blueprints; no video topic assumptions."""
import math

MECHANICAL=('wheel','tire','axle','bearing','gear','pulley','belt','chain_link','spring','hinge','pivot',
 'ball_joint','connector','bracket','screw','bolt','nut','washer','handle','knob','button','switch','lever',
 'pipe','elbow_pipe','t_junction','cross_junction','valve','fan','motor_housing','control_panel','indicator_light','display_panel')
ARCHITECTURE=('wall','wall_corner','floor','ceiling','roof','window','door','column','beam','stair',
 'railing','fence','archway','road','sidewalk','platform','foundation','building_floor_module')
EFFECTS=('cube_particle','sphere_particle','molecule','atom_visualization','water_droplet','bubble','smoke_puff',
 'dust_particle','steam_cloud','ice_crystal','snowflake','spark','glow_orb','heat_wave','wind_trail',
 'motion_trail','straight_arrow','curved_arrow','circular_arrow','flow_indicator','direction_indicator',
 'question_mark','exclamation_mark','idea_light_bulb','checkmark','warning_icon','confetti')


def part(name,kind='rounded_cube',size=(1,1,1),location=(0,0,0),material='matte_plastic',rotation=(0,0,0),**extra):
    return {'name':name,'kind':kind,'location':list(location),'rotation':list(rotation),
            'parameters':{'width':size[0],'depth':size[1],'height':size[2],'material':material,**extra.pop('parameters',{})},**extra}


def blueprint(category,kind):
    p=[]
    def add(*args,**kwargs):p.append(part(*args,**kwargs))
    if category=='mechanical':
        if kind in {'wheel','tire','bearing','pulley','washer','nut','belt','chain_link'}:
            add('rim','ring',(1,1,.22),material='rubber' if kind in {'tire','belt'} else 'steel')
            if kind in {'wheel','pulley'}:
                add('hub','cylinder',(.24,.24,.32),material='copper',movable=True)
                for i in range(6):
                    a=i*math.tau/6
                    add(f'spoke_{i}',size=(.55,.08,.12),location=(.23*math.cos(a),.23*math.sin(a),0),rotation=(0,0,i*60),material='gold')
            if kind=='nut':p[0]['kind']='hollow_cylinder';p[0]['parameters']['resolution']=6
            if kind=='chain_link':p[0]['parameters']['width']=.6
        elif kind in {'axle','pipe','elbow_pipe','t_junction','cross_junction','connector','pivot','ball_joint'}:
            add('shaft','curved_tube' if kind=='elbow_pipe' else 'tube' if kind in {'pipe','t_junction','cross_junction'} else 'rod',(.22,.22,1),material='steel')
            if kind in {'t_junction','cross_junction'}:add('branch','tube',(1,.22,.22),rotation=(0,90,0),material='steel')
            if kind in {'ball_joint','pivot'}:add('joint','sphere',(.45,.45,.45),location=(0,0,.5),material='copper',movable=True)
        elif kind=='gear':
            add('hub','cylinder',(.8,.8,.18),material='gold')
            for i in range(12):
                a=i*math.tau/12
                add(f'tooth_{i}',size=(.24,.17,.18),location=(.44*math.cos(a),.44*math.sin(a),0),rotation=(0,0,i*30),material='gold')
        elif kind=='spring':
            points=[(.3*math.cos(i*math.tau/24),.3*math.sin(i*math.tau/24),i/192-.5) for i in range(193)]
            add('coil','tube',(1,1,1),material='steel',parameters={'path':points,'thickness':.065,'resolution':12})
        elif kind in {'hinge','bracket'}:
            add('fixed_leaf',size=(.4,.12,.8),location=(-.25,0,0),material='steel')
            add('moving_leaf',size=(.4,.12,.8),location=(.25,0,0),material='steel',movable=True,pivot=[-.5,0,0])
            add('pin','cylinder',(.16,.16,.9),material='copper')
        elif kind in {'screw','bolt'}:
            add('thread','rod',(.15,.15,.8),material='steel');add('head','hexagonal_prism' if kind=='bolt' else 'cylinder',(.35,.35,.16),location=(0,0,.48),material='steel')
            if kind=='screw':
                for i in range(6):add(f'thread_ring_{i}','torus',(.19,.19,.045),location=(0,0,-.3+i*.1),material='steel')
        elif kind in {'handle','lever','knob','button','switch','valve'}:
            add('base','cylinder',(.4,.4,.12),material='iron')
            add('control','sphere' if kind=='knob' else 'cylinder' if kind=='button' else 'rod',(.25,.25,.65),location=(0,0,.33),material='gold',movable=True,pivot=[0,0,-.5])
            if kind in {'handle','valve'}:add('crossbar',size=(.8,.16,.16),location=(0,0,.65),material='copper')
        elif kind=='fan':
            add('hub','sphere',(.2,.2,.2),material='gold')
            for i in range(4):add(f'blade_{i}',size=(.55,.2,.08),location=(.3*math.cos(i*math.pi/2),.3*math.sin(i*math.pi/2),0),rotation=(0,15,i*90),material='gold',movable=True)
        elif kind=='motor_housing':
            add('housing',size=(1,.65,.7),material='iron');add('axle','rod',(.18,.18,1.3),rotation=(0,90,0),material='steel')
            for i in range(5):add(f'cooling_fin_{i}',size=(.06,.75,.78),location=(-.4+i*.2,0,0),material='steel')
        elif kind in {'control_panel','display_panel'}:
            add('frame',size=(1,.16,.7),material='iron');add('screen',size=(.75,.04,.4),location=(0,-.1,.05),material='glass')
            if kind=='control_panel':
                for i in range(3):add(f'button_{i}','cylinder',(.12,.12,.07),location=(-.25+i*.25,-.13,-.23),rotation=(90,0,0),material='gold',movable=True)
        elif kind=='indicator_light':
            add('base','cylinder',(.3,.3,.12),material='iron');add('lens','hemisphere',(.27,.27,.22),location=(0,0,.06),material='emission')
        else:raise ValueError(kind)
    elif category=='architecture':
        if kind in {'wall','wall_corner','column','beam','floor','ceiling','road','sidewalk','platform','foundation','building_floor_module'}:
            size={'wall':(2,.2,2),'wall_corner':(.2,2,2),'column':(.3,.3,2),'beam':(2,.25,.25),
                  'floor':(2,2,.15),'ceiling':(2,2,.15),'road':(2,2,.12),'sidewalk':(2,1,.15),'platform':(2,2,.3),'foundation':(2,2,.3),'building_floor_module':(2,2,.2)}[kind]
            add('module',size=size,location=(0,0,size[2]/2),material='concrete' if kind in {'road','foundation'} else 'stone')
            if kind=='wall_corner':add('return',size=(2,.2,2),location=(.9,-.9,1),material='stone')
            if kind=='building_floor_module':
                for x in (-.85,.85):
                    for y in (-.85,.85):add(f'column_{x}_{y}',size=(.2,.2,2),location=(x,y,1.1),material='stone')
        elif kind=='roof':
            add('pitch','triangular_prism',(2,2,1),location=(0,0,.5),material='light_wood')
        elif kind in {'window','door'}:
            add('frame','square_frame',(1,.15,1 if kind=='window' else 2),location=(0,0,.5 if kind=='window' else 1),material='dark_wood')
            add('pane','rounded_cube',(.8,.07,.8 if kind=='window' else 1.8),location=(0,0,.5 if kind=='window' else 1),material='glass' if kind=='window' else 'light_wood',movable=kind=='door',pivot=[-.5,0,0] if kind=='door' else None)
        elif kind=='stair':
            for i in range(6):add(f'step_{i}',size=(1,.3,(i+1)*.2),location=(0,i*.3,(i+1)*.1),material='stone')
        elif kind in {'railing','fence'}:
            for i in range(5):add(f'post_{i}',size=(.1,.1,1),location=(-1+i*.5,0,.5),material='dark_wood')
            for z in (.35,.9):add(f'rail_{z}',size=(2,.1,.1),location=(0,0,z),material='light_wood')
        elif kind=='archway':add('arch','arch',(2,.3,2),location=(0,0,1),material='stone')
        else:raise ValueError(kind)
    elif category=='effects':
        if kind in {'cube_particle','sphere_particle','water_droplet','bubble','smoke_puff','dust_particle','steam_cloud','glow_orb','confetti'}:
            shape='cube' if kind in {'cube_particle','confetti'} else 'sphere'
            size=(.25,.25,.04) if kind=='confetti' else (.3,.3,.5) if kind=='water_droplet' else (.3,.3,.3)
            mat='water' if kind=='water_droplet' else 'glass' if kind=='bubble' else 'emission' if kind=='glow_orb' else 'matte_plastic'
            add('particle',shape,size,material=mat)
            if kind in {'smoke_puff','steam_cloud'}:
                for i in range(3):add(f'puff_{i}','sphere',(.3,.3,.3),location=(i*.15,0,i*.13),material='fabric')
        elif kind in {'molecule','atom_visualization'}:
            add('nucleus','sphere',(.35,.35,.35),material='gold')
            for i in range(3):
                a=i*math.tau/3
                add(f'atom_{i}','sphere',(.22,.22,.22),location=(.5*math.cos(a),0,.5*math.sin(a)),material='glossy_plastic')
                add(f'bond_{i}','rod',(.08,.08,.5),location=(.25*math.cos(a),0,.25*math.sin(a)),rotation=(0,90-i*120,0),material='steel')
            if kind=='atom_visualization':add('orbit','torus',(1.2,1.2,.06),rotation=(75,0,0),material='copper')
        elif kind in {'ice_crystal','snowflake','spark'}:
            for i in range(6):add(f'ray_{i}',size=(.7,.045,.045),rotation=(0,i*60,0),material='ice' if kind!='spark' else 'emission')
        elif kind in {'heat_wave','wind_trail','motion_trail','curved_arrow','circular_arrow'}:
            add('arc','curved_tube',(1,1,.1),parameters={'thickness':.1},material='emission' if kind=='heat_wave' else 'glossy_plastic')
            if 'arrow' in kind:add('head','cone',(.25,.25,.35),location=(0,.5,0),rotation=(0,90,0),material='gold')
            if kind=='circular_arrow':add('loop','torus',(1,1,.08),material='gold')
        elif kind in {'straight_arrow','flow_indicator','direction_indicator'}:
            add('shaft','rod',(.13,.13,.75),material='gold');add('head','cone',(.4,.4,.4),location=(0,0,.5),material='gold')
        elif kind in {'question_mark','exclamation_mark','checkmark','warning_icon'}:
            if kind=='checkmark':
                add('short',size=(.15,.12,.4),location=(-.2,0,0),rotation=(0,-45,0),material='grass')
                add('long',size=(.15,.12,.8),location=(.1,0,.2),rotation=(0,35,0),material='grass')
            elif kind=='warning_icon':
                add('triangle','triangular_prism',(1,.12,1),material='gold');add('mark',size=(.08,.05,.4),location=(0,-.1,-.05),material='iron')
            else:
                add('dot','sphere',(.12,.12,.12),location=(0,0,-.4),material='gold')
                add('mark','curved_tube' if kind=='question_mark' else 'rod',(.5,.14,.6),location=(0,0,.1),material='gold')
        elif kind=='idea_light_bulb':
            add('bulb','sphere',(.6,.6,.7),location=(0,0,.25),material='emission');add('socket','cylinder',(.28,.28,.3),location=(0,0,-.25),material='steel')
        else:raise ValueError(kind)
    else:raise ValueError(category)
    return {'name':kind,'category':category,'parts':p,'attachment_points':{'origin':[0,0,0]}}
