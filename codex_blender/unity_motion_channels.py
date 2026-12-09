"""Bounded motion channels for planner output; renderers still receive ordinary keys.

Linear channels are lossless. Optional smooth channels bake a quintic ease locally,
keeping every authored cue and endpoint, without asking the planner for inbetweens.
"""
import logging
from copy import deepcopy
from typing import Literal

from pydantic import Field, create_model, model_validator

from .models import Model, Number, MAX_DURATION, Keyframe, NodeTrack
from .unity_planner import Placement, Label, UnityLayout, UnityLayouts


VECTOR_CHANNELS = ('location', 'rotation', 'scale')
CHANNELS = (*VECTOR_CHANNELS, 'visible', 'opacity')
# Homogeneous numeric rows work with the CLI's strict JSON schema. Time bounds
# and the value domains are checked below, rather than applied to every column.
VectorRow = tuple[Number, Number, Number, Number]
ScalarRow = tuple[Number, Number]


class MotionChannels(Model):
    location: list[VectorRow] = Field(default_factory=list, max_length=100)
    rotation: list[VectorRow] = Field(default_factory=list, max_length=100)
    scale: list[VectorRow] = Field(default_factory=list, max_length=100)
    visible: list[ScalarRow] = Field(default_factory=list, max_length=100)
    opacity: list[ScalarRow] = Field(default_factory=list, max_length=100)
    holds: list[Number] = Field(default_factory=list, max_length=100)
    easing: Literal['linear', 'smooth'] = 'linear'

    @model_validator(mode='after')
    def valid_channels(self):
        times = set()
        for name in (*CHANNELS, 'holds'):
            rows = getattr(self, name)
            clock = rows if name == 'holds' else [row[0] for row in rows]
            if any(not 0 <= t <= MAX_DURATION for t in clock):
                raise ValueError('Motion times must be shot-local seconds in 0..3600.')
            if any(b <= a for a, b in zip(clock, clock[1:])):
                raise ValueError(f'{name}: motion times must be strictly increasing, without duplicates.')
            times.update(clock)
        if len(times) > 100:
            raise ValueError('A motion track may contain at most 100 distinct authored times.')
        if any(any(v <= 0 for v in row[1:]) for row in self.scale):
            raise ValueError('Animated scales must remain positive; use visibility for assembly.')
        if any(row[1] not in (0, 1) for row in self.visible):
            raise ValueError('Visibility values must be 0 or 1.')
        if any(not 0 <= row[1] <= 1 for row in self.opacity):
            raise ValueError('Opacity must be in 0..1.')
        return self

    def keyframes(self):
        keys = {time: {'time': time} for time in self.holds}
        for name in CHANNELS:
            for time, *values in getattr(self, name):
                value = tuple(values) if name in VECTOR_CHANNELS else values[0]
                keys.setdefault(time, {'time': time})[name] = bool(value) if name == 'visible' else value
        if self.easing == 'smooth':
            segments = [(name, a, b) for name in (*VECTOR_CHANNELS, 'opacity')
                        for a, b in zip(getattr(self, name), getattr(self, name)[1:])
                        if a[1:] != b[1:]]
            # Eight subdivisions at most, with a hard global per-track key cap.
            divisions = min(8, 1+(100-len(keys))//len(segments)) if segments else 1
            if segments and divisions == 1:
                # Keep the authored cues; report that this track renders linearly.
                logging.getLogger(__name__).warning(
                    'Smooth easing skipped: %d authored times leave no room for inbetweens.', len(keys))
            for name, a, b in segments:
                for i in range(1, divisions):
                    fraction = i/divisions
                    time = a[0]+(b[0]-a[0])*fraction
                    if name in keys.get(time, {}):
                        continue  # Preserve every explicit contact/peak cue exactly.
                    weight = fraction**3*(fraction*(fraction*6-15)+10)
                    values = tuple(x+(y-x)*weight for x, y in zip(a[1:], b[1:]))
                    keys.setdefault(time, {'time': time})[name] = values if name in VECTOR_CHANNELS else values[0]
        return [Keyframe.model_validate(keys[time]) for time in sorted(keys)]

    @classmethod
    def from_keyframes(cls, keys):
        channels = {name: [] for name in (*CHANNELS, 'holds')}
        for key in keys:
            populated = False
            for name in CHANNELS:
                value = getattr(key, name)
                if value is not None:
                    values = value if name in VECTOR_CHANNELS else (int(value) if name == 'visible' else value,)
                    channels[name].append((key.time, *values))
                    populated = True
            if not populated:
                channels['holds'].append(key.time)
        return cls.model_validate(channels)


def _channel_model(name, original):
    fields = {key: (field.annotation, deepcopy(field)) for key, field in original.model_fields.items()
              if key != 'keyframes'}
    return create_model(name, __base__=Model, **fields,
                        motion=(MotionChannels, Field(default_factory=MotionChannels)))


ChannelPlacement = _channel_model('ChannelPlacement', Placement)
ChannelLabel = _channel_model('ChannelLabel', Label)
ChannelNodeTrack = _channel_model('ChannelNodeTrack', NodeTrack)


class ChannelUnityLayout(UnityLayout):
    placements: list[ChannelPlacement] = Field(min_length=1, max_length=60)
    node_tracks: list[ChannelNodeTrack] = Field(default_factory=list, max_length=150)
    labels: list[ChannelLabel] = Field(default_factory=list, max_length=20)


class ChannelUnityLayouts(Model):
    shots: list[ChannelUnityLayout] = Field(min_length=1, max_length=60)


def expand_layout(value):
    if isinstance(value, ChannelUnityLayouts):
        return UnityLayouts(shots=[expand_layout(shot) for shot in value.shots])
    data = value.model_dump(mode='json')
    for group in ('placements', 'node_tracks', 'labels'):
        for row, source in zip(data[group], getattr(value, group)):
            row.pop('motion')
            row['keyframes'] = [key.model_dump(mode='json') for key in source.motion.keyframes()]
    return UnityLayout.model_validate(data)


def compact_layout(value):
    """Offline replay/diagnostics; never rewrites existing saved layouts."""
    if isinstance(value, UnityLayouts):
        return ChannelUnityLayouts(shots=[compact_layout(shot) for shot in value.shots])
    data = value.model_dump(mode='json')
    for group in ('placements', 'node_tracks', 'labels'):
        for row, source in zip(data[group], getattr(value, group)):
            row.pop('keyframes')
            row['motion'] = MotionChannels.from_keyframes(source.keyframes).model_dump(mode='json')
    return ChannelUnityLayout.model_validate(data)


INSTRUCTIONS = '''
The output schema uses motion CHANNELS instead of expanded keyframes for placements,
node_tracks and labels. Each location/rotation/scale row is [time,x,y,z]; visible and
opacity rows are [time,value]. Times are strictly increasing SHOT-LOCAL seconds.
visible uses 0 or 1. Empty arrays mean no keys in that channel. holds is normally [].
Use easing="smooth" for eased gestures and pose transitions: the app bakes bounded
quintic inbetweens while preserving every explicit cue and contact pose. Use "linear"
for constant-speed travel, rotors, flow and precise mechanical timing. Each channel
can have its own cue times. Never replace a walk with rigid root sliding.
Rotation values are continuous Euler degrees interpolated per axis: to turn from 350 to 10
write 370 (never wrap back to 0..360); a full turn is an explicit 0 -> 360 change.
At most 100 distinct authored times per track. Keep positive scales; reveal rigid
parts with visible rather than growing them from zero. Do not emit baked inbetweens.
All geometry, rig axes, action bindings, camera and lighting contracts still apply.
'''
