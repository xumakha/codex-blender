import json
from pathlib import Path
from codex_blender.audio import encode_video
root=Path.cwd()
job=root/'outputs/b21b7c9c05324520bbb27ca8d1cee404'
spec=json.loads((job/'scene.json').read_text(encoding='utf-8'))
assets=Path(json.loads((root/'studio-data/settings.json').read_text(encoding='utf-8'))['assets_directory'])
spec.update(audio=None,music_cues=[],duck_music=False,voice_volume=1.3,music_volume=.03)
encode_video(job,spec,assets,source_video=job/'video.mp4',output=job/'video.bad-guy.mp4')
(job/'video.bad-guy.mp4').replace(job/'video.mp4')
print('DONE: replaced complete audio with original voice stems + Bad guy only')
