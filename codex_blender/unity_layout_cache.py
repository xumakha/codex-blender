"""Versioned per-shot provenance for reusable Unity layouts and review intent."""
import hashlib
import json
from pathlib import Path

from .config import asset_path
from .jobs import write_json


REVISION = 2


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def brief_contract(brief):
    """Local visual intent; narration and absolute cut positions do not change poses."""
    elements = [element.model_dump(mode='json', exclude={'source', 'asset_paths'})
                for element in brief.elements]
    location = {k: getattr(brief, k) for k in ('standard_set', 'location_id', 'setting_type') if getattr(brief, k, None)}
    if brief.direction and brief.direction.elevated_support:
        location['elevated_support'] = brief.direction.elevated_support
    return {**location, 'title': brief.title, 'duration': round(brief.end-brief.start, 6),
            'setting': brief.setting, 'actions': brief.actions, 'animate': brief.animate,
            'elements': sorted(elements, key=lambda element: element['id'])}


def layout_key(layout):
    # Reordering a shot does not change its local motion or placement identities.
    value=layout.model_dump(mode='json', exclude={'shot_index'})
    if not value.get('animation_clips'):value.pop('animation_clips',None)
    return digest(value)


def review_brief(brief):
    return {**brief_contract(brief), 'narration': [
        {'text': cue.text, 'start': round(cue.start-brief.start, 6),
         'end': round(cue.end-brief.start, 6)} for cue in brief.narration]}


def review_contract(scene):
    return digest([review_brief(shot) for shot in scene.shots])


def storyboard_intent(value):
    # Speech pacing can extend existing shots without changing their authored intent.
    return digest([{**{key: data for key, data in brief_contract(shot).items() if key != 'duration'},
                    'narration': [cue.text for cue in shot.narration]}
                   for shot in value.shots])


class LayoutContracts:
    def __init__(self, plan, catalog, draft, root):
        self.plan, self.catalog, self.root = plan, catalog, root
        self.settings = {'width': plan.width, 'height': plan.height, 'fps': plan.fps,
                         'font': plan.font, 'style': draft.style}
        self._assets = {}

    def asset_key(self, name):
        if name not in self._assets:
            item = self.catalog.get(name)
            if item is None:
                self._assets[name] = None
            else:
                data = {key: item.get(key) for key in (
                    'asset', 'bounds', 'nodes', 'rigs', 'bone_axes', 'node_defaults', 'node_aliases')}
                with asset_path(item['asset'], self.root).open('rb') as stream:
                    data['sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
                self._assets[name] = digest(data)
        return self._assets[name]

    def record(self, layout):
        brief = self.plan.shots[layout.shot_index]
        used = {p.requirement for p in layout.placements}
        used.update(e.requirement_id for e in brief.elements
                    if e.requirement_id and e.construction != 'overlay')
        return {'shot_index': layout.shot_index, 'layout_key': layout_key(layout),
                'brief': brief_contract(brief), 'settings': self.settings,
                'assemblies': {name: self.asset_key(name) for name in sorted(used)}}


def save_layout_checkpoint(folder, layouts, contracts, checked=None):
    """Only mark individually checked shots compatible, including during a partial repair."""
    folder = Path(folder)
    checked = {s.shot_index for s in layouts.shots} if checked is None else set(checked)
    records = [contracts.record(shot) for shot in layouts.shots if shot.shot_index in checked]
    write_json(folder/'unity-layout.json', layouts.model_dump(mode='json'))
    write_json(folder/'unity-layout-context.json', {
        'revision': REVISION, 'shot_count': len(contracts.plan.shots), 'shots': records,
        'state': 'ready' if checked == set(range(len(contracts.plan.shots))) else 'partial',
    })
