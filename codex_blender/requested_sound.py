"""Explicit, prompt-scoped foley, scheduled after speech establishes shot timings."""
import hashlib
import json

from pydantic import Field, model_validator

from .models import Model, SoundCue


class RequestedEffect(Model):
    shot: int = Field(ge=0)
    start: float = Field(ge=0, lt=1)
    end: float = Field(gt=0, le=1)
    kind: SoundCue.model_fields['kind'].annotation
    volume: float = Field(default=.15, ge=0, le=1)

    @model_validator(mode='after')
    def interval(self):
        if self.end <= self.start:
            raise ValueError('Requested sound must have a positive interval')
        return self


class RequestedSounds(Model):
    prompt_hash: str = Field(pattern=r'^[0-9a-f]{64}$')
    source: str = Field(min_length=1)
    effects: list[RequestedEffect] = Field(max_length=100)


def prompt_hash(prompt):
    return hashlib.sha256(prompt.strip().encode('utf-8')).hexdigest()


def manifest_path(root, prompt):
    return root / 'audio-requests' / (prompt_hash(prompt) + '.json')


def requested_effects(spec, root):
    """Only an authored request for this exact prompt can enable incidental audio.

    Fractions refer to the final, speech-paced shots, never estimated durations.
    Legacy effects remain subject to the existing default audio policy.
    """
    if spec.get('audio_mode') == 'music_only' or not spec.get('prompt', '').strip():
        return []
    path = manifest_path(root, spec['prompt'])
    if not path.is_file():
        return []
    request = RequestedSounds.model_validate_json(path.read_text(encoding='utf-8'))
    if request.prompt_hash != prompt_hash(spec['prompt']):
        raise ValueError('Sound request belongs to a different prompt')
    shots = spec.get('shots', [])
    cues = []
    folder = root / 'audio-generated'
    folder.mkdir(exist_ok=True)
    from .sounddesign import write_sound
    for event in request.effects:
        if event.shot >= len(shots):
            raise ValueError(f'Requested sound shot {event.shot + 1} does not exist')
        shot = shots[event.shot]
        span = shot['end'] - shot['start']
        start = shot['start'] + span * event.start
        end = min(spec['duration'], shot['start'] + span * event.end)
        if end <= start:
            raise ValueError('Requested sound falls outside the video timeline')
        identity = json.dumps([event.kind, round(end - start, 6), 1])
        key = hashlib.sha256(identity.encode()).hexdigest()[:24]
        audio = folder / f'requested-{key}.wav'
        if not audio.is_file() or audio.stat().st_size <= 44:
            write_sound(audio, event.kind, end - start)
        cues.append(SoundCue(start=start, end=end, kind=event.kind,
                            volume=event.volume, audio=audio.relative_to(root).as_posix()))
    return cues
