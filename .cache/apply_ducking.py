from pathlib import Path
import json, shutil, subprocess
import imageio_ffmpeg
from codex_blender.audio import encode_video
root=Path.cwd();job=root/'outputs/b21b7c9c05324520bbb27ca8d1cee404'
def save(p,s):p.write_text(json.dumps(s,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
p=root/'studio-data/preferences.json';s=json.loads(p.read_text(encoding='utf-8'));s['video']['duck_music']=True;save(p,s)
p=root/'studio-data/projects/9af85c89b2844bb3bac2de5ca2d2b53d/project.json';s=json.loads(p.read_text(encoding='utf-8'));s['draft']['duck_music']=True
if isinstance(s['draft'].get('scene'),dict):s['draft']['scene']['duck_music']=True
save(p,s)
p=job/'scene.json';spec=json.loads(p.read_text(encoding='utf-8'));spec['duck_music']=True
backup=job/'video.before-ducking.mp4'
if not backup.exists():shutil.copy2(job/'video.mp4',backup)
with (root/'.cache/ducking-encode.log').open('w') as log:
 import contextlib
 with contextlib.redirect_stderr(log):
  encode_video(job,spec,Path(json.loads((root/'studio-data/settings.json').read_text(encoding='utf-8'))['assets_directory']),source_video=job/'video.mp4',output=job/'video.ducked.mp4')
(job/'video.ducked.mp4').replace(job/'video.mp4');save(p,spec)
ff=imageio_ffmpeg.get_ffmpeg_exe()
hashes=[subprocess.check_output([ff,'-v','error','-i',str(f),'-map','0:v:0','-c','copy','-f','hash','-hash','sha256','-']) for f in (backup,job/'video.mp4')]
assert hashes[0]==hashes[1]
subprocess.run([ff,'-v','error','-i',str(job/'video.mp4'),'-f','null','-'],check=True)
print('Ducking enabled; remixed video verified; picture unchanged.')
