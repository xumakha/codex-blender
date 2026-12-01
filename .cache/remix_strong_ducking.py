from pathlib import Path
import json, shutil, subprocess
from unittest.mock import patch
import imageio_ffmpeg
from codex_blender.audio import encode_video
root=Path.cwd();job=root/'outputs/b21b7c9c05324520bbb27ca8d1cee404'
spec=json.loads((job/'scene.json').read_text(encoding='utf-8'))
assets=Path(json.loads((root/'studio-data/settings.json').read_text(encoding='utf-8'))['assets_directory'])
spec['duck_music']=True
run=subprocess.run
modified=[]
def pitch_music(command,**kwargs):
 command=list(command)
 if '-filter_complex' in command:
  i=command.index('-filter_complex')+1
  # The music chain alone has the configured music gain and m0 output.
  chains=command[i].split(';')
  for n,chain in enumerate(chains):
   if chain.endswith('[m0]'):
    chains[n]=chain.replace('aresample=48000,','aresample=48000,asetrate=50400,aresample=48000,atempo=0.952380952381,',1)
    modified.append(True)
  command[i]=';'.join(chains)
  assert 'sidechaincompress=threshold=0.003:ratio=12' in command[i]
 return run(command,**kwargs)
output=job/'video.bad-guy-pitch-plus5-ducked.mp4'
with patch('codex_blender.audio.subprocess.run',side_effect=pitch_music):
 encode_video(job,spec,assets,source_video=job/'video.mp4',output=output)
assert modified
ff=imageio_ffmpeg.get_ffmpeg_exe()
hashes=[subprocess.check_output([ff,'-v','error','-i',str(f),'-map','0:v:0','-c','copy','-f','hash','-hash','sha256','-']) for f in (job/'video.mp4',output)]
assert hashes[0]==hashes[1]
run([ff,'-v','error','-i',str(output),'-f','null','-'],check=True)
backup=job/'video.before-strong-ducking.mp4'
if not backup.exists():shutil.copy2(job/'video.mp4',backup)
shutil.copy2(output,job/'video.mp4')
(job/'pitch-plus5-recipe.json').write_text(json.dumps({'source_music':spec['music'],'pitch_ratio':1.05,'tempo_ratio':1,'duck_music':True,'voice_volume':spec['voice_volume'],'music_volume':spec['music_volume'],'output':output.name},ensure_ascii=False,indent=2),encoding='utf-8')
print('DONE: stronger ducking enabled, music pitch +5%, unchanged video, full decode verified')
