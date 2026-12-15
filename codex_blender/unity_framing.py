"""Measured framing repair; no topic rules, geometry edits or invented pivots."""
import math


def fit_static_orthographic(camera, samples, width, height, margin=.08):
    """Fit actual projected bounds while retaining the authored viewing direction."""
    if camera.projection != 'orthographic' or camera.keyframes or camera.end_location:
        return None
    rects = [obj['screen_rect'] for sample in samples for obj in sample.get('objects', [])
             if (not camera.subjects or obj.get('name') in camera.subjects)
             and obj.get('nearest_depth',1) > 0 and len(obj.get('screen_rect',[])) == 4]
    if not rects:
        return None
    lo = [min(rect[i] for rect in rects) for i in (0,1)]
    hi = [max(rect[i] for rect in rects) for i in (2,3)]
    if not all(math.isfinite(value) for value in [*lo,*hi]):
        return None
    if all(margin <= lo[i] <= hi[i] <= 1-margin for i in range(2)):
        return None
    def normalized(value):
        length = math.sqrt(sum(v*v for v in value))
        return tuple(v/length for v in value) if length > 1e-8 else None
    forward = normalized([b-a for a,b in zip(camera.location,camera.target)])
    if forward is None:
        return None
    right = normalized((forward[1],-forward[0],0))
    if right is None:
        return None
    up = (right[1]*forward[2],-right[0]*forward[2],right[0]*forward[1]-right[1]*forward[0])
    spans = (camera.ortho_scale*width/height,camera.ortho_scale)
    offsets = [((lo[i]+hi[i])/2-.5)*spans[i] for i in range(2)]
    shift = tuple(right[i]*offsets[0]+up[i]*offsets[1] for i in range(3))
    scale = camera.ortho_scale*max(1,(hi[0]-lo[0])/(1-2*margin),(hi[1]-lo[1])/(1-2*margin))
    if scale > 10000:
        return None
    return camera.model_copy(update={
        'location':tuple(v+d for v,d in zip(camera.location,shift)),
        'target':tuple(v+d for v,d in zip(camera.target,shift)),
        'ortho_scale':scale})
