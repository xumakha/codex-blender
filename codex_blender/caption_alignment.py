"""Offline forced alignment for speech without complete provider word boundaries."""
import hashlib
import json
import logging
import math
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


class ModelLoadError(RuntimeError):
    """Keep model availability failures separate from acoustic timing failures."""


class CaptionTimingError(RuntimeError):
    """Recognition did not provide trustworthy timings for the requested words."""

    def __init__(self, message, words=None):
        super().__init__(message)
        self.words = words or []


def normalized_word(value):
    return re.sub(r'\W', '', unicodedata.normalize('NFC', value)).casefold()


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
    if not words or any(not math.isfinite(word['start']) or not math.isfinite(word['end'])
                        or not 0 <= word['start'] < word['end'] for word in words):
        return False
    if any(b['start'] < a['start'] for a, b in zip(words, words[1:])):
        return False
    events = word_events(text, 0, max(word['end'] for word in words) + 1, words)
    return len(events) == len(text.split()) and all(event['timing'] != 'estimated' for event in events)


def get_model():
    global _model
    if _model is None:
        folder = config.DATA / 'models' / 'caption-alignment'
        folder.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault('HF_XET_CACHE', str(folder / 'xet'))
        try:
            import stable_whisper
            _model = stable_whisper.load_faster_whisper(MODEL_NAME, device='cpu', compute_type='int8',
                cpu_threads=min(4, os.cpu_count() or 1), download_root=str(folder))
        except Exception as exc:
            raise ModelLoadError('Không nạp được model căn từ') from exc
    return _model


def transcribed_words(result, text):
    """Accept acoustic recognition only when every spoken token matches the script."""
    tokens = text.split()
    words = result.all_words() if result is not None else []
    if len(words) != len(tokens) or any(normalized_word(word.word) != normalized_word(token)
                                         for word, token in zip(words, tokens)):
        raise CaptionTimingError('Lời nhận dạng chưa khớp đầy đủ với lời đọc')
    measured = [{'text': token, 'start': float(word.start), 'end': float(word.end),
                 'timing': 'transcribed'} for token, word in zip(tokens, words)]
    if not complete_timings(text, measured):
        raise CaptionTimingError('Mốc nhận dạng chưa đủ cho từng từ')
    return measured


def recover_collapsed_words(aligned, result, text):
    """Repair only collapsed DTW words using matching, bounded acoustic ASR spans."""
    tokens = text.split()
    recognized = result.all_words() if result is not None else []
    if (len(aligned) == len(recognized) == len(tokens)
            and all(normalized_word(word['text']) == normalized_word(token)
                    for word, token in zip(aligned, tokens))):
        repaired = [dict(word) for word in aligned]
        for index, word in enumerate(aligned):
            if word['end'] > word['start']:
                continue
            # A word in the middle must match its two lexical neighbors as well.
            # Their valid alignment spans bound the recovered acoustic interval.
            if index == 0 or index == len(tokens) - 1:
                continue
            previous, following = aligned[index - 1], aligned[index + 1]
            if previous['end'] <= previous['start'] or following['end'] <= following['start']:
                continue
            if any(normalized_word(recognized[i].word) != normalized_word(tokens[i])
                   for i in (index - 1, index, index + 1)):
                continue
            candidate = recognized[index]
            start, end = float(candidate.start), float(candidate.end)
            if (math.isfinite(start) and math.isfinite(end)
                    and previous['end'] <= start < end <= following['start']):
                repaired[index] = {'text': tokens[index], 'start': start, 'end': end,
                                   'timing': 'transcribed'}
        if complete_timings(text, repaired):
            return repaired
    # An entirely matching transcript remains an independent acoustic fallback.
    return transcribed_words(result, text)


def align_with_padding(model, samples, text, language):
    """Retry short-clip boundary failures, then undo the known silence offset."""
    import numpy as np
    sample_rate, padding = 16000, .25
    padded = np.pad(samples, (round(padding * sample_rate), sample_rate))
    result = model.align(padded, text, language=language, verbose=None, regroup=False,
                         suppress_silence=True, vad=False, failure_threshold=.2)
    words = [{'text': word.word.strip(), 'start': round(float(word.start) - padding, 8),
              'end': round(float(word.end) - padding, 8), 'timing': 'aligned'}
             for word in result.all_words()] if result is not None else []
    duration = len(samples) / sample_rate
    if not complete_timings(text, words) or any(word['end'] > duration for word in words):
        raise CaptionTimingError('Không lấy được đầy đủ mốc từ trong phần voice thực tế')
    return words


def audio_samples(audio):
    """Decode locally; missing or unreadable voice must still stop the export."""
    import numpy as np
    decoded = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-i', str(audio),
        '-vn', '-ac', '1', '-ar', '16000', '-f', 'f32le', '-'],
        capture_output=True, check=True, timeout=120)
    samples = np.frombuffer(decoded.stdout, dtype=np.float32).copy()
    if not len(samples) or not np.isfinite(samples).all():
        raise ValueError('File voice không có mẫu âm thanh hợp lệ')
    return samples


def estimated_words(audio, text, anchors):
    """Interpolate within the audible clip, keeping valid measured word anchors."""
    import numpy as np
    samples = audio_samples(audio)
    duration, frame = len(samples) / 16000, 160
    count = len(samples) // frame
    start, end = 0, duration
    if count:
        rms = np.sqrt(np.mean(samples[:count * frame].reshape(count, frame)**2, axis=1))
        active = np.flatnonzero(rms > max(.00003, float(rms.max()) * .01))
        if len(active):
            start = max(0, (int(active[0]) - 2) / 100)
            end = min(duration, (int(active[-1]) + 5) / 100)
    anchors = [word for word in anchors if math.isfinite(word['start']) and math.isfinite(word['end'])
               and 0 <= word['start'] < word['end'] <= duration]
    if anchors:
        start = min(start, min(word['start'] for word in anchors))
        end = max(end, max(word['end'] for word in anchors))
    events = word_events(text, start, end,
                         [{**word, 'start': word['start'] - start, 'end': word['end'] - start}
                          for word in anchors])
    # Adjacent measured anchors can leave no room for an unaligned word. Keep
    # the complete script visible and label this clip's replacement estimates.
    if len(events) != len(text.split()):
        return word_events(text, start, end)
    return events


def align_words(audio, text):
    # Pass decoded samples directly: no system ffmpeg installation or audio upload is needed.
    samples = audio_samples(audio)
    model = get_model()
    if re.search('[ĂăÂâĐđÊêÔôƠơƯư\u1ea0-\u1ef9]', text):
        language = 'vi'
    else:
        language = model.detect_language(audio=samples)[0]
    result = model.align(samples, text, language=language, verbose=None, regroup=False,
                         suppress_silence=True, vad=False, failure_threshold=.2)
    words = [{'text': word.word.strip(), 'start': float(word.start), 'end': float(word.end),
              'timing': 'aligned'} for word in result.all_words()] if result is not None else []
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
    if not complete_timings(text, words):
        # Keep sound anchors even if ASR mistranscribes an unrelated, already
        # aligned word. Missing timings still need exact local acoustic evidence.
        try:
            return recover_collapsed_words(words, model.transcribe(samples, language=language, verbose=None), text)
        except CaptionTimingError:
            try:
                return align_with_padding(model, samples, text, language)
            except CaptionTimingError as exc:
                # Preserve positive forced-alignment spans even when another word collapsed.
                raise CaptionTimingError(str(exc), words=words) from exc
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
            if saved.get('key') == key:
                if complete_timings(text, saved['words']):
                    return saved['words']
                if saved.get('estimated') and saved['words']:
                    events = word_events(text, 0, max(word['end'] for word in saved['words']), saved['words'])
                    if len(events) == len(text.split()):
                        print(f'Caption timing estimated (cached): {audio.name}', flush=True)
                        return events
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        print(f'Aligning caption words to audio: {audio.name}', flush=True)
        reason = None
        try:
            aligned = align_words(audio, text)
            if not complete_timings(text, aligned):
                raise CaptionTimingError('Mốc căn từ chưa đầy đủ', words=aligned)
            words = aligned
        except Exception as exc:
            logging.getLogger(__name__).warning('Caption alignment unavailable for %s; estimating missing timings',
                                               audio.name, exc_info=True)
            reason = f'{type(exc).__name__}: {exc}'
            words = estimated_words(audio, text, words or getattr(exc, 'words', []))
            print(f'Phụ đề: dùng mốc ước tính cho phần chưa căn được ({audio.name}); tiếp tục xuất video.', flush=True)
        write_json(cache, {'version': 2, 'key': key, 'model': MODEL_NAME,
                           'estimated': any(word.get('timing') == 'estimated' for word in words),
                           'reason': reason, 'words': words})
        return words
