"""Fit actual evaluated mesh bounds to Blender's camera frame for any aspect ratio."""


def fit_orthographic(scene,camera,objects,*,margin=1.15,frames=None):
    import bpy
    from mathutils import Vector
    if camera.data.type!='ORTHO':raise ValueError('Auto framing needs an orthographic camera')
    initial_frame=scene.frame_current
    frames=frames or [initial_frame]
    factor=0
    try:
        for frame in frames:
            scene.frame_set(frame);bpy.context.view_layer.update()
            inv=camera.matrix_world.inverted()
            view=camera.data.view_frame(scene=scene)
            half_x=max(abs(v.x) for v in view);half_y=max(abs(v.y) for v in view)
            depsgraph=bpy.context.evaluated_depsgraph_get()
            for obj in objects:
                if obj.type!='MESH' or obj.hide_render:continue
                evaluated=obj.evaluated_get(depsgraph)
                for corner in evaluated.bound_box:
                    point=inv@evaluated.matrix_world@Vector(corner)
                    factor=max(factor,abs(point.x)/half_x,abs(point.y)/half_y)
    finally:scene.frame_set(initial_frame)
    if factor<=0:raise ValueError('No visible geometry to frame')
    camera.data.ortho_scale*=factor*margin
    return camera.data.ortho_scale
