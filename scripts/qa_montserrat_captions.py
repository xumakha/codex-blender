"""Render uppercase Montserrat karaoke and test local alignment against real Vietnamese TTS."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import imageio_ffmpeg
from codex_blender import audio, captions, config
from codex_blender.caption_alignment import ensure_words


async def main():
    folder = config.OUTPUTS / ('montserrat-qa-' + str(time.time_ns()))
    folder.mkdir(parents=True)
    text = 'Xin chào! Chúc bạn một ngày thật vui vẻ.'
    speech = folder / 'speech.mp3'
    await audio.synthesize(text, 'vi-VN-NamMinhNeural', 0, speech, word_timing=True)
    source_words = captions.load_words(speech)
    source = folder / 'voice-without-timings.wav'
    duration = audio.audio_duration(speech) + 1
    audio.fit_speech(speech, source, duration)
    # Preserve provider sidecars; use a second copy to exercise the no-timestamps path.
    unaligned = folder / 'voice.wav'
    shutil.copyfile(source, unaligned)
    started = time.monotonic()
    aligned = ensure_words(unaligned, text)
    seconds = time.monotonic() - started
    assert len(aligned) == len(text.split()), aligned
    assert all(word['timing'] == 'aligned' for word in aligned)
    assert abs(aligned[0]['start'] - source_words[0]['start']) < .15, aligned[0]
    frames = folder / 'frames'; frames.mkdir()
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'color=c=0x182536:s=540x960:r=30',
                    '-t', str(duration), str(frames / 'frame_%04d.png')], check=True)
    audio.encode_video(folder, {'duration': duration, 'fps': 30, 'width': 540, 'height': 960,
                               'subtitles': text, 'voice_audio': 'voice.wav'}, folder)
    result = json.loads((folder / 'caption-timing.json').read_text(encoding='utf-8'))
    assert not result['estimated']
    assert all(word['text'] == word['text'].upper() for word in result['words'])
    ass = (folder / 'captions.ass').read_text(encoding='utf-8')
    assert 'Montserrat Black,40,' in ass and 'CHÀO!' in ass
    for name, second in [('first', (aligned[0]['start']+aligned[0]['end'])/2),
                         ('next', (aligned[1]['start']+aligned[1]['end'])/2),
                         ('later', (aligned[4]['start']+aligned[4]['end'])/2),
                         ('silence', aligned[-1]['end']+.35)]:
        subprocess.run([ffmpeg, '-v', 'error', '-ss', str(second), '-i', str(folder / 'video.mp4'),
                        '-frames:v', '1', str(folder / (name + '.png'))], check=True)
    subprocess.run([ffmpeg, '-v', 'error', '-i', str(folder / 'video.mp4'), '-f', 'null', '-'], check=True)
    report = {'result': 'PASS', 'provider_words': source_words, 'aligned_words': aligned,
              'alignment_seconds': round(seconds, 2), 'video': str(folder / 'video.mp4')}
    (folder / 'validation.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    asyncio.run(main())
