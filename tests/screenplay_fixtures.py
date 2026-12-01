"""Translate existing integration story fixtures into the staged planner protocol."""
from codex_blender.screenplay_planning import StoryOutline, SceneScripts, DirectSceneScripts


def screenplay_value(plan, prompt, task, stage):
    if stage == 'screenplay-outline':
        data = {key: getattr(plan, key) for key in ('title', 'project_name', 'style', 'characters', 'captions',
            'music', 'music_style', 'fps', 'width', 'height', 'unsupported', 'warnings')}
        data['shots'] = [{'id': f'scene_{i+1:02d}', 'title': shot.title, 'source': prompt[:1500],
            'section_ids': [0], 'goal': shot.setting,
            'requirement_ids': [e.requirement_id for e in shot.elements if e.requirement_id],
            'speech_ids': [], 'estimated_seconds': shot.end-shot.start} for i, shot in enumerate(plan.shots)]
        return StoryOutline.model_validate(data)
    direct = not any(e.requirement_id for shot in plan.shots for e in shot.elements)
    scenes = []
    for requested in task['scenes']:
        shot = plan.shots[int(requested['id'].rsplit('_', 1)[1])-1]
        elements = [e.model_dump(exclude={'construction', 'requirement_id', 'asset_paths'}) if direct else {
            'requirement_id': e.requirement_id, 'appearance': e.appearance,
            'parts': [part.model_dump() for part in e.parts]} for e in shot.elements]
        scenes.append({'scene_id': requested['id'], 'setting': shot.setting, 'actions': shot.actions,
            'narration': [{'text': cue.text, 'voice_id': cue.voice_id, 'rate': cue.rate} for cue in shot.narration],
            'elements': elements})
    return (DirectSceneScripts if direct else SceneScripts)(scenes=scenes)


def screenplay_result(plan, draft, task, stage, validate, options):
    value = screenplay_value(plan, draft.prompt, task, stage)
    if options.get('on_response'):
        options['on_response'](value.model_dump_json())
    if validate:
        validate(value)
    return value
