"""Geometry identities independent of instance names, transforms and appearance."""
import hashlib
import json


PRIMITIVES = {'cube', 'sphere', 'cylinder', 'cone', 'torus', 'plane'}


def primitive_key(data):
    if data['kind'] not in PRIMITIVES | {'mesh','curve'}:
        return None
    geometry = {'revision': 1, 'kind': data['kind'], 'bevel': data.get('bevel', 0)}
    if data['kind'] in {'mesh','curve'}:
        geometry[data['kind']]=data[data['kind']]
    return hashlib.sha256(json.dumps(geometry, sort_keys=True).encode()).hexdigest()[:24]


def reuse_prototype(data, asset):
    """Retain placement, hierarchy, repetitions and material per instance."""
    prototype = dict(data)
    prototype.update(kind='model', mesh=None, curve=None, asset=asset, asset_nodes=[], asset_pivot=[0, 0, 0],
                     keyframes=[], bevel=0, recolor=data['color'])
    return prototype
