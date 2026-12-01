from pathlib import Path
p=Path('codex_blender/audio.py');s=p.read_text(encoding='utf-8');old='sidechaincompress=threshold=0.02:ratio=8:attack=15:release=300';new='sidechaincompress=threshold=0.003:ratio=12:attack=5:release=450:makeup=1';assert old in s;s=s.replace(old,new);p.write_text(s,encoding='utf-8')
p=Path('.cache/pitch_music_plus5.py');s=p.read_text(encoding='utf-8');s=s.replace("output=job/'video.bad-guy-pitch-plus5.mp4'","output=job/'video.bad-guy-pitch-plus5-ducked.mp4'")
s=s.replace("command[i]=';'.join(chains)","command[i]=';'.join(chains)\n  assert 'sidechaincompress=threshold=0.003:ratio=12' in command[i]")
s=s.replace("backup=job/'video.before-pitch-plus5.mp4'","backup=job/'video.before-strong-ducking.mp4'")
s=s.replace("print('DONE: music pitch +5%, same tempo, unchanged video, decoded successfully')","print('DONE: stronger ducking enabled, music pitch +5%, unchanged video, full decode verified')")
Path('.cache/remix_strong_ducking.py').write_text(s,encoding='utf-8')
