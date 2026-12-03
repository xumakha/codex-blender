"""FFmpeg audio mixing and optional online text-to-speech."""
import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
from pathlib import Path
import subprocess
import urllib.error
import uuid
import imageio_ffmpeg

from .config import asset_path, elevenlabs_command, ROOT
from .models import DEFAULT_VOICE_VOLUME, DEFAULT_MUSIC_VOLUME

ELEVENLABS_VOICE_ID = "gb30mYs9RQJGV3jqCOM2"
ELEVENLABS_MODEL = "eleven_flash_v2_5"
NARRATION_TIMING_VERSION = 2

VOICES = [
    {"id": "vi-VN-NamMinhNeural", "name": "Nam Minh", "language": "Tiếng Việt", "gender": "Nam"},
    {"id": "vi-VN-HoaiMyNeural", "name": "Hoài My", "language": "Tiếng Việt", "gender": "Nữ"},
    {"id": "en-US-GuyNeural", "name": "Guy", "language": "English", "gender": "Nam"},
    {"id": "en-US-JennyNeural", "name": "Jenny", "language": "English", "gender": "Nữ"},
    {"id": ELEVENLABS_VOICE_ID, "name": "ElevenLabs · gb30mYs9RQJGV3jqCOM2",
     "language": "Đa ngôn ngữ (có tiếng Việt)", "gender": "", "provider": "elevenlabs",
     "requires_api_key": True},
]


def voice_options():
    from .voice_clones import options
    return VOICES + options()


async def synthesize(text, voice, rate, destination, word_timing=False):
    selected=next((item for item in voice_options() if item['id']==voice),None)
    if selected is None:
        raise ValueError("Giọng đọc không hợp lệ")
    if selected.get('disabled'):
        raise ValueError(selected.get('status_message') or 'Giọng clone chưa sẵn sàng sử dụng.')
    if not -50 <= rate <= 100 or not text.strip() or len(text) > 15000:
        raise ValueError("Kiểm tra lời đọc (tối đa 15000 ký tự) và tốc độ giọng đọc")
    if selected.get('provider') == 'elevenlabs':
        await asyncio.to_thread(synthesize_elevenlabs, text, voice, rate, Path(destination), word_timing)
        return
    if selected.get('provider') == 'voicestudio':
        from .local_voice import synthesize as synthesize_local
        await asyncio.to_thread(synthesize_local, text, voice, rate, Path(destination))
        return
    import edge_tts
    import aiohttp
    import importlib
    # Retain certificate verification while also trusting the operating system's
    # certificate store (needed for managed Windows network certificates).
    module = importlib.import_module("edge_tts.communicate")
    ssl_context = getattr(module, 'SSL_CTX', None) or getattr(module, '_SSL_CTX', None)
    if ssl_context is not None:
        ssl_context.load_default_certs()
    destination = Path(destination)
    partial = destination.with_name(destination.stem+'.'+uuid.uuid4().hex+".partial.mp3")
    metadata = partial.with_suffix('.metadata.jsonl')
    async def connect():
        for attempt in range(5):
            partial.unlink(missing_ok=True)
            metadata.unlink(missing_ok=True)
            try:
                # Each retry needs a new Communicate instance: its stream can
                # only be consumed once. Keep the selected voice and full text.
                await asyncio.wait_for(edge_tts.Communicate(text, voice, rate=f"{rate:+d}%",
                    boundary='WordBoundary' if word_timing else 'SentenceBoundary', max_retries=0).save(
                    str(partial),str(metadata) if word_timing else None),timeout=40)
                if not partial.is_file() or not partial.stat().st_size:
                    raise edge_tts.exceptions.NoAudioReceived('Empty audio')
                return
            except (edge_tts.exceptions.NoAudioReceived,edge_tts.exceptions.IncompleteAudio,
                    edge_tts.exceptions.WebSocketError,
                    aiohttp.ClientError,TimeoutError) as exc:
                logging.getLogger(__name__).warning('Edge TTS voice=%s attempt=%s/5 error=%s close_code=%s received=%s',
                    voice, attempt+1, type(exc).__name__, getattr(exc,'close_code',None),
                    getattr(exc,'received',()))
                if isinstance(exc,aiohttp.ClientResponseError) and exc.status not in {429,500,502,503,504}:
                    raise RuntimeError(f'Microsoft Edge từ chối yêu cầu giọng {selected["name"]} (HTTP {exc.status}).') from None
                if attempt==4:
                    raise RuntimeError(f'Microsoft Edge chưa trả về âm thanh cho giọng {selected["name"]} sau 5 lần kết nối. Hãy thử lại sau.') from None
                await asyncio.sleep(2**attempt)
    try:
        await asyncio.wait_for(connect(),timeout=120)
        words=[]
        if word_timing:
            from .captions import save_words
            for line in metadata.read_text(encoding='utf-8').splitlines():
                item = json.loads(line)
                if item['type'] == 'WordBoundary':
                    words.append({'text': item['text'], 'start': item['offset']/1e7,
                                  'end': (item['offset']+item['duration'])/1e7})
        partial.replace(destination)
        if word_timing:save_words(destination, words)
    except TimeoutError:
        raise RuntimeError(f'Microsoft Edge xử lý giọng {selected["name"]} quá lâu. Hãy thử lại sau.') from None
    finally:
        partial.unlink(missing_ok=True)
        metadata.unlink(missing_ok=True)


def elevenlabs_error(error):
    """Translate provider error codes without exposing raw responses or credentials."""
    try:
        detail = json.loads(error.read(65536)).get('detail', {})
        codes = [detail.get('status'), detail.get('code')] if isinstance(detail,dict) else []
    except (OSError, ValueError, TypeError, AttributeError):
        codes = []
    return elevenlabs_message(codes, error.code)


def elevenlabs_message(codes, status=None):
    from .credentials import KEY_ID_WARNING
    messages = {
        'api_key_id_used_as_api_key': KEY_ID_WARNING,
        'invalid_api_key': 'API key ElevenLabs không hợp lệ. Nhập lại secret key trong Cài đặt → ElevenLabs.',
        'missing_api_key': 'Chưa có API key ElevenLabs. Nhập secret key trong Cài đặt → ElevenLabs.',
        'quota_exceeded': 'Tài khoản ElevenLabs không đủ hạn mức để tạo đoạn voice này.',
        'insufficient_credits': 'Tài khoản ElevenLabs không đủ hạn mức để tạo đoạn voice này.',
        'paid_plan_required': 'Giọng ElevenLabs này là giọng thư viện, không dùng được qua API/CLI với gói Free. Cần tài khoản có quyền dùng giọng này; đổi CLI không bỏ được giới hạn gói.',
        'missing_permissions': 'Key ElevenLabs chưa có quyền tạo giọng. Kết nối lại bằng CLI hoặc kiểm tra quyền Text to Speech của key.',
        'voice_not_found': 'Không tìm thấy giọng ElevenLabs đã chọn. Kiểm tra voice ID và quyền truy cập trong tài khoản.',
        'voice_access_denied': 'API key ElevenLabs chưa có quyền dùng giọng đã chọn.',
        'model_access_denied': 'API key ElevenLabs chưa có quyền dùng model giọng đọc này.',
        'max_character_limit_exceeded': 'Lời đọc vượt giới hạn của ElevenLabs. Chia lời đọc thành các đoạn ngắn hơn.',
        'text_too_long': 'Lời đọc vượt giới hạn của ElevenLabs. Chia lời đọc thành các đoạn ngắn hơn.',
        'unsupported_model': 'Model ElevenLabs không hỗ trợ yêu cầu giọng đọc này.',
        'invalid_voice_id': 'Voice ID ElevenLabs không hợp lệ.',
        'rate_limit_exceeded': 'ElevenLabs đang giới hạn yêu cầu. Chờ một lát rồi thử lại.',
    }
    for code in codes:
        if isinstance(code,str) and code in messages:
            return messages[code]
    defaults = {
        400: 'ElevenLabs từ chối yêu cầu (HTTP 400). Kiểm tra secret key, voice ID và quyền dùng giọng.',
        401: 'API key ElevenLabs không hợp lệ hoặc đã hết hạn',
        402: 'ElevenLabs yêu cầu quyền sử dụng hoặc gói phù hợp cho giọng này (HTTP 402).',
        403: 'API key ElevenLabs không có quyền dùng giọng này hoặc đã hết hạn mức',
        404: 'Không tìm thấy giọng ElevenLabs; kiểm tra quyền truy cập voice ID trong tài khoản',
        429: 'ElevenLabs đang giới hạn yêu cầu hoặc tài khoản đã hết hạn mức',
    }
    return defaults.get(status, f'ElevenLabs CLI chưa tạo được âm thanh'+(f' (HTTP {status})' if status else '. Kiểm tra kết nối và cấu hình CLI.'))


def elevenlabs_cli_error(result):
    # CLI errors are JSON on stdout. Never echo arbitrary provider messages,
    # subprocess commands or response bodies into the UI or logs.
    for output in (result.stdout, result.stderr):
        try:
            error = json.loads(output).get('error', {})
            detail = error.get('details', {}).get('detail', {})
            codes = [error.get('reason')]
            if isinstance(detail, dict):codes += [detail.get('status'),detail.get('code')]
            return elevenlabs_message(codes, error.get('code'))
        except (ValueError, TypeError, AttributeError):
            continue
    return elevenlabs_message([])


def synthesize_elevenlabs(text, voice, rate, destination, word_timing=False):
    from .credentials import elevenlabs_key
    api_key = elevenlabs_key()
    if not api_key:
        raise ValueError("Chưa cấu hình ELEVENLABS_API_KEY. Vào Cài đặt → ElevenLabs để nhập API key.")
    from .credentials import key_format_warning
    if key_format_warning(api_key):
        raise ValueError(key_format_warning(api_key))
    source = destination.with_name(f"{destination.stem}.{uuid.uuid4().hex}.partial.mp3")
    adjusted = source.with_name(source.stem + ".rate.mp3")
    words = []
    try:
        env = os.environ.copy()
        env['ELEVENLABS_API_KEY'] = api_key
        env['NODE_USE_SYSTEM_CA'] = '1'
        command = elevenlabs_command()+['text-to-speech', 'convert_with_timestamps' if word_timing else 'convert',
            '--voice-id',voice,'--output-format','mp3_44100_128','--no-retry','--format','json','--json','-']
        if not word_timing:command += ['--output',str(source.resolve())]
        result = subprocess.run(command, input=json.dumps({'text':text,'model_id':ELEVENLABS_MODEL},ensure_ascii=False),
            capture_output=True,text=True,encoding='utf-8',timeout=120,cwd=ROOT,env=env,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
        if result.returncode:
            raise RuntimeError(elevenlabs_cli_error(result))
        if word_timing:
            import base64
            from .captions import alignment_words
            try:
                payload=json.loads(result.stdout)
                source.write_bytes(base64.b64decode(payload['audio_base64'],validate=True))
                words=alignment_words(payload.get('alignment') or payload.get('normalized_alignment') or {})
            except (ValueError,KeyError,TypeError):
                raise RuntimeError('ElevenLabs CLI trả về dữ liệu âm thanh hoặc mốc từ không hợp lệ') from None
        if not source.is_file() or not source.stat().st_size:
            raise RuntimeError("ElevenLabs trả về file âm thanh rỗng")
        if rate:
            # Preserve the full Studio speed range without clamping provider settings.
            result = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-y',
                '-i', str(source), '-af', f'atempo={1 + rate / 100:.4f}', str(adjusted)],
                capture_output=True, timeout=120)
            if result.returncode or not adjusted.exists() or not adjusted.stat().st_size:
                raise RuntimeError("Không điều chỉnh được tốc độ giọng ElevenLabs")
            adjusted.replace(destination)
        else:
            source.replace(destination)
        if word_timing:
            from .captions import save_words
            speed = 1+rate/100
            save_words(destination, [{**w, 'start': w['start']/speed, 'end': w['end']/speed} for w in words])
    except subprocess.TimeoutExpired:
        raise RuntimeError('ElevenLabs CLI xử lý quá lâu. Kiểm tra kết nối và thử lại.') from None
    except OSError:
        raise RuntimeError('Không chạy được ElevenLabs CLI. Kiểm tra đường dẫn CLI và quyền ghi file.') from None
    finally:
        source.unlink(missing_ok=True)
        adjusted.unlink(missing_ok=True)


def audio_duration(path):
    result = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-hide_banner', '-i', str(path), '-f', 'null', '-'],
                            capture_output=True, text=True, timeout=120)
    match = re.search(r'Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)', result.stderr)
    if result.returncode or not match:
        raise RuntimeError("Không đọc được thời lượng file giọng nói")
    return int(match[1])*3600+int(match[2])*60+float(match[3])


def fit_speech(source, destination, seconds):
    """Keep speech at its generated speed; pad only when its slot is longer."""
    duration = audio_duration(source)
    output_duration = max(duration, seconds)
    filters = f"apad,atrim=duration={output_duration:.8f},aresample=48000"
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-y', '-i', str(source),
                    '-af', filters, '-c:a', 'pcm_s16le', str(destination)], check=True, timeout=120)
    from .captions import retime_words
    retime_words(source, destination, 1)
    return output_duration


def _pause_after(text, paragraph=False):
    stripped = text.rstrip()
    if paragraph or "\n\n" in text:
        return .6
    if stripped.endswith('?'):
        return .6
    if stripped.endswith(('.', '!', '…')):
        return .4
    if stripped.endswith((',', ';', ':')):
        return .2
    return .2


def narration_sentences(text):
    """Split at sentence/paragraph breaks and commas between substantial clauses."""
    paragraphs = re.split(r'\n\s*\n', text.strip())
    result = []
    for paragraph_index, paragraph in enumerate(paragraphs):
        sentences = [part.strip() for part in re.split(r'(?<=[.!?…])\s+', paragraph) if part.strip()]
        for sentence_index, sentence in enumerate(sentences):
            paragraph_end = sentence_index == len(sentences)-1 and paragraph_index < len(paragraphs)-1
            comma_parts = re.split(r'(?<=,)\s+', sentence)
            pending = []
            units = []
            for index, part in enumerate(comma_parts):
                pending.append(part.strip())
                pending_words = len(' '.join(pending).split())
                remaining_words = len(' '.join(comma_parts[index+1:]).split())
                if index < len(comma_parts)-1 and pending_words >= 4 and remaining_words >= 4:
                    units.append(' '.join(pending))
                    pending = []
            if pending:
                units.append(' '.join(pending))
            for unit_index, unit in enumerate(units):
                result.append((unit, paragraph_end and unit_index == len(units)-1))
    return result


def _expand_narration_cues(scene):
    for shot in scene.shots:
        expanded = []
        for cue in shot.narration:
            old_fitted_clip = bool(cue.audio and re.fullmatch(r'cue-[0-9a-f]{24}-\d+\.wav',
                Path(cue.audio).name))
            if old_fitted_clip:
                cue.audio = None
            if cue.audio:
                expanded.append(cue)
                continue
            sentences = narration_sentences(cue.text)
            if len(sentences) == 1:
                sentence, paragraph_end = sentences[0]
                cue.text = sentence
                cue.paragraph_break_after = cue.paragraph_break_after or paragraph_end
                expanded.append(cue)
                continue
            for sentence, paragraph_end in sentences:
                expanded.append(cue.model_copy(update={
                    'text': sentence,
                    'audio': None,
                    'paragraph_break_after': paragraph_end,
                }, deep=True))
        shot.narration = expanded


def _trailing_silence(path, duration):
    """Measure an existing quiet tail so added punctuation pauses stay short."""
    result = subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-hide_banner', '-i', str(path),
        '-af', 'silencedetect=noise=-55dB:d=0.04', '-f', 'null', '-'],
        capture_output=True, text=True, timeout=120)
    starts = list(re.finditer(r'silence_start:\s*(\d+(?:\.\d+)?)', result.stderr))
    if not starts:
        return 0.0
    last_start = starts[-1]
    if any(match.start() > last_start.start()
           for match in re.finditer(r'silence_end:\s*(\d+(?:\.\d+)?)', result.stderr)):
        return 0.0
    start = float(last_start.group(1))
    if duration - start < .025:
        return 0.0
    return min(duration - start, duration)


def add_natural_pause(source, destination, text, paragraph=False):
    """Keep a short, punctuation-aware pause at the end of an unaltered TTS clip."""
    duration = audio_duration(source)
    target = _pause_after(text, paragraph)
    existing = _trailing_silence(source, duration)
    speech_end = max(0.0, duration - existing)
    output_duration = speech_end + target
    subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-y', '-i', str(source),
        '-af', f'atrim=duration={speech_end:.8f},asetpts=PTS-STARTPTS,apad=pad_dur={target:.8f},aresample=48000',
        '-t', f'{output_duration:.8f}', '-ac', '2', '-ar', '48000', '-c:a', 'pcm_s16le', str(destination)],
        check=True, timeout=120)
    from .captions import retime_words
    retime_words(source, destination, 1)
    return output_duration


async def synthesize_narration(text, voice, rate, destination, word_timing=False, on_progress=None):
    """Speak sentence-sized chunks and concatenate them with short measured pauses."""
    destination = Path(destination)
    folder = destination.parent
    folder.mkdir(parents=True, exist_ok=True)
    segments = narration_sentences(text)
    if not segments:
        raise ValueError('Chưa có lời thuyết minh để đọc')
    natural_paths = []
    if on_progress:
        on_progress(0, len(segments))
    for index, (sentence, paragraph_end) in enumerate(segments, 1):
        digest = hashlib.sha256(f'{voice}|{rate}|{sentence}'.encode()).hexdigest()[:24]
        source = folder / f'cue-{digest}.mp3'
        if not source.is_file() or not source.stat().st_size:
            await synthesize(sentence, voice, rate, source, word_timing=word_timing)
        suffix = 'paragraph' if paragraph_end else 'sentence'
        natural = folder / f'cue-{digest}-natural-{NARRATION_TIMING_VERSION}-{suffix}.wav'
        if not natural.is_file() or not natural.stat().st_size:
            await asyncio.to_thread(add_natural_pause, source, natural, sentence, paragraph_end)
        natural_paths.append(natural)
        if on_progress:
            on_progress(index, len(segments))

    if len(natural_paths) == 1:
        shutil.copyfile(natural_paths[0], destination)
    else:
        command = [imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-y']
        for segment in natural_paths:
            command += ['-i', str(segment)]
        labels = ''.join(f'[{index}:a]' for index in range(len(natural_paths)))
        graph = f'{labels}concat=n={len(natural_paths)}:v=0:a=1[a]'
        subprocess.run(command + ['-filter_complex', graph, '-map', '[a]', '-ac', '2', '-ar', '48000',
            '-c:a', 'pcm_s16le', str(destination)], check=True, timeout=120)

    from .captions import load_words, save_words
    words = []
    offset = 0.0
    for segment in natural_paths:
        words.extend({**word, 'start': word['start']+offset, 'end': word['end']+offset}
                     for word in load_words(segment))
        offset += audio_duration(segment)
    if words:
        save_words(destination, words)
    return destination, audio_duration(destination)


async def synthesize_cues(scene, root, on_progress=None):
    _expand_narration_cues(scene)
    total=sum(len(shot.narration) for shot in scene.shots)
    completed=0
    if on_progress:on_progress(0,total)
    folder = root / 'voices'
    folder.mkdir(exist_ok=True)
    for shot in scene.shots:
        for cue in shot.narration:
            if cue.audio:
                try:
                    existing = asset_path(cue.audio, root)
                except (OSError, ValueError):
                    existing = None
                old_fitted_clip = bool(re.fullmatch(r'cue-[0-9a-f]{24}-\d+\.wav', Path(cue.audio).name))
                if (not old_fitted_clip and existing is not None and existing.is_file()
                        and existing.stat().st_size):
                    completed+=1
                    if on_progress:on_progress(completed,total)
                    continue
                cue.audio = None
            digest = hashlib.sha256(f'{cue.voice_id}|{cue.rate}|{cue.text}'.encode()).hexdigest()[:24]
            source = folder / f'cue-{digest}.mp3'
            if not source.exists() or not source.stat().st_size:
                await synthesize(cue.text, cue.voice_id, cue.rate, source, word_timing=scene.captions)
            suffix = 'paragraph' if cue.paragraph_break_after else 'sentence'
            destination = folder / f'cue-{digest}-natural-{NARRATION_TIMING_VERSION}-{suffix}.wav'
            if not destination.exists() or not destination.stat().st_size:
                await asyncio.to_thread(add_natural_pause, source, destination, cue.text,
                                        cue.paragraph_break_after)
            else:
                from .captions import load_words, retime_words
                if load_words(source) and not load_words(destination):
                    retime_words(source, destination, 1)
            cue.audio = destination.relative_to(root).as_posix()
            completed+=1
            if on_progress:on_progress(completed,total)


def pace_plan_to_speech(plan, root):
    """Expand shot boundaries to measured cue audio while preserving all motion time."""
    shots = list(plan.shots)
    old_bounds = [(shot.start, shot.end) for shot in shots]
    additions = []
    offset = 0.0
    for shot, (old_start, old_end) in zip(shots, old_bounds):
        previous_end = 0.0
        for index, cue in enumerate(sorted(shot.narration, key=lambda item: (item.start, item.end))):
            local_start = max(0.0, cue.start - old_start)
            if index == 0:
                local_start = min(local_start, .5)
            else:
                # Sentences remain consecutive; their punctuation-aware audio tail
                # already contains the requested short pause.
                local_start = previous_end
            audio_path = asset_path(cue.audio, root) if cue.audio else None
            if audio_path is None or not audio_path.is_file():
                continue
            clip_duration = audio_duration(audio_path)
            cue.start = old_start + offset + local_start
            cue.end = cue.start + clip_duration
            previous_end = local_start + clip_duration
        old_duration = old_end - old_start
        new_duration = max(old_duration, previous_end)
        if new_duration > old_duration and hasattr(shot, 'objects'):
            animation_scale = new_duration / old_duration
            for obj in shot.objects:
                for key in obj.keyframes:
                    key.time *= animation_scale
            for track in shot.node_tracks:
                for key in track.keyframes:
                    key.time *= animation_scale
            for rig in shot.rigs:
                for bone in rig.bones:
                    for key in bone.keyframes:
                        key.time *= animation_scale
            for key in shot.camera.keyframes:
                key.time *= animation_scale
        shot.start = old_start + offset
        # Global cue ends and local duration sums can differ by a floating-point
        # ULP. Keep the measured speech endpoint, without clipping speech or
        # weakening the timeline validator.
        shot.end = max([shot.start + new_duration, *(cue.end for cue in shot.narration)])
        _snap_animation_endpoint(shot)
        offset = shot.end - old_end
        additions.append((old_end, offset))

    def shifted(time):
        extra = 0.0
        for boundary, cumulative in additions:
            if time >= boundary:
                extra = cumulative
            else:
                break
        return time + extra

    for cue in [*plan.effects, *plan.music_cues]:
        cue.start = shifted(cue.start)
        cue.end = shifted(cue.end)
    plan.duration = shots[-1].end
    return type(plan).model_validate(plan.model_dump())


def _snap_animation_endpoint(shot):
    """Keep accumulated speech ULP error from placing final keys past a shot."""
    if not hasattr(shot, 'objects'):
        return
    duration = shot.end - shot.start
    tracks = [*shot.objects, *shot.node_tracks, *(bone for rig in shot.rigs for bone in rig.bones), shot.camera]
    for track in tracks:
        for key in track.keyframes:
            if abs(key.time - duration) < 1e-8:
                key.time = duration


def extend_scene_to_audio(scene, audio_seconds):
    """Lengthen a saved animation to cover longer voice without accelerating it."""
    if audio_seconds <= scene.duration:
        return scene
    if audio_seconds > 3600:
        raise ValueError('Lời đọc vượt giới hạn thời lượng video 3600 giây')
    scale = audio_seconds / scene.duration

    def scale_keys(objects, rigs, camera):
        for obj in objects:
            for key in obj.keyframes:
                key.time *= scale
        for rig in rigs:
            for bone in rig.bones:
                for key in bone.keyframes:
                    key.time *= scale
        for key in camera.keyframes:
            key.time *= scale

    if scene.shots:
        for shot in scene.shots:
            shot.start *= scale
            shot.end *= scale
            for cue in shot.narration:
                cue.start *= scale
                cue.end *= scale
            scale_keys(shot.objects, shot.rigs, shot.camera)
            for track in shot.node_tracks:
                for key in track.keyframes:
                    key.time *= scale
            _snap_animation_endpoint(shot)
    else:
        scale_keys(scene.objects, scene.rigs, scene.camera)
    for cue in [*scene.effects, *scene.music_cues]:
        cue.start *= scale
        cue.end *= scale
    scene.duration = audio_seconds
    return type(scene).model_validate(scene.model_dump())


def encode_video(path, spec, root, *, source_video=None, output=None):
    """Mix selected speech and music; reuse an encoded picture for audio revisions."""
    output = Path(output) if output is not None else path / 'video.mp4'
    if source_video is not None and Path(source_video).resolve() == output.resolve():
        raise ValueError('Xuất âm thanh vào file mới trước khi thay thế video gốc')
    duration = max(1, round(spec["duration"] * spec["fps"])) / spec["fps"]
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), '-y']
    if source_video is not None:
        cmd += ['-i', str(source_video)]
    else:
        cmd += ['-framerate', str(spec['fps']), '-start_number', '1', '-i', str(path / 'frames' / 'frame_%04d.png')]
    cues = [cue for shot in spec.get('shots', []) for cue in shot.get('narration', [])] if spec.get('speech_enabled',True) else []
    music_only = spec.get('audio_mode') == 'music_only'
    timed_voice = not music_only and spec.get('use_timed_voice', True)
    if timed_voice and any(not cue.get('audio') for cue in cues):
        raise ValueError("Lời thoại trong timeline chưa được tạo thành âm thanh")
    voice = not music_only and bool(spec.get("voice_audio") or (timed_voice and cues))
    first_music = next(iter(spec.get('music_cues', [])), {})
    music = spec.get("music") or spec.get("audio") or first_music.get('audio')
    if not music and first_music:
        raise ValueError('Nhạc nền chưa được tạo trước khi xuất video')
    tracks = [(music, 0, duration, 1)] if music else []
    music = bool(tracks)
    voices = []
    if not music_only and spec.get('voice_audio'):
        voices.append((spec['voice_audio'], 0, duration))
    if timed_voice:
        voices += [(cue['audio'], cue['start'], cue['end']-cue['start']) for cue in cues]
    from .requested_sound import requested_effects
    effects = requested_effects(spec, root)
    for path_name, _, _ in voices:
        cmd += ['-i', str(asset_path(path_name, root))]
    for track, _, _, _ in tracks:
        cmd += ["-stream_loop", "-1", "-i", str(asset_path(track, root))]
    for effect in effects:
        cmd += ['-i', str(asset_path(effect.audio, root))]
    graph = []
    voice_gain = spec.get("voice_volume", DEFAULT_VOICE_VOLUME)
    music_gain = spec.get("music_volume", DEFAULT_MUSIC_VOLUME)
    if voice:
        for index, (_, start, window) in enumerate(voices, 1):
            graph += [f"[{index}:a]aresample=48000,apad,atrim=duration={window},asetpts=PTS-STARTPTS,volume={voice_gain},adelay={round(start*1000)}:all=1[v{index}]"]
        if len(voices) == 1:
            graph += ['[v1]anull[v]']
        else:
            graph += [''.join(f'[v{i}]' for i in range(1,len(voices)+1))+f'amix=inputs={len(voices)}:duration=longest:normalize=0[v]']
    if music:
        for offset, (_, start, end, volume) in enumerate(tracks):
            index = len(voices)+1+offset
            window = end-start
            graph += [f"[{index}:a]aresample=48000,atrim=duration={window},asetpts=PTS-STARTPTS,volume={music_gain*volume},afade=t=in:d={min(.02,window/2)},afade=t=out:st={max(0,window-.1)}:d={min(.1,window/2)},adelay={round(start*1000)}:all=1[m{offset}]"]
        graph += [''.join(f'[m{i}]' for i in range(len(tracks)))+f'amix=inputs={len(tracks)}:duration=longest:normalize=0[m]']
    if voice and music:
        if spec.get("duck_music", True):
            # The sidechain must continue as silence after the last cue. Otherwise
            # FFmpeg ends the ducked music at the voice stream's EOF.
            # Blend half the original bed with the compressed bed: ducking alone
            # can never remove more than half its amplitude (about 6 dB).
            graph += [f"[v]apad,atrim=duration={duration},asplit=2[vout][side]", "[m][side]sidechaincompress=threshold=0.02:ratio=4:attack=25:release=450:makeup=1:mix=0.5[ducked]", "[vout][ducked]amix=inputs=2:duration=longest:normalize=0,alimiter=limit=0.95:latency=1[a]"]
        else:
            graph += ["[v][m]amix=inputs=2:normalize=0,alimiter=limit=0.95:latency=1[a]"]
    elif voice:
        graph += ["[v]alimiter=limit=0.95:latency=1[a]"]
    elif music:
        graph += ["[m]alimiter=limit=0.95:latency=1[a]"]
    if effects:
        has_base = bool(graph)
        if has_base:
            graph[-1] = graph[-1].removesuffix('[a]') + '[base]'
        for offset, effect in enumerate(effects):
            index = len(voices) + len(tracks) + 1 + offset
            window = effect.end - effect.start
            graph += [f'[{index}:a]aresample=48000,atrim=duration={window},asetpts=PTS-STARTPTS,volume={effect.volume},adelay={round(effect.start * 1000)}:all=1[e{offset}]']
        labels = ('[base]' if has_base else '') + ''.join(f'[e{i}]' for i in range(len(effects)))
        graph += [labels + f'amix=inputs={len(effects) + int(has_base)}:duration=longest:normalize=0,apad,atrim=duration={duration},alimiter=limit=0.95:latency=1[a]']
    if graph:
        cmd += ["-filter_complex", ";".join(graph), "-map", "0:v:0", "-map", "[a]", "-c:a", "aac"]
    else:
        # A source video's previous mixed audio must never survive a muted export.
        cmd += ['-map', '0:v:0', '-an']
    if source_video is None and (spec.get("subtitles") or (spec.get('captions') and cues)):
        import shutil
        from .fonts import caption_font
        font_dir = path / 'caption-fonts'
        font_dir.mkdir(exist_ok=True)
        subtitle_font = font_dir / 'subtitle-font.ttf'
        shutil.copyfile(caption_font(), subtitle_font)
        from .captions import word_events, write_ass, font_family
        captions = [(spec['subtitles'], 0, duration, spec.get('voice_audio'))] if spec.get('subtitles') else [
            (cue['text'], cue['start'], cue['end'], cue.get('audio') if timed_voice else None) for cue in cues]
        timeline_words = None
        if spec.get('subtitles') and not spec.get('voice_audio') and timed_voice and cues:
            from .caption_alignment import ensure_words, complete_timings, normalized_word
            timeline_words = []
            for cue in cues:
                timeline_words.extend({**word, 'start': cue['start'] + word['start'],
                                       'end': min(cue['end'], cue['start'] + word['end'])}
                                      for word in ensure_words(asset_path(cue['audio'], root), cue['text'])
                                      if cue['start'] + word['start'] < cue['end'])
            same_script = ([normalized_word(token) for token in spec['subtitles'].split()]
                           == [normalized_word(token) for cue in cues for token in cue['text'].split()])
            if not same_script and not complete_timings(spec['subtitles'], timeline_words):
                # Align custom whole-video text against the voice stem, excluding music/effects.
                stem = path / 'caption-voice.wav'
                voice_cmd = [imageio_ffmpeg.get_ffmpeg_exe(), '-v', 'error', '-y']
                voice_graph = []
                for index, (name, start, window) in enumerate(voices):
                    voice_cmd += ['-i', str(asset_path(name, root))]
                    voice_graph.append(f'[{index}:a]aresample=16000,apad,atrim=duration={window},'
                                       f'asetpts=PTS-STARTPTS,adelay={round(start*1000)}:all=1[s{index}]')
                voice_graph.append(''.join(f'[s{i}]' for i in range(len(voices))) +
                                   f'amix=inputs={len(voices)}:duration=longest:normalize=0[stem]')
                subprocess.run(voice_cmd + ['-filter_complex', ';'.join(voice_graph), '-map', '[stem]',
                    '-ac', '1', '-ar', '16000', '-t', str(duration), str(stem)], check=True, timeout=120)
                timeline_words = ensure_words(stem, spec['subtitles'])
        events, estimated = [], False
        for cue_index,(text, start, end, audio) in enumerate(captions):
            if timeline_words is not None:
                words = timeline_words
            elif audio and not music_only:
                from .caption_alignment import ensure_words
                words = ensure_words(asset_path(audio, root), text)
            else:
                words = []
            cue_events = word_events(text, start, end, words)
            estimated = estimated or any(event['timing'] == 'estimated' for event in cue_events)
            events.extend({**event,'text':event['text'].upper(),'cue':cue_index} for event in cue_events)
        write_ass(path/'captions.ass', events, spec['width'], spec['height'], font_family(subtitle_font),font_path=subtitle_font)
        (path/'caption-timing.json').write_text(json.dumps({'estimated': estimated, 'words': events}, ensure_ascii=False), encoding='utf-8')
        cmd += ['-vf', 'ass=filename=captions.ass:fontsdir=caption-fonts']
    cmd += ['-movflags', '+faststart', '-t', str(duration)]
    if source_video is not None:
        # Captions are already burned into these frames. Copy every video packet.
        subprocess.run(cmd + ['-c:v', 'copy', str(output)], cwd=path, check=True, timeout=1800)
    else:
        from .video_encoding import encode_video_command
        encode_video_command(cmd + ['-pix_fmt', 'yuv420p', str(output)], cwd=path)
