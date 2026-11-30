"""Offline forced alignment for speech without complete provider word boundaries."""
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import unicodedata
import subprocess
import imageio_ffmpeg

from . import config
from .captions import load_words, word_events
from .jobs import write_json

LOCK = threading.Lock()
MODEL_NAME = 'base'
ALIGNMENT_VERSION = 4
_model = None


def speech_onset(samples, end, sample_rate=16000):
    """Recover an initial collapsed DTW word from measured speech energy, not text length."""
    import numpy as np
    frame = sample_rate // 100
    region = samples[:max(0, int(end * sample_rate))]
    count = len(region) // frame
    if count < 3:
        return None
    rms = np.sqrt(np.mean(region[:count*frame].reshape(count, frame)**2, axis=1))
    # Retain quiet initial consonants while rejecting the measured noise floor.
    threshold = max(.00003, float(np.quantile(rms, .1)) * 5, float(rms.max()) * .0002)
    active = rms > threshold
    for index in range(len(active) - 2):
        if active[index:index+3].all():
            return max(0, (index - 1) / 100)
    return None


def complete_timings(text, words):
    if not words:
        return False
    events = word_events(text, 0, max(word['end'] for word in words) + 1, words)
    return len(events) == len(text.split()) and all(event['timing'] != 'estimated' for event in events)


def get_model():
    global _model
    if _model is None:
        folder = config.DATA / 'models' / 'caption-alignment'
        folder.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault('HF_XET_CACHE', str(folder / 'xet'))
        import stable_whisper
        _model = stable_whisper.load_faster_whisper(MODEL_NAME, device='cpu', compute_type='int8',
            cpu_threads=min(4, os.cpu_count() or 1), download_root=str(folder))
    return _model


def transcribed_words(result, text):
    """Accept acoustic recognition only when every spoken token matches the script."""
    tokens = text.split()
    words = result.all_words() if result is not None else []
    normalize = lambda value: re.sub(r'\W', '', unicodedata.normalize('NFC', value)).casefold()
    if len(words) != len(tokens) or any(normalize(word.word) != normalize(token)
                                         for word, token in zip(words, tokens)):
        raise RuntimeError('Lời nhận dạng chưa khớp đầy đủ với lời đọc')
    measured = [{'text': token, 'start': float(word.start), 'end': float(word.end),
                 'timing': 'transcribed'} for token, word in zip(tokens, words)]
    if not complete_timings(text, measured):
        raise RuntimeError('Mốc nhận dạng chưa đủ cho từng từ')
    return measured


def align_words(audio, text):
    # Pass decoded samples directly: no system ffmpeg installation or audio upload is needed.
    import numpy as np
    decoded = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-i', str(audio),
        '-vn', '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'],
        capture_output=True, check=True, timeout=120)
    samples = np.frombuffer(decoded.stdout, dtype=np.float32).copy()
    model = get_model()
    if re.search('[ĂăÂâĐđÊêÔôƠơƯư\u1ea0-\u1ef9]', text):
        language = 'vi'
    else:
        language = model.detect_language(audio=samples)[0]
    result = model.align(samples, text, language=language, verbose=None, regroup=False,
                         suppress_silence=True, vad=False, failure_threshold=.2)
    if result is None:
        raise RuntimeError('Không tìm được mốc từ trong voice')
    words = [{'text': word.word.strip(), 'start': float(word.start), 'end': float(word.end),
              'timing': 'aligned'} for word in result.all_words()]
    if words and words[0]['end'] - words[0]['start'] < .06:
        onset = speech_onset(samples, words[0]['end'])
        if onset is not None and words[0]['end'] - onset >= .03:
            words[0]['start'] = onset
    for previous, word in zip(words, words[1:]):
        if word['start'] - previous['end'] > .45:
            # Recover soft consonants after a long pause, within a narrow acoustic window.
            beginning = max(previous['end'] + .1, word['start'] - .35)
            onset = speech_onset(samples[int(beginning * 16000):], word['end'] - beginning)
            if onset is not None and beginning + onset < word['start']:
                word['start'] = beginning + onset
    words = [word for word in words if word['end'] > word['start']]
    if not complete_timings(text, words):
        # Recover collapsed words from an independent acoustic decode only
        # when its complete transcript matches. Never invent missing timings.
        return transcribed_words(model.transcribe(samples, language=language, verbose=None), text)
    return words


def ensure_words(audio, text):
    """Keep real provider timings. Cache alignment separately, preserving the original sidecar."""
    words = load_words(audio)
    if complete_timings(text, words):
        return words
    audio = Path(audio)
    text = unicodedata.normalize('NFC', text)
    with audio.open('rb') as stream:
        audio_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    key = hashlib.sha256((str(ALIGNMENT_VERSION) + '|' + MODEL_NAME + '|' + audio_hash + '|' + text).encode()).hexdigest()
    cache = audio.with_name(audio.name + '.alignment-' + key[:20] + '.json')
    with LOCK:
        try:
            saved = json.loads(cache.read_text(encoding='utf-8'))
            if saved.get('key') == key and complete_timings(text, saved['words']):
                return saved['words']
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        print(f'Aligning caption words to audio: {audio.name}', flush=True)
        try:
            words = align_words(audio, text)
        except Exception:
            raise RuntimeError('Chưa căn được phụ đề theo voice. Kiểm tra nội dung phụ đề đúng lời đọc '
                               'và kết nối Internet khi tải model căn từ lần đầu; sau đó bấm Tiếp tục render.') from None
        write_json(cache, {'version': 1, 'key': key, 'model': MODEL_NAME, 'words': words})
        return words
