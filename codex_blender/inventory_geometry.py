"""Verify that splitting existing model nodes preserves their rest geometry."""
import fnmatch
import math
import struct

from .assembly_motions import _rotation_scale, _multiply, _apply, _inverse_apply
from .config import asset_path
import json


def _nodes(asset, root):
    path = asset_path(asset, root)
    try:
        with path.open('rb') as stream:
            stream.seek(12)
            length, kind = struct.unpack('<I4s', stream.read(8))
            if kind != b'JSON':
                return set()
            nodes = json.loads(stream.read(length)).get('nodes', [])
    except (OSError, ValueError, struct.error):
        return {}
    parents = {child: index for index, node in enumerate(nodes) for child in node.get('children', [])}

    def lineage(index):
        seen = set()
        while index is not None and index not in seen and index < len(nodes):
            seen.add(index)
            yield nodes[index].get('name', str(index))
            index = parents.get(index)
    # Mesh node index -> its own name plus every ancestor name, matching the
    # Blender importer: a selector may name a mesh or any group containing it.
    return {index: tuple(lineage(index)) for index, node in enumerate(nodes) if 'mesh' in node}

def _selected(obj, names):
    patterns = obj.get('asset_nodes', [])
    return {index for index, lineage in names.items() if not patterns or any(
        fnmatch.fnmatchcase(name.casefold(), pattern.casefold()) or pattern.casefold() in name.casefold()
        for pattern in patterns for name in lineage)}


def _mesh_transforms(objects):
    lookup = {obj['name']: obj for obj in objects}
    identity = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    transforms = {None: (identity, [0, 0, 0])}

    def transform(name):
        if name not in transforms:
            obj = lookup[name]
            matrix, position = transform(obj.get('parent'))
            transforms[name] = (_multiply(matrix, _rotation_scale(obj)),
                                [a + b for a, b in zip(position, _apply(matrix, obj['location']))])
        return transforms[name]

    def mesh_transform(obj):
        matrix, position = transform(obj.get('parent'))
        local = _rotation_scale(obj)
        rebased = [a - b for a, b in zip(obj['location'], _apply(local, obj.get('asset_pivot', [0, 0, 0])))]
        return [*_multiply(matrix, local), [a + b for a, b in zip(position, _apply(matrix, rebased))]]

    return mesh_transform


def _same_matrix(a, b):
    return all(math.isclose(x, y, rel_tol=1e-6, abs_tol=1e-6)
               for old, new in zip(a, b) for x, y in zip(old, new))


def _same_appearance(a, b):
    return all(a.get(key) == b.get(key) for key in
               ('visible', 'opacity', 'color', 'metallic', 'roughness', 'recolor', 'transmission'))


def restore_partition_placement(old, fixed, root):
    """Keep new joint origins; undo accidental displacement of extracted source meshes."""
    previous = {obj['name']: obj for obj in old['objects']}
    retained = {obj['name']: obj for obj in fixed['objects']}
    candidates = [obj for obj in old['objects'] if obj['kind'] == 'model']
    names = {asset: _nodes(asset, root) for asset in {obj['asset'] for obj in candidates}}
    mesh_transform = _mesh_transforms(fixed['objects'])
    changes = []
    for obj in fixed['objects']:
        if obj['name'] in previous or obj['kind'] != 'model' or obj['asset'] not in names:
            continue
        selected = _selected(obj, names[obj['asset']])
        if not selected:
            continue
        current = mesh_transform(obj)
        sources = [mesh_transform(source) for source in candidates
                   if source['asset'] == obj['asset'] and _same_appearance(obj, source)
                   and source['name'] in retained
                   and selected <= (_selected(source, names[obj['asset']])
                                    - _selected(retained[source['name']], names[obj['asset']]))
                   and _same_matrix(current[:3], mesh_transform(source)[:3])]
        if not sources or any(not _same_matrix(sources[0], source) for source in sources[1:]):
            continue  # Multiple instances with different placements are ambiguous.
        if _same_matrix(current, sources[0]):
            continue
        # Origin_world = mesh_base_world + linear_world * source_pivot.
        origin = [a + b for a, b in zip(current[3], _apply(current[:3], obj['asset_pivot']))]
        pivot = [round(value, 10) for value in _inverse_apply(current[:3],
                 [a - b for a, b in zip(origin, sources[0][3])])]
        changes.append({'object': obj['name'], 'previous_asset_pivot': obj['asset_pivot'],
                        'asset_pivot': pivot, 'reason': 'preserve_source_rest_geometry'})
        obj['asset_pivot'] = pivot
    return changes


def preserves_node_partition(previous, objects, root):
    """Allow articulation splits only when every old mesh stays at the same place."""
    names = _nodes(previous['asset'], root)
    required = _selected(previous, names)
    if not required:
        return False
    mesh_transform = _mesh_transforms(objects)
    original = mesh_transform(previous)
    covered = set()
    for obj in objects:
        if obj.get('kind') != 'model' or obj.get('asset') != previous['asset']:
            continue
        if not _same_appearance(obj, previous):
            continue
        current = mesh_transform(obj)
        if _same_matrix(original, current):
            covered.update(_selected(obj, names))
    return required <= covered
