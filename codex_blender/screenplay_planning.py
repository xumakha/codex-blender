"""Short story outlines, independently checkpointed scene briefs and local scheduling."""
import hashlib
import json
import re
from collections import Counter
from copy import deepcopy
from types import SimpleNamespace
from typing import Literal

from pydantic import Field, create_model

from .config import asset_path
from .models import SettingType, StandardSet, validate_locations
from .standard_sets import available
from .jobs import write_json
from .models import (Model, VideoPlan, ShotBrief, ShotDirection, GeometryElement, ElementPart, SoundCue, MusicCue)
from .planning import check_contract, check_inventory, normalize_inventory, signature
from .process_control import checkpoint
from .progress import update as progress
from .story_context import story_catalog, support_assets


VERSION = 2


class OutlineScene(Model):
    location_id: str | None = Field(default=None, min_length=1, max_length=60)
    standard_set: StandardSet | None = None
    setting_type: SettingType | None = None
    OMIT_IF_NONE = ('location_id', 'standard_set', 'setting_type')
    id: str = Field(pattern=r'^[A-Za-z][A-Za-z0-9_]{0,39}$')
    title: str = Field(min_length=1, max_length=200)
    source: str = Field(min_length=1, max_length=1500)
    section_ids: list[int] = Field(min_length=1, max_length=100)
    goal: str = Field(min_length=1, max_length=1000)
    requirement_ids: list[str] = Field(default_factory=list, max_length=60)
    speech_ids: list[int] = Field(default_factory=list, max_length=100)
    estimated_seconds: float = Field(default=5, ge=.1, le=3600)


class StoryOutline(Model):
    title: str = Field(min_length=1, max_length=200)
    project_name: str | None = Field(default=None, min_length=1, max_length=80)
    style: str = Field(max_length=3000)
    characters: list[str] = Field(default_factory=list, max_length=30)
    captions: bool = False
    music: str | None = None
    music_style: Literal['none', 'playful', 'ambient', 'triumphant'] = 'none'
    fps: int | None = Field(default=None, ge=1, le=60)
    width: int | None = Field(default=None, ge=64, le=3840, multiple_of=2)
    height: int | None = Field(default=None, ge=64, le=3840, multiple_of=2)
    unsupported: list[str] = Field(default_factory=list, max_length=30)
    warnings: list[str] = Field(default_factory=list, max_length=30)
    shots: list[OutlineScene] = Field(min_length=1, max_length=60)


class PreparedElement(Model):
    requirement_id: str
    appearance: str = Field(default='', max_length=3000)
    parts: list[ElementPart] = Field(default_factory=list, max_length=40)


DirectElement = create_model('DirectScriptElement', __base__=Model, **{
    name: (field.annotation, deepcopy(field)) for name, field in GeometryElement.model_fields.items()
    if name not in {'asset_paths', 'construction', 'requirement_id'}})


class NarrationLine(Model):
    text: str = Field(min_length=1, max_length=15000)
    voice_id: str | None = None
    rate: int | None = Field(default=None, ge=-50, le=100)


class RelativeEffect(Model):
    kind: SoundCue.model_fields['kind'].annotation
    start_fraction: float = Field(default=0, ge=0, lt=1)
    end_fraction: float = Field(default=1, gt=0, le=1)
    volume: float = Field(default=.35, ge=0, le=1)


class RelativeMusic(Model):
    style: Literal['playful', 'ambient', 'triumphant']
    start_fraction: float = Field(default=0, ge=0, lt=1)
    end_fraction: float = Field(default=1, gt=0, le=1)
    volume: float = Field(default=1, ge=0, le=1)


class SceneScript(Model):
    scene_id: str
    setting: str = Field(min_length=1, max_length=5000)
    actions: list[str] = Field(default_factory=list, max_length=40)
    narration: list[NarrationLine] = Field(default_factory=list, max_length=100)
    elements: list[PreparedElement] = Field(default_factory=list, max_length=60)
    effects: list[RelativeEffect] = Field(default_factory=list, max_length=100)
    music_cues: list[RelativeMusic] = Field(default_factory=list, max_length=100)
    direction: ShotDirection | None = None

    OMIT_IF_NONE = ('direction',)


class DirectSceneScript(SceneScript):
    elements: list[DirectElement] = Field(default_factory=list, max_length=60)


class SceneScripts(Model):
    scenes: list[SceneScript] = Field(min_length=1, max_length=4)


class DirectSceneScripts(Model):
    scenes: list[DirectSceneScript] = Field(min_length=1, max_length=4)


OUTLINE = '''Create only a SHORT ordered outline for the COMPLETE prompt, not a full screenplay.
Set project_name to a concise uppercase name of the main subject (usually 2-6 words, at most 80 characters).
Use the subject itself, without introductory slogans, episode labels or the full headline. Keep title as
the complete video title; keep the complete title, wording and narration in the requested content.
Keep EVERY requested scene/setting change, action, quoted sentence and ending in order.
Each shot.source is a SHORT exact excerpt identifying that scene. section_ids refer to supplied
source_sections; the app retrieves the complete passages locally. Do not copy the full prompt.
Keep descriptions concise; no geometry, paths or timestamps.
When required_timeline has intervals, use exactly one outline entry for each interval in order.
Use requirement_ids for the prepared physical assets needed by each scene; use every prepared
requirement somewhere, with no invented IDs. In direct mode leave requirement_ids empty.
speech_ids assign every supplied speech_catalog index exactly once in original order, to its scene.
Only estimate scene lengths when timing is absent. The app calculates all absolute times locally.
Use output overrides only for explicit prompt settings, otherwise fps/width/height=null.
Keep shared character appearance and palette concise. Captions use the app's karaoke renderer.
Respect voice_mode; audio accent/expression limitations are warnings, not unsupported operations.
'''

SCENES = '''Write ONLY the requested scene briefs, using their exact scene_id. Do not rewrite other
scenes or the outline. Preserve all requested visual actions, quantities and semantic relationships.
Return short readable staging, camera intent and actions describing only visible physical movement.
Direct each scene BEFORE staging it: direction={purpose (what the viewer learns), main_action,
secondary_actions (at most 3, never competing with the main action), emotion, before and after (the
visible state change), silent_read (what a muted viewer understands from the images alone), shot (the
purposeful shot size/angle), subjects (requirement ids the camera must hold), transition}. Pick one
fact per shot; the eye must find exactly one thing after each cut. Never turn narration into a set of
unrelated objects: every element serves the main action, its cause or its result.
Use actions=[] for an explicitly static scene. Do not list captions, camera holds or silence as actions.
Camera intent names a purposeful shot (wide, medium, close-up, top-down, side, cutaway, low angle or
reveal) and changes only when new information appears. The first scene opens on a compelling subject
or action, not an empty environment. When the story builds to an invention or result, reveal it
gradually and show it complete only in the final scene from its best angle. When writing narration,
name the invention only in the last line. No ending text, title card, end screen or outro scene
unless the prompt explicitly asks for one.
No object geometry, asset paths, absolute timestamps or repeated global metadata.
Prepared mode: include exactly the outline requirement_ids as elements; list only separately bindable
parts actually required by the action. The app resolves IDs, labels, source, count, rig and model paths.
Direct mode: describe every physical element as original geometry with exact source excerpts and
separate required parts for characters/articulation; do not copy existing model paths.
When speech_ids are assigned, narration=[]: the app copies the exact provided words and schedules them.
Only list those exact same lines if an explicitly requested different speaker needs a voice override.
Otherwise write requested narration in complete natural sentences, not rushed or paraphrased quotes.
voice_id/rate=null uses the selected voice/rate. Never speed up speech to meet estimated timing.
Return effects=[] and music_cues=[]; Studio uses one background bed with the selected narration.
Do not add decorative VFX; preserve requested physical animation and explanatory graphics.
Respect global constraints, shared character design, references and voice mode. No decorative extras.
'''


def _read(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (ValueError, OSError):
        return {}


def _catalog(common, preparation):
    if preparation is None:
        return []
    return [{'id': row.id, 'label': row.label, 'source': row.source, 'role': row.role,
             'count': row.count, 'rigged': bool(row.rigs),
             'components': [obj.name for obj in row.objects]}
            for row in preparation.requirements]


def source_sections(prompt, contract):
    clock = r'\d{1,2}:\d{2}(?::\d{2})?'
    matches = list(re.finditer(clock+r'\s*[–—-]\s*'+clock, prompt))
    if not contract.get('intervals') or len(matches) != len(contract['intervals']):
        matches = list(re.finditer(r'(?im)^\s*(?:#{1,6}\s*)?(?:cảnh|scene|shot)\s+\d+\b[^\n]*', prompt))
    if matches:
        return [prompt[match.start():matches[i+1].start() if i+1 < len(matches) else len(prompt)].strip()
                for i, match in enumerate(matches)]
    return [part.strip() for part in re.split(r'\n\s*\n', prompt) if part.strip()] or [prompt]


class ScreenplaySession:
    def __init__(self, pid, draft, root, common, contract, planner, validate, preparation=None, images=None):
        from . import studio
        self.pid, self.draft, self.root = pid, draft, root
        self.common, self.contract, self.planner, self.validate = common, deepcopy(contract), planner, validate
        self.preparation, self.images = preparation, images
        self.sets = available(root, draft) if preparation else {}
        self.requirements = {row.id: row for row in preparation.requirements} if preparation else {}
        self.catalog = _catalog(common, preparation)
        self.speech = list(contract.get('speech', []))
        self.sections = source_sections(draft.prompt, contract)
        if not self.speech and common.get('narration_override'):
            self.speech = [common['narration_override']]
        self.windows = {}
        cursor = 0
        for text, start, end in contract.get('speech_windows', []):
            match = next((i for i in range(cursor, len(self.speech)) if self.speech[i] == text), None)
            if match is not None:
                self.windows[match] = (start, end)
                cursor = match+1
        refs = [asset_path(name, root) for name in draft.references] if images is None else images
        identity = {'version': VERSION, 'request': signature(draft),
            'mode': 'prepared' if preparation else 'direct', 'catalog': story_catalog(self.catalog),
            'constraints': common.get('prepared_constraints', []),
            'refs': [(str(ref), hashlib.sha256(ref.read_bytes()).hexdigest()) for ref in refs]}
        def digest(value):
            return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        key = digest(identity)
        self.file = studio.project_path(pid)/'screenplay-work'/f'{key}.json'
        self.file.parent.mkdir(exist_ok=True)
        saved = _read(self.file)
        if saved.get('key') != key:
            # Adopt only the exact verifiable legacy request, never a nearby
            # project/story. Leave the old checkpoint intact for rollback.
            legacy_identity = {**identity, 'version': 1, 'catalog': self.catalog}
            legacy_identity.pop('constraints')
            legacy_key = digest(legacy_identity)
            legacy = _read(self.file.with_name(f'{legacy_key}.json'))
            if legacy.get('key') == legacy_key:
                saved = {**legacy, 'version': VERSION, 'key': key, 'adopted_from': legacy_key}
        self.state = saved if saved.get('key') == key else {
            'version': VERSION, 'key': key, 'outline': None, 'scenes': {}, 'errors': {}, 'attempts': {}}
        self.state['story_contract'] = identity
        for field in ('scenes', 'errors', 'attempts'):
            if not isinstance(self.state.get(field), dict):
                self.state[field] = {}
        self.scene_model = SceneScript if preparation else DirectSceneScript
        self.batch_model = SceneScripts if preparation else DirectSceneScripts
        if self.state.get('adopted_from') and not self.file.exists():
            self.save()

    def save(self):
        write_json(self.file, self.state)

    def validate_outline(self, outline):
        validate_locations(outline.shots)
        for slot in outline.shots:
            if (self.draft.renderer == 'unity' and self.sets and not self.state.get('outline')
                    and slot.standard_set == 'none' and slot.setting_type is None):
                raise ValueError('Classify the custom location as outdoor, indoor or abstract')
            if slot.standard_set not in (None, 'none') and slot.standard_set not in self.sets:
                raise ValueError('Choose a registered standard set or none')
            if self.sets and not self.state.get('outline') and (not slot.location_id or not slot.standard_set):
                raise ValueError('Supply location_id and standard_set for each new shot')
        ids = [scene.id for scene in outline.shots]
        if len(ids) != len(set(ids)):
            raise ValueError('Outline scene IDs must be unique.')
        intervals = self.contract.get('intervals', [])
        if intervals and len(intervals) != len(ids):
            raise ValueError('Keep exactly one scene for every requested timeline interval.')
        used = set()
        speech = []
        for scene in outline.shots:
            if scene.source not in self.draft.prompt:
                raise ValueError(f'{scene.id}: source must be copied exactly from the prompt.')
            if len(set(scene.section_ids)) != len(scene.section_ids) or any(
                    not 0 <= i < len(self.sections) for i in scene.section_ids):
                raise ValueError(f'{scene.id}: use existing source_sections indices, without duplicates.')
            if scene.source not in self.source(scene):
                raise ValueError(f'{scene.id}: source_sections must contain the scene source excerpt.')
            if len(set(scene.requirement_ids)) != len(scene.requirement_ids):
                raise ValueError(f'{scene.id}: duplicate requirement IDs.')
            if set(scene.requirement_ids)-set(self.requirements):
                raise ValueError(f'{scene.id}: unknown prepared requirement IDs.')
            used.update(scene.requirement_ids)
            speech.extend(scene.speech_ids)
        if used != set(self.requirements):
            raise ValueError('Outline omitted prepared requirements: '+str(sorted(set(self.requirements)-used)))
        if speech != list(range(len(self.speech))):
            raise ValueError('Assign every speech_catalog index exactly once in original order.')
        if outline.unsupported:
            raise ValueError('Chưa thể dựng đầy đủ yêu cầu: '+'; '.join(outline.unsupported))
        for scene, (start, end) in zip(outline.shots, self.schedule(outline)):
            for speech_id in scene.speech_ids:
                if speech_id in self.windows:
                    a, b = self.windows[speech_id]
                    if not start <= a < b <= end:
                        raise ValueError(f'{scene.id}: assign timed dialogue to its matching timeline interval.')

    def source(self, slot):
        return '\n\n'.join(self.sections[i] for i in slot.section_ids)

    def schedule(self, outline):
        intervals = self.contract.get('intervals', [])
        if intervals:
            return [(float(a), float(b)) for a, b in intervals]
        weights = [scene.estimated_seconds for scene in outline.shots]
        total = self.contract.get('duration') or sum(weights)
        bounds = self.contract.get('duration_range')
        if bounds:
            total = min(bounds[1], max(bounds[0], total))
        if not 0 < total <= 3600:
            raise ValueError('Estimated timeline must fit 0..3600 seconds; never truncate the story.')
        cursor, result = 0., []
        for index, weight in enumerate(weights):
            end = total if index == len(weights)-1 else cursor+total*weight/sum(weights)
            if round(end*(outline.fps or self.draft.fps)) <= round(cursor*(outline.fps or self.draft.fps)):
                raise ValueError('Each outlined scene needs at least one output frame.')
            result.append((cursor, end))
            cursor = end
        return result

    def outline(self):
        if self.state.get('outline'):
            value = StoryOutline.model_validate(self.state['outline'])
            self.validate_outline(value)
            return value
        from . import studio
        progress(self.pid, 'screenplay', 0, 1, 'Đang lập dàn ý ngắn')
        studio.save_project(self.pid, planning_detail='Đang lập dàn ý ngắn; timeline và đường dẫn do tool điền')
        value = self.planner(self.pid, self.draft, self.root, StoryOutline,
            {'prompt': self.draft.prompt, 'required_timeline': self.contract,
             'source_sections': [{'id': i, 'heading': text[:160]} for i, text in enumerate(self.sections)],
             'standard_sets': self.sets, 'prepared_requirements': self.catalog, 'speech_catalog': self.speech,
             'preferred_voice_id': self.draft.voice_id,
             'preferred_voice_rate': self.draft.rate,
             'voice_mode': self.draft.voice_mode, 'output_defaults': self.common['output_defaults'],
             'support_assets': support_assets(self.common, self.draft)},
            OUTLINE + """
For Unity classify the physical location in setting_type (outdoor, indoor or abstract).
Keep that choice stable across inserts and cutaways. Choose the closest standard set as base,
add only what the story needs. countryside provides an open valley with a 100 x 72 x 64 m
empty stage for large custom structures, villages and routes. Use room or studio for interiors.
When standard_sets is populated, give each physical location a stable location_id. Choose ONE
standard_set from the supplied keys by story setting, repeating both fields on every return to
that place, including inserts. street = town road, park = garden/path, room = home interior,
workshop = tabletop mechanisms, studio = seamless science/abstract stage. Use none only for a
custom world, incompatible scale or a prepared complete environment. These sets already supply
ground and background. Retain all story-specific prepared elements. For none outdoors the compiler adds grass and distant hills below the lowest
topic bounds. Align independent supports. Without sets return null for standard_set.
""", 'screenplay-outline', self.validate_outline, images=self.images)
        self.validate_outline(value)
        self.state['outline'] = value.model_dump(mode='json')
        self.save()
        return value

    def compile_scene(self, outline, index, script):
        slot = outline.shots[index]
        if script.scene_id != slot.id:
            raise ValueError('Scene response must use its requested scene_id.')
        start, end = self.schedule(outline)[index]
        elements = []
        if self.preparation:
            ids = [element.requirement_id for element in script.elements]
            if len(ids) != len(set(ids)) or set(ids) != set(slot.requirement_ids):
                raise ValueError(f'{slot.id}: include exactly the outlined requirement_ids.')
            for element in script.elements:
                row = self.requirements[element.requirement_id]
                elements.append(GeometryElement(id=row.id, label=row.label, source=row.source, role=row.role,
                    construction='asset', requirement_id=row.id, count=row.count, rigged=bool(row.rigs),
                    asset_paths=sorted({obj.asset for obj in row.objects if obj.kind == 'model'}),
                    appearance=element.appearance or row.label, parts=element.parts))
        else:
            elements = [GeometryElement(**element.model_dump(), construction='geometry') for element in script.elements]
        if slot.speech_ids:
            lines = [NarrationLine(text=self.speech[i]) for i in slot.speech_ids]
            if script.narration:
                if [line.text for line in script.narration] != [line.text for line in lines]:
                    raise ValueError('Keep assigned dialogue exact; the app handles its timestamps.')
                lines = script.narration
        else:
            lines = script.narration
        weights = [max(1, len(line.text.split())) for line in lines]
        cues, cursor = [], start
        voices = {voice['id'] for voice in self.common.get('voices', [])}
        for position, line in enumerate(lines):
            voice = line.voice_id or self.draft.voice_id
            if line.voice_id and voice not in voices:
                raise ValueError('Narration voice must be among supplied voices.')
            cue_end = end if position == len(lines)-1 else cursor+(end-cursor)*weights[position]/sum(weights[position:])
            a, b = self.windows.get(slot.speech_ids[position], (cursor, cue_end)) if slot.speech_ids else (cursor, cue_end)
            if not start <= a < b <= end:
                raise ValueError(f'{slot.id}: assigned dialogue belongs in its specified timeline interval.')
            cues.append({'start': a, 'end': b, 'text': line.text, 'voice_id': voice,
                         'rate': self.draft.rate if line.rate is None else line.rate, 'audio': None})
            cursor = b
        shot = ShotBrief(title=slot.title, location_id=slot.location_id, standard_set=slot.standard_set, setting_type=slot.setting_type, start=start, end=end, setting=script.setting,
            actions=script.actions, animate=bool(script.actions), narration=cues, elements=elements,
            direction=script.direction)
        check_inventory(SimpleNamespace(shots=[shot], captions=outline.captions), self.draft.prompt)
        self.events(script.effects, start, end, SoundCue, 'kind')
        self.events(script.music_cues, start, end, MusicCue, 'style')
        return shot

    @staticmethod
    def events(events, start, end, model, discriminator):
        result = []
        previous = start
        for event in events:
            a = start+(end-start)*event.start_fraction
            b = start+(end-start)*event.end_fraction
            if a >= b or (model is MusicCue and a < previous):
                raise ValueError('Scene audio intervals must be ordered and non-overlapping for music.')
            result.append(model(start=a, end=b, volume=event.volume,
                                **{discriminator: getattr(event, discriminator)}))
            previous = b
        return result

    def run(self):
        from . import studio
        outline = self.outline()
        accepted, errors = {}, self.state['errors']
        for index, slot in enumerate(outline.shots):
            try:
                script = self.scene_model.model_validate(self.state['scenes'][slot.id])
                self.compile_scene(outline, index, script)
                accepted[slot.id] = script
            except (ValueError, KeyError):
                self.state['scenes'].pop(slot.id, None)
        if self.state.pop('exhausted', False):
            self.state['attempts'] = {}
        budget = 1+(self.draft.max_repair_attempts if self.draft.auto_repair else 0)
        global_rules = self.draft.prompt
        for slot in outline.shots:
            global_rules = global_rules.replace(self.source(slot), '', 1)
        if self.preparation is None:
            global_rules = self.draft.prompt
        while len(accepted) < len(outline.shots):
            checkpoint(self.pid)
            pending = [slot for slot in outline.shots if slot.id not in accepted]
            eligible = [slot for slot in pending if self.state['attempts'].get(slot.id, 0) < budget]
            if not eligible:
                self.state['exhausted'] = True
                self.save()
                raise ValueError('Đã giữ các cảnh hợp lệ; kịch bản còn lỗi: '+'; '.join(
                    f'{slot.title}: {errors.get(slot.id, "chưa có kết quả")}' for slot in pending))
            batch = eligible[:4]
            requested = {slot.id for slot in batch}
            for slot in batch:
                self.state['attempts'][slot.id] = self.state['attempts'].get(slot.id, 0)+1
            self.save()
            done = len(accepted)
            detail = f'Kịch bản: đã giữ {done}/{len(outline.shots)} cảnh; xử lý '+', '.join(slot.title for slot in batch)
            progress(self.pid, 'screenplay', done, len(outline.shots), detail)
            studio.save_project(self.pid, planning_detail=detail)
            required = set().union(*(set(slot.requirement_ids) for slot in batch))
            task = {'prompt': global_rules, 'scenes': [{**slot.model_dump(mode='json'),
                     'source': self.source(slot)} for slot in batch],
                'style': outline.style, 'characters': outline.characters,
                'prepared_requirements': [row for row in self.catalog if row['id'] in required],
                'speech_catalog': {i: self.speech[i] for slot in batch for i in slot.speech_ids},
                'voices': self.common.get('voices', []), 'preferred_voice_id': self.draft.voice_id,
                'preferred_voice_rate': self.draft.rate, 'voice_mode': self.draft.voice_mode,
                'constraints': self.common.get('prepared_constraints', []),
                'repair_feedback': {slot.id: errors[slot.id] for slot in batch if slot.id in errors}}
            retry = max(self.state['attempts'][slot.id]-1 for slot in batch)
            if retry:
                task['repair_feedback'] = {'repair_attempt': retry, 'errors': task['repair_feedback']}
                task['previous_invalid_scenes'] = {slot.id: self.state.get('invalid', {}).get(slot.id)
                                                    for slot in batch}

            def capture(raw):
                payload = json.loads(raw)
                rows = payload.get('scenes', []) if isinstance(payload, dict) else []
                if not isinstance(rows, list):
                    raise ValueError('Expected scenes array.')
                ids = Counter(row.get('scene_id') for row in rows if isinstance(row, dict)
                              and isinstance(row.get('scene_id'), str))
                for row in rows:
                    identifier = row.get('scene_id') if isinstance(row, dict) else None
                    if not isinstance(identifier, str) or identifier not in requested or ids[identifier] != 1:
                        continue
                    try:
                        script = self.scene_model.model_validate(row)
                        index = next(i for i, slot in enumerate(outline.shots) if slot.id == identifier)
                        self.compile_scene(outline, index, script)
                        accepted[identifier] = script
                        self.state['scenes'][identifier] = script.model_dump(mode='json')
                        errors.pop(identifier, None)
                        self.state.setdefault('invalid', {}).pop(identifier, None)
                    except ValueError as exc:
                        errors[identifier] = str(exc)[:3000]
                        self.state.setdefault('invalid', {})[identifier] = row
                    self.save()
                for identifier in requested-set(accepted):
                    errors.setdefault(identifier, 'Scene omitted, duplicated or invalid in the previous response.')
                self.save()

            def valid(value):
                if requested-set(accepted):
                    raise ValueError('; '.join(errors.get(i, 'Missing scene') for i in requested-set(accepted)))
            stage = 'screenplay-scenes-'+'-'.join(slot.id for slot in batch)
            if len(stage) > 64:
                stage = 'screenplay-scenes-'+hashlib.sha256(stage.encode()).hexdigest()[:16]
            try:
                value = self.planner(self.pid, self.draft, self.root, self.batch_model, task, SCENES,
                    stage, valid,
                    images=self.images, attempts=1, on_response=capture)
                if requested-set(accepted):
                    capture(value.model_dump_json())
                valid(value)
            except ValueError as exc:
                for identifier in requested-set(accepted):
                    errors.setdefault(identifier, str(exc)[:3000])
                self.save()
        shots, effects, music = [], [], []
        for index, slot in enumerate(outline.shots):
            script = accepted[slot.id]
            shot = self.compile_scene(outline, index, script)
            shots.append(shot)
            effects.extend(self.events(script.effects, shot.start, shot.end, SoundCue, 'kind'))
            music.extend(self.events(script.music_cues, shot.start, shot.end, MusicCue, 'style'))
        plan = VideoPlan(title=outline.title, project_name=outline.project_name, style=outline.style, characters=outline.characters,
            duration=shots[-1].end, shots=shots, fps=outline.fps or self.draft.fps,
            width=outline.width or self.draft.width, height=outline.height or self.draft.height,
            captions=outline.captions, font=self.common.get('default_font'),
            music=self.draft.music or outline.music, music_style=outline.music_style,
            music_cues=music, effects=effects, voice_volume=self.draft.voice_volume,
            music_volume=self.draft.music_volume, duck_music=self.draft.duck_music,
            warnings=outline.warnings, unsupported=outline.unsupported)
        normalize_inventory(plan)
        check_contract(plan, self.contract)
        self.validate(plan)
        progress(self.pid, 'screenplay', len(shots), len(shots), 'Đã hoàn tất và lưu từng cảnh kịch bản')
        return plan


def plan_screenplay(pid, draft, root, common, contract, planner, validate, preparation=None, images=None):
    return ScreenplaySession(pid, draft, root, common, contract, planner, validate, preparation, images).run()
