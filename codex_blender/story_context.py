"""Story-level retrieval, independent of generated audio caches and mesh internals."""
import re


def story_catalog(catalog):
    """Geometry edits belong to layout contracts, not to the approved story key."""
    return sorted(({key: value for key, value in row.items() if key != 'components'}
                   for row in catalog), key=lambda row: row['id'])


def support_assets(common, draft):
    """Keep imported audio choices and explicit selections, omit disposable cache listings.

    This does not delete or change cached audio. Fonts are resolved by local code;
    StoryOutline has no font field. Exact cache filenames remain selectable.
    """
    selected = {str(value).replace('\\', '/').casefold() for value in
                [draft.music, draft.voice_file, *draft.selected_assets] if value}
    prompt = draft.prompt.casefold().replace('\\', '/')
    result = []
    for row in common.get('support_assets', []):
        path = row['path'].replace('\\', '/')
        normalized = path.casefold()
        if row.get('kind') != 'audio':
            continue
        explicit = (normalized in selected or normalized in prompt
                    or (row.get('name') and row['name'].casefold() in prompt))
        cache = (normalized.startswith('audio-generated/') or bool(re.fullmatch(
            r'voices/(?:cue-[0-9a-f]{24}(?:-natural-\d+-(?:sentence|paragraph)|-\d+)?'
            r'|tts-[0-9a-f]{32})\.(?:mp3|wav)', normalized)))
        if explicit or not cache:
            result.append(row)
    return result
