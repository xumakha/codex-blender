"""Pure port of FrameStudioTimeline.Value, shared by non-Unity renderers and tests (no bpy)."""


def value_at(data, prop, at):
    """Linear vectors/numbers between keys that set prop, stepped visibility, held before/after."""
    previous = data.get(prop)
    previous_at = 0.0
    for key in sorted(data.get('keyframes') or [], key=lambda k: k['time']):
        value = key.get(prop)
        if value is None:
            continue
        next_at = key['time']
        if next_at <= at:
            previous, previous_at = value, next_at
            continue
        if previous is None:
            return None
        if prop == 'visible':
            return previous
        f = min(1.0, max(0.0, (at-previous_at)/max(1e-6, next_at-previous_at)))
        if isinstance(value, list):
            return [a+(b-a)*f for a, b in zip(previous, value)]
        return previous+(value-previous)*f
    return previous
