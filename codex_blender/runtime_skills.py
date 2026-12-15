"""Small, independently versioned runtime knowledge; no third-party code execution.

Selection is performed by the existing JSON planner once per creative brief, not
by matching subject names. Legacy planner checkpoints are consulted before this
module runs. Skill/reference text is bounded and fingerprinted in each new call.
"""
from hashlib import sha256
import json
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from .models import Model

SKILLS = Path(__file__).with_name('skills')
MAX_CONTEXT = 10_000
Phase = Literal['story', 'object', 'layout', 'motion', 'review']


class SkillUse(Model):
    skill: str = Field(min_length=1, max_length=60)
    phases: list[Phase] = Field(min_length=1, max_length=5)
    scenes: list[int] = Field(default_factory=list, max_length=60)
    reason: str = Field(min_length=1, max_length=240)
    references: list[str] = Field(default_factory=list, max_length=2)


class RuntimeSkillPlan(Model):
    selections: list[SkillUse] = Field(min_length=1, max_length=24)

    @model_validator(mode='after')
    def known_skills(self):
        available = catalog()
        names = [use.skill for use in self.selections]
        if len(set(names)) != len(names):
            raise ValueError('Select each runtime skill once')
        for use in self.selections:
            if use.skill not in available or any(i < 0 or i > 59 for i in use.scenes):
                raise ValueError('Unknown skill or invalid zero-based scene index')
            # Phase documents load automatically; naming one as a reference is harmless.
            allowed = set(available[use.skill]['references']).union(
                *available[use.skill].get('phase_documents', {}).values())
            if not set(use.references) <= allowed:
                raise ValueError('Reference must belong to the selected skill')
        return self


def catalog():
    result = {}
    for path in sorted(SKILLS.glob('*/manifest.json')):
        item = json.loads(path.read_text(encoding='utf-8'))
        if item['id'] != path.parent.name:
            raise ValueError('Skill id must match directory')
        result[item['id']] = item
    return result


def phase_for(stage, schema):
    # Pipeline roles, never a topic/object vocabulary.
    if schema in {'PreviewReview', 'UnityQualityReview', 'AssetVisualReview'} or stage.endswith('-review'):
        return 'review'
    if stage.startswith('screenplay'):
        return 'story'
    if schema in {'GeneratedAssembly', 'AssetPreparation', 'InventoryChanges'} or stage.startswith(('assets', 'generate-', 'inventory')):
        return 'object'
    if schema in {'UnityLayout', 'UnityLayouts', 'ChannelUnityLayout', 'ChannelUnityLayouts',
                  'Compositions', 'UnityShotRepair', 'UnityRepairs'}:
        return 'layout'
    return 'motion'


SELECT = '''Select runtime knowledge for the COMPLETE creative brief, using its meaning,
functional relationships and visible actions. The catalog is knowledge metadata, not subject
templates. Do not classify by noun/keyword lists. Choose only skills that help this brief.
Assign pipeline phases and zero-based scene indices; scenes=[] means shared across scenes.
Reasons must cite a concrete need in this brief. Cover each pipeline phase with at least one skill.
Keep each phase to at most six concise skills and request references only if indispensable.
No scene generation, tools or code. Return validated JSON. Preserve the original story.
'''


def context_for(pid, draft, root, task, stage, schema, planner, folder):
    from .jobs import write_json
    available = catalog()
    identity = {'prompt': draft.prompt, 'style': draft.style, 'catalog': available}
    digest = sha256(json.dumps(identity, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    directory = folder/'runtime-skills'
    directory.mkdir(exist_ok=True)
    saved = directory/(digest+'.json')
    if saved.exists():
        plan = RuntimeSkillPlan.model_validate_json(saved.read_text(encoding='utf-8'))
    else:
        plan = planner(pid, draft, root, RuntimeSkillPlan,
            {'brief': draft.prompt, 'style': draft.style,
             'catalog': [{k: v for k, v in item.items() if k != 'phase_documents'}
                         for item in available.values()]},
            SELECT, 'runtime-skill-selection', images=[], attempts=2, timeout_seconds=90)
        write_json(saved, plan.model_dump(mode='json'))
    phase = phase_for(stage, schema)
    scene = task.get('shot_index')
    if scene is None and stage.startswith('shot-'):
        number = stage.split('-')[1]
        if number.isdigit():
            scene = int(number)-1
    selected = [use for use in plan.selections if phase in use.phases
                and (scene is None or not use.scenes or scene in use.scenes)]
    # Direction is shared across Unity briefs, even when semantic selection
    # spends its budget on specialized knowledge. Keep optional scene filters.
    if draft.renderer == 'unity':
        composition = ['scene-composition', 'environment-design', 'camera-direction', 'lighting-mood']
        performance = ['character-animation', 'unity-humanoid-animation']
        core = {'story': composition + ['character-animation'], 'object': ['object-design'],
                'layout': composition + performance, 'review': composition + performance,
                'motion': performance}[phase]
        by_name = {use.skill: use for use in selected}
        selected = [by_name.get(name) or SkillUse(skill=name, phases=[phase],
                    reason='Shared Unity direction for this phase') for name in core] + [
                    use for use in selected if use.skill not in core]
    parts, ledger, omitted, size = [], [], [], 0
    # Prioritize complete core documents before optional references. A broad
    # story may validly select many skills; a token budget must not fail it.
    # Phase documents hold pipeline-role knowledge (layout relations, story direction, review
    # sheets) so other phases, e.g. asset inventory, receive only the shared SKILL.md text.
    documents = [(use,'SKILL.md') for use in selected]
    documents += [(use,name) for use in selected
                  for name in available[use.skill].get('phase_documents', {}).get(phase, [])]
    documents += [(use,name) for use in selected for name in use.references
                  if (use,name) not in documents]
    for use, name in documents:
        base = SKILLS/use.skill
        target = (base/name).resolve()
        if not target.is_relative_to(base.resolve()):
            raise ValueError('Runtime reference escapes skill directory')
        body = target.read_text(encoding='utf-8')
        block = '\nRUNTIME KNOWLEDGE '+use.skill+'/'+name+':\n'+body
        if size+len(block) > MAX_CONTEXT:
            omitted.append({'skill':use.skill,'reference':name,'reason':'context budget'})
            continue
        parts.append(block)
        size += len(block)
        ledger.append({'skill': use.skill, 'version': available[use.skill]['version'],
                       'reference': name, 'reason': use.reason,
                       'sha256': sha256(body.encode()).hexdigest()})
    context = ''.join(parts)
    record = {'stage': stage, 'scene_index': scene, 'phase': phase, 'selection': digest,
              'characters': len(context), 'bytes': len(context.encode()), 'documents': ledger,'omitted':omitted}
    # One JSON per invocation identity avoids interleaved append writes.
    key = sha256(json.dumps(record, sort_keys=True).encode()).hexdigest()[:16]
    write_json(directory/(stage+'-'+key+'.json'), record)
    return context
