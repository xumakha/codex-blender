"""Five unrelated acceptance blueprints, exercising the generic composition API."""
from .procedural_library import part


def examples():
    table=[part('top',size=(2,1,.14),location=(0,0,1),material='light_wood')]
    for x in (-.8,.8):
        for y in (-.35,.35):table.append(part(f'leg_{x}_{y}',size=(.15,.15,1),location=(x,y,.5),material='dark_wood'))
    cart=[part('floor',size=(1.5,1,.15),location=(0,0,.6),material='light_wood'),part('axle','rod',(.12,.12,1.6),location=(0,0,.35),rotation=(90,0,0),material='steel')]
    for side in (-1,1):
        cart += [part(f'wheel_{side}','ring',(.65,.65,.16),location=(0,side*.7,.35),rotation=(90,0,0),material='rubber',movable=True),
                 part(f'side_{side}',size=(1.5,.12,.6),location=(0,side*.5,.9),material='light_wood'),
                 part(f'handle_{side}',size=(1.4,.08,.08),location=(1,side*.4,.9),rotation=(0,-25,0),material='dark_wood')]
    cart.append(part('back',size=(.12,1,.6),location=(-.75,0,.9),material='light_wood'))
    washer=[part('housing','rounded_cube',(1.2,.7,1.4),location=(0,0,.7),material='matte_plastic',parameters={'color':'#F1E4CD'}),
        part('front',size=(1.2,.12,1.4),location=(0,-.41,.7),material='matte_plastic',parameters={'color':'#F1E4CD'}),
        part('drum','cylinder',(.78,.78,.4),location=(0,-.48,.65),rotation=(90,0,0),material='steel',movable=True),
        part('door_group','empty',location=(-.44,-.65,.65),movable=True),
        part('door_rim','ring',(.88,.88,.12),location=(.44,0,0),rotation=(90,0,0),material='aluminum',parent='door_group'),
        part('door_glass','disc',(.65,.65,.06),location=(.44,-.03,0),rotation=(90,0,0),material='glass',parent='door_group'),
        part('panel',size=(1,.08,.2),location=(0,-.5,1.22),material='iron')]
    for i in range(3):washer.append(part(f'button_{i}','cylinder',(.1,.1,.06),location=(-.3+i*.2,-.56,1.22),rotation=(90,0,0),material='gold',movable=True))
    house=[part('base',size=(2.5,2,.18),location=(0,0,.09),material='stone'),
           part('back_wall',size=(2.2,.15,1.7),location=(0,.85,.95),material='stone'),
           part('left_wall',size=(.15,1.8,1.7),location=(-1.05,0,.95),material='stone'),
           part('right_wall',size=(.15,1.8,1.7),location=(1.05,0,.95),material='stone'),
           part('roof','triangular_prism',(2.5,2.1,.9),location=(0,0,2.1),material='light_wood'),
           part('front_left',size=(.65,.15,1.7),location=(-.75,-.85,.95),material='stone'),
           part('front_right',size=(.65,.15,1.7),location=(.75,-.85,.95),material='stone'),
           part('door',size=(.7,.12,1.4),location=(0,-.88,.8),material='dark_wood',movable=True,pivot=[-.5,0,0]),
           part('window','square_frame',(.5,.1,.5),location=(.75,-.96,1.2),material='dark_wood'),
           part('pane',size=(.4,.04,.4),location=(.75,-1,1.2),material='glass')]
    windmill=[part('base',size=(1.5,1.5,.2),location=(0,0,.1),material='stone'),
              part('tower','truncated_cone',(1.1,1.1,2),location=(0,0,1.1),material='stone'),
              part('cap','cone',(1.3,1.3,.65),location=(0,0,2.4),material='light_wood'),
              part('rotor','empty',location=(0,-.75,1.9),movable=True),
              part('hub','cylinder',(.24,.24,.3),rotation=(90,0,0),material='copper',parent='rotor')]
    for i in range(4):
        import math
        a=i*math.pi/2
        windmill.append(part(f'sail_{i}',size=(.24,.08,1.1),location=(.68*math.sin(a),0,.68*math.cos(a)),rotation=(0,i*90,0),material='light_wood',parent='rotor'))
    return {name:{'name':name,'category':'examples','parts':parts} for name,parts in [('table',table),('handcart',cart),('washing_machine',washer),('small_house',house),('windmill',windmill)]}
