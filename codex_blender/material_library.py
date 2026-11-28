"""Shared, content-addressed PBR materials (Blender imports are lazy)."""
import hashlib
import json

PRESETS={
    'light_wood':('#BE8557',.6,0,0),'dark_wood':('#694637',.65,0,0),
    'stone':('#C8AF93',.8,0,0),'brick':('#BA7154',.8,0,0),
    'concrete':('#B4ADA1',.85,0,0),'matte_plastic':('#E9AB45',.48,0,0),
    'glossy_plastic':('#E9AB45',.23,0,0),'steel':('#85909D',.4,.8,0),
    'iron':('#4E5463',.6,.8,0),'aluminum':('#B7C4CD',.3,.8,0),
    'copper':('#BA7139',.4,.75,0),'gold':('#E9A62E',.35,.7,0),
    'rubber':('#30313B',.85,0,0),'glass':('#98D4ED',.12,0,.85),
    'water':('#4AB6E4',.15,0,.75),'ice':('#A6E4F3',.25,0,.65),
    'grass':('#91AA51',.85,0,0),'soil':('#654C38',.9,0,0),
    'sand':('#DDC18F',.9,0,0),'fabric':('#E4B667',.85,0,0),
    'skin':('#FFC18C',.55,0,0),'hair':('#292733',.6,0,0),
    'emission':('#FFD16C',.4,0,0),
}


def linear_color(value):
    if isinstance(value,str):
        value=value.lstrip('#')
        if len(value)!=6:raise ValueError('Expected #RRGGBB')
        rgb=[int(value[i:i+2],16)/255 for i in (0,2,4)]
        return tuple(v/12.92 if v<=.04045 else ((v+.055)/1.055)**2.4 for v in rgb)+(1,)
    return tuple(value[:3])+(1,)


def get_material(preset='matte_plastic',*,color=None,roughness=None,metallic=None,transparency=None,emission=None):
    import bpy
    base,r,m,t=PRESETS[preset]
    values={'color':color or base,'roughness':r if roughness is None else roughness,
            'metallic':m if metallic is None else metallic,'transmission':t if transparency is None else transparency,
            'emission':(2 if preset=='emission' else 0) if emission is None else emission}
    for key in ('roughness','metallic','transmission'):
        if not 0<=values[key]<=1:raise ValueError(key+' must be 0..1')
    key=hashlib.sha256(json.dumps(values,sort_keys=True).encode()).hexdigest()[:20]
    name='Universal / '+key
    if name in bpy.data.materials:return bpy.data.materials[name]
    mat=bpy.data.materials.new(name);mat.use_nodes=True
    shader=mat.node_tree.nodes.get('Principled BSDF')
    shader.inputs['Base Color'].default_value=linear_color(values['color'])
    shader.inputs['Roughness'].default_value=values['roughness']
    shader.inputs['Metallic'].default_value=values['metallic']
    shader.inputs['Transmission Weight'].default_value=values['transmission']
    shader.inputs['Emission Color'].default_value=linear_color(values['color'])
    shader.inputs['Emission Strength'].default_value=values['emission']
    mat['universal_material']=json.dumps(values,sort_keys=True)
    mat.diffuse_color=linear_color(values['color'])
    return mat
