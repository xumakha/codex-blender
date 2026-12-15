"""Editable, static set recipes. Dimensions are full extents in Z-up metres."""
import math

from codex_blender.models import Object
from codex_blender.standard_sets import STAGES, SetMetadata, cameras, look

BLOCK = 'generated/shared-geometry/f9923f3e4588eb6f405376c1.glb'
BALL = 'generated/shared-geometry/000e4615f3b21bf787eedcdf.glb'
TOY = 'generated/inventor-toy-v1/'
CREAM, WOOD, DARK = '#FFF1CF', '#AB6542', '#394F60'


class Recipe:
    def __init__(self, key):
        self.key = key
        self.objects = []
        self.layers = {name: [] for name in ('foreground', 'midground', 'background')}
        self.hideable = []

    def add(self, layer, name, pos, scale, model, color=None, rot=0, hide=False, mesh=None):
        if name.endswith('_'):
            name += str(len(self.objects))
        self.layers[layer].append(name)
        if hide:
            self.hideable.append(name)
        self.objects.append(Object(name=name, kind='model' if model else 'mesh', asset=model,
            rotation=(0,0,rot), location=pos, scale=scale, recolor=color if model else None,
            color=color or CREAM, mesh=mesh, metallic=0, roughness=.78).model_dump(mode='json'))

    def box(self, name, pos, dims, color, layer='background', *, ball=False, hide=False):
        self.add(layer, name, pos, tuple(d/2 for d in dims), BALL if ball else BLOCK, color, hide=hide)

    def toy(self, name, pos, scale, layer='midground', angle=0):
        self.add(layer, name.replace('-', '_')+'_', pos, (scale,)*3, TOY+name+'.glb',
                 rot=angle, hide=layer != 'background')

    def tree(self, x, y, z, s, layer):
        for name, dx, dz, w, h, color in [
                ('trunk_',0,.87,.32,1.74,WOOD), ('crown_',0,2.48,1.68,1.99,'#62AD66'),
                ('leaf_',-.63,1.94,1.48,1.48,'#82BE60'), ('leaf_',.58,2.22,1.6,1.73,'#9ACD69')]:
            self.box(name, (x+dx*s,y-(.48*s if dx else 0),z+dz*s), (w*s,w*s,h*s), color, layer, ball=name!='trunk_',
                     hide=layer=='foreground')

    def shrubs(self, x, y, layer):
        for i, color in enumerate(('#579B65','#74B857','#95C956')):
            self.box('shrub_', (x+.53*i,y,.2), (.97,.86,.75 if i!=1 else 1.1), color,
                     layer, ball=True, hide=layer=='foreground')

    def street(self):
        b = self.box
        b('asphalt',(0,0,-.31),(350,350,.3),'#818C9C','foreground')
        b('plaza',(0,4,-.08),(340,12,.16),'#E3C8A5','midground')
        b('kerb_', (0,-2,.005-.08),(340,.2,.17),CREAM,'foreground')
        b('stripe_', (0,-2.35,-.156),(330,.085,.008),'#FFF2CD','foreground')
        b('pavement_', (0,-12,-.08),(340,8,.16),'#E3C8A5','foreground')
        for i in range(-5,6):
            x = i*4.65
            h = [4.7,5.25,4.45][i%3]
            wall = ['#F3B070','#92CFC4','#F1CD8A','#DA8E78'][i%4]
            roof = ['#BA5345','#397C89','#C86949'][i%3]
            b('house_', (x,8.4,h/2),(4.58,4.5,h),wall)
            for z, depth, col in [(.17,.33,CREAM),(2.62,.14,CREAM),(h+.16,.28,roof),(h+.4,.26,roof)]:
                b('cornice_', (x,8.4,z),(4.64,4.85,depth),col)
            b('attic_', (x,8.4,h+.65),(4.23,4.28,.38),roof)
            b('chimney_', (x+1.35,8.6,h+.94),(.48,.56,.86),wall)
            for dx in (-1.15,1.15):
                self.toy('arched-window',(x+dx,6.12,2.91),.73,'background')
            self.toy('arched-entry',(x-1.01,6.09,0),.77,'background')
            self.toy('arched-window',(x+1.05,6.1,.57),.85,'background')
            for j in range(7):
                b('awning_', (x+.15+j*.3,5.8,2.26),(.31,.86,.19),CREAM if j%2 else roof)
        for x in (-11.6,-6.95,-2.32,2.32,6.95,11.6):
            self.tree(x,4.82,0,.92,'midground')
            x += 1.06
            b('post_', (x,3.42,1.49),(.105,.105,2.66),DARK,'midground')
            b('base_', (x,3.42,.21),(.28,.28,.42),DARK,'midground')
            b('lantern_', (x,3.42,2.93),(.32,.32,.43),'#FFE596','midground')
            b('cap_', (x,3.42,3.18),(.45,.45,.12),DARK,'midground')
            self.hideable.extend(self.layers['midground'][-4:])

    def park(self):
        b = self.box
        b('lawn',(0,0,-.17),(350,350,.32),'#92C868')
        b('path',(0,0,-.032),(340,4.3,.064),'#EAC28B','midground')
        for x in range(-30,31,5):
            b('hill_', (x,16+(x%3),-.45),(13,11,6+x%5+2*math.sin(x)),'#79B883',ball=True)
            self.tree(x+2.5,8+x%3,-.01,1.13+(x%4)*.12,'background')
            self.shrubs(x-1,6,'midground')
        for x in (-6,-2.8,3.6,7):
            self.tree(x,3.98,-.01,1.13,'midground')
        for x in (-4.7,3.3):
            self.shrubs(x,-2.9,'foreground')
        for x in (-4.1,-2.1,2.75,4.65):
            for i, col in enumerate(('#FFF7BF','#F89E4B','#FFF7BF')):
                y = 2.55+.21*(i%2)
                b('stem_', (x+.16*i,y,.11),(.034,.034,.24),'#488F52','midground')
                b('flower_', (x+.16*i,y,.24),(.145,.145,.13),col,'midground',ball=True)
        for x in (.7,2.05):
            b('leg_', (x,2.89,.22),(.105,.48,.46),DARK,'midground')
            b('rail_', (x,3.11,.47),(.085,.085,.96),DARK,'midground')
        for y,z in [(2.74,.46),(2.91,.46),(3.08,.46),(3.05,.68),(3.05,.87)]:
            b('slat_', (1.375,y,z),(1.88,.16,.075) if z<.5 else (1.88,.075,.16),
              '#CB7844','midground')

    def room(self):
        b = self.box
        b('floor',(0,0,-.12),(130,130,.24),'#E2B383','midground')
        b('wall',(0,3.81,4),(60,.32,8),'#FFDEAD')
        b('return_wall',(-4.6,0,4),(.3,26,8),'#F8D2A2')
        for z,h,col in [(.54,1.08,'#87BAB3'),(1.1,.1,CREAM),(.09,.18,CREAM)]:
            b('panel_', (0,3.6,z),(40,.22 if col==CREAM else .18,h),col)
            b('side_', (-4.4,0,z),(.22 if col==CREAM else .18,22,h),col)
        b('door_frame', (2.52,3.45,1.23),(1.44,.24,2.46),CREAM)
        b('door', (2.52,3.32,1.17),(1.21,.1,2.34),WOOD)
        b('handle',(2.12,3.22,1.08),(.14,.14,.14),'#FFCB52',ball=True)
        for x in (-2.78,-1.46):
            self.toy('arched-window',(x,3.48,1.2),.78,'background')
        self.toy('sofa',(-2.12,2.69,0),.78)
        self.toy('potted-plant',(1.26,2.85,0),.72)
        self.toy('potted-plant',(3.55,-1.8,0),.74,'foreground')
        for x in (-3.6,3.6):
            b('border_', (x,0,.004),(.045,100,.008),WOOD,'foreground')

    def workshop(self):
        b = self.box
        b('floor',(0,0,-1.02),(140,140,.22),'#A78472','foreground')
        b('worktop',(0,.31,-.083),(6.4,2.25,.166),'#D9985D','midground')
        b('lip',(0,-.8,-.09),(6.41,.065,.13),'#AF603C','foreground')
        b('cabinet',(0,.38,-.534),(6.15,2.08,.75),'#507B80','foreground')
        for x in (-2,-1,0,1,2):
            b('drawer_', (x,-.675,-.38),(.96,.06,.33),'#639394','foreground')
            b('pull_', (x,-.735,-.34),(.33,.08,.055),CREAM,'foreground')
        b('backboard',(0,1.53,4),(80,.26,10),'#91BDB9')
        for z in (.06,1.12,2.05):
            b('shelf_', (0,1.23,z),(8,.34,.09),WOOD)
        for x in (-2.12,-1.64,-1.16,1.16,1.64,2.12):
            for z in (.105,1.165):
                b('bin_', (x,1.23,z+.14),(.44,.32,.28),'#52888B' if x<0 else '#D28B51')
                b('label_', (x,1.06,z+.15),(.17,.02,.055),CREAM)
        for x in (-.67,.67):
            b('rack_', (x,1.25,.65),(.46,.3,.07),DARK)
            for dx in (-.14,0,.14):
                self.toy('screwdriver',(x+dx,1.18,.32),.46,'background')
        self.toy('desk-lamp',(-1.04,.45,0),.39)
        self.toy('toolbox',(1.06,.39,0),.43)
        self.toy('blueprint-scroll',(-1.36,-.47,0),.25,'foreground')

    def studio(self):
        # A single tangent sweep avoids a floor/wall seam and coplanar shadow bands.
        profile = [(-100,0),(3.2,0)]
        for i in range(1,33):
            a = i*math.pi/64
            profile.append((3.2+2.8*math.sin(a),2.8-2.8*math.cos(a)))
        profile.append((6,60))
        mesh = dict(vertices=[(x,y,z) for y,z in profile for x in (-100,100)],
                    faces=[[i,i+1,i+3,i+2] for i in range(0,2*len(profile)-2,2)], smooth=True)
        self.add('background','sweep',(0,0,0),(1,1,1),None,'#9FBAD3',mesh=mesh)
        for side in (-1,1):
            for y,layer in [(-5,'foreground'),(3,'midground')]:
                self.box('wing_', (side*25,y,4),(.25,8,8),'#E2E9EE',layer,hide=True)

    def valley(self):
        # Far clip is 2 km. Keep a clear disc around the action on every azimuth.
        self.box('meadow', (0,0,-.5), (5200,5200,1), '#89AF70', 'foreground')
        for i in range(24):
            a = i*math.tau/24
            x, y = math.cos(a), math.sin(a)
            h = (23,32,27,34,28)[i%5]
            self.box('ridge_', (117*x,117*y,-4), (78,74,h*2),
                     ('#79AD85','#88B885','#72A79A')[i%3], ball=True)
            self.box('hill_', (92*x,92*y,-3), (48,49,28+8*(i%3)),
                     ('#76A66B','#87AF73','#72A277')[i%3], 'midground', ball=True)
            if i%3 != 1:
                self.tree(65*x,65*y,0,1.35+.3*(i%4),'midground')
        if self.key == 'countryside':
            self.box('dirt_road', (0,38,-.04), (158,4,.12), '#D6AD70','midground')
            for x,y in [(-20,42),(-16,43),(12,41),(22,44),(25,42),(-52,4),(53,-8)]:
                self.tree(x,y,0,1.2,'midground')

    def build(self):
        if self.key in ('countryside', 'auto-ground'):
            self.valley()
        else:
            getattr(self,self.key)()
        meta = SetMetadata(set_id=self.key, stage=STAGES[self.key], cameras=cameras(self.key),
                           layers=self.layers, hideable=self.hideable, look=look(self.key))
        return self.objects, meta
