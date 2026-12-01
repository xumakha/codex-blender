from pathlib import Path
import json, shutil
from codex_blender.audio import encode_video
root=Path.cwd()
html=root/'codex_blender/web/index.html'
s=html.read_text(encoding='utf-8')
start=s.index('<p class="helper">Nghe thử dùng mức % đang chọn.')
end=s.index('<p class="helper">Nhạc ngắn',start)
s=s[:start]+'<p class="helper">Nghe thử dùng mức % đang chọn. Mặc định nhạc nền 3%, voice 125%; nhạc phát đều để lời đọc rõ ràng. Có thể chỉnh âm lượng theo từng file.</p>'+s[end:]
html.write_text(s,encoding='utf-8')
settings=json.loads((root/'studio-data/settings.json').read_text(encoding='utf-8'))
assets=Path(settings['assets_directory'])
track=max((assets/'music').glob('*.mp3'),key=lambda p:p.stat().st_mtime)
changes=dict(music=track.relative_to(assets).as_posix(),voice_volume=1.3,music_volume=.03,duck_music=False)
pref=root/'studio-data/preferences.json'
p=json.loads(pref.read_text(encoding='utf-8'));p['video'].update(changes)
pref.write_text(json.dumps(p,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
project=root/'studio-data/projects/9af85c89b2844bb3bac2de5ca2d2b53d/project.json'
p=json.loads(project.read_text(encoding='utf-8'));p['draft'].update(changes)
if isinstance(p['draft'].get('scene'),dict):p['draft']['scene'].update(changes)
project.write_text(json.dumps(p,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
job=root/'outputs/b21b7c9c05324520bbb27ca8d1cee404'
spec=json.loads((job/'scene.json').read_text(encoding='utf-8'))
shutil.copy2(job/'scene.json',job/'scene.before-music-fix.json')
spec.update(changes);spec['music_cues']=[]
encode_video(job,spec,assets,source_video=job/'video.mp4',output=job/'video.music-fixed.mp4')
shutil.copy2(job/'video.mp4',job/'video.before-music-fix.mp4')
(job/'video.music-fixed.mp4').replace(job/'video.mp4')
(job/'scene.json').write_text(json.dumps(spec,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
print('Updated music:',changes['music'])
