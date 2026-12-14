"""Persistent projects and Codex-assisted scene planning for the local Studio."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import uuid
from typing import Literal

import psutil
from pydantic import Field, model_validator
from .fonts import DEFAULT_PROJECT_FONT
from .models import Model, SceneSpec, MAX_DURATION, DEFAULT_VOICE_VOLUME, DEFAULT_MUSIC_VOLUME
from .planning import signature, object_names, prompt_contract
from .config import ROOT, DATA, OUTPUTS, assets_dir, asset_path, validate_assets, blender_command, ModelAssetError
from .jobs import write_json, submit, status, job_path, retry, control
from .library import catalog
from .project_naming import topic_name
from .process_control import checkpoint, ProcessPaused, ProjectDeleted, stop_project_processes
from .progress import update as progress

POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="studio")
LOCK = threading.RLock()


class Draft(Model):
    renderer: Literal['blender', 'unity'] = 'blender'
    title: str = Field(default="Video mới", max_length=200)
    prompt: str = Field(default="", max_length=1000000)
    script: str = Field(default="", max_length=50000)
    style: str = Field(default="", max_length=3000)
    references: list[str] = Field(default_factory=list, max_length=4)
    selected_assets: list[str] = Field(default_factory=list, max_length=40)
    generation_workflow: Literal['prepared', 'direct', 'local'] = 'prepared'
    asset_generation_mode: Literal['auto', 'full_ai', 'library_first'] = 'auto'
    cache_reusable_assets: bool = True
    auto_repair: bool = True
    max_repair_attempts: int = Field(default=3, ge=0)
    use_mixamo: bool = False
    use_gemini_textures: bool = False
    allow_custom_geometry: Literal[True] = True
    require_registered_assets: Literal[False] = False
    require_reference_images: Literal[False] = False
    duration: float = Field(default=5, ge=.1, le=MAX_DURATION)
    fps: int = Field(default=30, ge=1, le=60)
    width: int = Field(default=720, ge=64, le=3840, multiple_of=2)
    height: int = Field(default=1280, ge=64, le=3840, multiple_of=2)
    samples: int = Field(default=16, ge=1, le=256)
    voice_mode: str = Field(default="auto", pattern="^(auto|none|upload|tts)$")
    voice_id: str = "vi-VN-NamMinhNeural"
    voice_file: str | None = None
    narration: str = Field(default="", max_length=100000)
    rate: int = Field(default=0, ge=-50, le=100)
    voice_volume: float = Field(default=DEFAULT_VOICE_VOLUME, ge=0, le=2)
    music: str | None = None
    music_volume: float = Field(default=DEFAULT_MUSIC_VOLUME, ge=0, le=1)
    duck_music: bool = True
    subtitles: str = Field(default="", max_length=10000)
    font: str | None = DEFAULT_PROJECT_FONT
    scene: SceneSpec | None = None
    source_signature: str | None = None

    @model_validator(mode="before")
    @classmethod
    def merge_legacy_script(cls, value):
        if isinstance(value, dict) and value.get("script"):
            value = dict(value)
            value["prompt"] = "\n\n".join(part for part in (value.get("prompt", ""), value["script"]) if part.strip())
            value["script"] = ""
        return value


def project_path(pid):
    if not re.fullmatch(r"[0-9a-f]{32}", pid):
        raise ValueError("Mã dự án không hợp lệ")
    path = DATA / "projects" / pid
    if (path / '.deleted').exists() or (DATA/'deleted-projects'/pid/'.deleted').exists():
        raise ProjectDeleted('Dự án đã được xóa')
    if not (path / "project.json").exists():
        raise ValueError("Không tìm thấy dự án")
    return path


def read_project(pid):
    with LOCK:
        data = json.loads((project_path(pid) / "project.json").read_text(encoding="utf-8"))
    draft = Draft.model_validate(data['draft'])
    data['draft'] = draft.model_dump(mode='json')
    data['scene_current'] = not draft.prompt.strip() or draft.source_signature == signature(draft)
    owner = data.get('planning_owner')
    if data.get('state') == 'planning' and owner:
        try:
            process = psutil.Process(owner['pid'])
            active = process.is_running() and abs(process.create_time() - owner['created']) < 1
        except psutil.NoSuchProcess:
            active = False
        except psutil.AccessDenied:
            active = True
        if not active:
            data.update(state='error', error='Luồng dựng cảnh đã bị gián đoạn. Có thể tiếp tục từ checkpoint.',
                        failed_plan=owner['request'])
    contract = prompt_contract(draft.prompt)
    data['prompt_timing'] = {key: contract[key] for key in ('duration', 'duration_range', 'intervals')}
    if data.get('screenplay_signature') != signature(draft):
        data['screenplay'] = None
    if data.get('asset_preparation',{} ) and data['asset_preparation'].get('source_signature') != signature(draft):
        data['asset_preparation'] = None
    current = data.get("current_job")
    if current:
        data["job"] = status(current)
        if data["job"]["state"] == "failed" and not data.get('error'):
            data["error"] = data["job"].get("error", "Render thất bại")
    return data


def save_project(pid, **values):
    with LOCK:
        path = project_path(pid) / "project.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data.update(values)
        data["updated"] = datetime.now(timezone.utc).isoformat()
        write_json(path, data)
    return data


def create_project(draft=None):
    if draft is None:
        from .preferences import new_draft
        draft = new_draft()
    if draft.scene and draft.title == draft.scene.title:
        draft.title = topic_name(draft.scene.title, draft.scene.project_name)
        draft.scene.project_name = draft.title
    if draft.scene and draft.scene.prompt == draft.prompt:
        draft.source_signature = signature(draft)
    pid = uuid.uuid4().hex
    path = DATA / "projects" / pid
    path.mkdir(parents=True)
    now = datetime.now(timezone.utc).isoformat()
    data = {"id": pid, "created": now, "updated": now, "draft": draft.model_dump(mode="json"),
            "state": "idle", "error": None, "jobs": [], "current_job": None}
    write_json(path / "project.json", data)
    return data


def projects():
    result = []
    for p in (DATA / "projects").glob("*/project.json"):
        try:
            if json.loads(p.read_text(encoding="utf-8")).get('kind') == 'asset-generation':
                continue
            value = read_project(p.parent.name)
            result.append({"id": value["id"], "title": value["draft"]["title"], "updated": value["updated"],
                           "state": value.get("job", {}).get("state", value["state"]),
                           "current_job": value.get("current_job"), "has_scene": bool(value["draft"]["scene"])})
        except (ValueError, OSError):
            continue
    return sorted(result, key=lambda v: v["updated"], reverse=True)


def ensure_idle(project):
    if project["state"] in {"planning", "preparing_audio", "exporting", "paused"} or project.get("job", {}).get("state") in {"queued", "rendering", "encoding", "pausing", "paused"}:
        raise ValueError("Dự án đang xử lý. Hãy chờ tác vụ hiện tại hoàn tất.")


def delete_project(pid):
    """Remove a project and its frame caches; retain assets, exports and checkpoints."""
    from .project_cleanup import owned_jobs, shared_jobs, job_directory, run_cleanup
    with LOCK:
        source = project_path(pid).resolve()
        project_root = (DATA / 'projects').resolve()
        archive = (DATA / 'deleted-projects').resolve()
        target = archive / pid
        if source.parent != project_root or source.name != pid or archive.parent != DATA.resolve() or target.exists():
            raise ValueError('Không thể xóa dự án tại đường dẫn này')
        project = json.loads((source/'project.json').read_text(encoding='utf-8'))
        candidates = owned_jobs(pid, project, source, OUTPUTS)
        # Imported render results can be referenced by more than one project.
        shared = shared_jobs(project_root, excluding=pid)
        job_ids = sorted(candidates-shared)
        # Hide and cancel first: background threads must never publish after deletion.
        (source/'.deleted').touch()
        for jid in job_ids:
            try:
                folder = job_directory(OUTPUTS, jid)
                if folder.is_dir():
                    (folder/'.cancelled').touch()
            except (ValueError, OSError):
                continue
        stop_project_processes(source, job_ids)
        cleanup = {'project_id':pid,'pending_jobs':job_ids,'freed_bytes':0,
                   'preserved_shared_jobs':sorted(candidates & shared),'status':'pending'}
        write_json(source/'output-cleanup.json',cleanup)
        archive.mkdir(exist_ok=True)
        try:
            source.rename(target)
        except PermissionError:
            # Windows may still hold a planner log open. The tombstone keeps the
            # project deleted and its files intact until those handles close.
            pass
        manifest = (target if target.exists() else source)/'output-cleanup.json'
    cleanup = run_cleanup(manifest)
    return {'deleted': pid,'cleanup':cleanup}


def strict_schema(schema):
    """Codex structured output requires all object fields, nullable for optional values."""
    if isinstance(schema, dict):
        result = {}
        for k, v in schema.items():
            # Keep dictionary size constraints in local Pydantic validation.
            # Codex rejects them even inside an unused definition.
            if k in {"default", "title", "minProperties", "maxProperties", "discriminator"}:
                continue
            if k == "const":
                # Single-value Literals: structured output accepts enum, not const.
                result["enum"] = [v]
                continue
            if k == "oneOf":
                # Tagged unions stay unambiguous through their literal kind field.
                result["anyOf"] = strict_schema(v)
                continue
            if k in {"properties", "$defs"}:
                result[k] = {name: strict_schema(child) for name, child in v.items()}
            else:
                result[k] = strict_schema(v)
        if "prefixItems" in result:
            items = result.pop("prefixItems")
            result["items"] = items[0]
        if result.get("type") == "object":
            result["required"] = list(result.setdefault("properties", {}))
            result["additionalProperties"] = False
        return result
    if isinstance(schema, list):
        return [strict_schema(v) for v in schema]
    return schema


def planner_mcp_overrides(model_id=None, reasoning_effort=None):
    """Isolate planner plugins and set a per-task model without changing user config."""
    import tomllib
    home = Path(os.environ.get("CODEX_HOME", str(Path.home()/".codex")))
    config = home / "config.toml"
    values = tomllib.loads(config.read_text(encoding="utf-8")) if config.is_file() and (model_id is None or reasoning_effort is None) else {}
    if model_id is not None:values['model']=model_id
    if reasoning_effort is not None:values['model_reasoning_effort']=reasoning_effort
    args = ["--ignore-user-config", "-c", "features.apps=false", "-c", "features.plugins=false",
            "-c", "features.unbounded_connection_retries=false"]
    for key in ("model", "model_reasoning_effort"):
        if key in values:
            args += ["-c", key+"="+json.dumps(values[key])]
    if model_id is not None:
        args += ['-c', 'service_tier="default"']
    return args


def plan_scene(pid, draft, root, auto_render=False, render_mode="video"):
    try:
        if draft.renderer == 'unity' and (draft.generation_workflow != 'prepared' or draft.asset_generation_mode == 'full_ai'):
            raise ValueError('Unity hiện dùng luồng chuẩn bị asset: chọn Quy trình có assets và chế độ Tự động hoặc Ưu tiên thư viện.')
        if draft.renderer == 'unity':
            from .unity_backend import project_directory
            project_directory()
        if draft.generation_workflow == 'local':
            from .local_video import plan_project as compiler
        else:
            from .director import plan_project, plan_direct_project
            compiler = plan_direct_project if draft.asset_generation_mode == 'full_ai' else plan_project
        compiler(pid, draft, root, auto_render, render_mode)
    except ProcessPaused:
        pass
    except Exception as exc:
        save_project(pid, state="error", pause_requested=False, error=str(exc), planning_detail=None,
                     failed_plan={'signature': signature(draft), 'auto_render': auto_render, 'mode': render_mode})
        from .automatic_visual_review import schedule_if_pending
        schedule_if_pending(pid, exc)


def validate_voice_input(draft):
    if draft.voice_mode == 'upload' and not draft.voice_file:
        raise ValueError('Chọn hoặc tải lên file giọng đọc trước khi xuất video')
    if draft.voice_mode == 'tts' and not draft.narration.strip():
        raise ValueError('Nhập lời thuyết minh để tạo giọng đọc AI')


def start_plan(pid, auto_render=False, render_mode="video", asset_root=None):
    with LOCK:
        project = read_project(pid)
        ensure_idle(project)
        draft = Draft.model_validate(project["draft"])
        if not (draft.prompt.strip() or draft.script.strip()):
            raise ValueError("Nhập prompt mô tả video trước khi tạo")
        if auto_render and render_mode == 'video':
            validate_voice_input(draft)
        request = {'signature': signature(draft), 'auto_render': auto_render, 'mode': render_mode}
        owner = {'pid': os.getpid(), 'created': psutil.Process().create_time(), 'request': request}
        root = Path(asset_root) if asset_root else assets_dir()
        if project['state'] not in {'error','paused'}:
            save_project(pid,progress={},progress_stage=None)
        save_project(pid, state="planning", error=None, failed_plan=None, planning_owner=owner, pause_requested=False, interrupted_stage=None, resume_options={
            'auto_render':auto_render,'render_mode':render_mode,'asset_root':str(root)})
        POOL.submit(plan_scene, pid, draft, root, auto_render, render_mode)
    return read_project(pid)


def resume_process(pid):
    project = read_project(pid)
    quality = project.get('unity_quality') or {}
    if (project['state'] == 'error' and quality.get('failed_shots')
            and 'hình ảnh hoặc hành động chưa đạt' in str(project.get('error', ''))):
        # An explicit retry rechecks failed evidence once; accepted shots retain
        # their decisions. Automatic pending-service retries keep their checkpoint.
        if (project.get('automatic_visual_review') or {}).get('kind') != 'unity_quality' or (
                project.get('automatic_visual_review') or {}).get('status') != 'running':
            save_project(pid, unity_quality_recheck={'id':uuid.uuid4().hex,
                'visual_key':Path(quality['report']).parent.name,'shots':quality['failed_shots']})
    workflow_paused=project['state']=='paused' or (project['state']=='error' and project.get('pause_requested'))
    if workflow_paused:
        save_project(pid,state='error',pause_requested=False)
        project=read_project(pid)
    if project.get('kind') == 'asset-generation':
        from .assetgen import resume
        return resume(pid)
    if not workflow_paused and project.get('job',{}).get('state') == 'failed':
        return retry_render(pid)
    if not workflow_paused and project.get('job',{}).get('state') in {'paused','pausing'}:
        return control_render(pid,'resume')
    ensure_idle(project)
    if project['state'] != 'error':
        raise ValueError('Tác vụ này không có tiến trình bị dừng.')
    if pending := project.get('pending_unity_video'):
        return render_project(pid,pending['mode'])
    options = project.get('resume_options',{})
    if project.get('interrupted_stage') == 'exporting' and project.get('resume_export'):
        export=project['resume_export']
        save_project(pid,state='exporting',error=None)
        POOL.submit(run_export,pid,Path(export['options']),Path(export['path']),export['name'],export['description'],export['tags'])
        return read_project(pid)
    if project.get('interrupted_stage') == 'preparing_audio':
        return render_project(pid,options.get('render_mode','video'))
    return start_plan(pid,options.get('auto_render',True),options.get('render_mode','video'),options.get('asset_root'))


def _extend_for_uploaded_voice(scene, draft):
    if draft.voice_mode == 'upload' and draft.voice_file:
        from .audio import audio_duration, extend_scene_to_audio
        voice_path = asset_path(draft.voice_file, assets_dir())
        scene = extend_scene_to_audio(scene, audio_duration(voice_path))
    return scene


def scene_for_render(draft):
    if not draft.scene:
        raise ValueError("Hãy tạo cảnh bằng AI hoặc nạp cảnh mẫu trước")
    from .sounddesign import voice_and_music
    scene = voice_and_music(draft.scene.model_copy(deep=True), draft.music, draft.music_volume)
    scene.renderer = draft.renderer
    scene.project_name = (topic_name(scene.title, scene.project_name) if draft.title == 'Video mới'
                          else topic_name(draft.title))
    scene.cache_reusable_assets = draft.cache_reusable_assets and bool(draft.prompt.strip())
    scene.use_timed_voice = draft.voice_mode == 'auto'
    scene.audio_mode='full'
    scene.speech_enabled=draft.voice_mode=='auto'
    scene.voice_audio=draft.voice_file if draft.voice_mode=='upload' else None
    scene.voice_volume=draft.voice_volume;scene.duck_music=draft.duck_music
    if draft.generation_workflow == 'local':
        scene.samples = draft.samples
        from .audio import extend_scene_to_audio
        scene = extend_scene_to_audio(scene, max(scene.duration, draft.duration))
        scene.font = draft.font or scene.font
        if draft.music:
            scene.music = draft.music
        scene.music_volume = draft.music_volume
        return _extend_for_uploaded_voice(SceneSpec.model_validate(scene.model_dump()), draft)
    if scene.shots:
        # The compiled screenplay owns its timing, composition and audio.
        scene.samples = draft.samples
        if draft.music:scene.music=draft.music
        scene.music_volume=draft.music_volume
        return _extend_for_uploaded_voice(scene, draft)
    target_duration = max(draft.duration, scene.duration)
    factor = target_duration / scene.duration
    for obj in scene.objects:
        for key in obj.keyframes:
            key.time = round(key.time * factor, 5)
    for rig in scene.rigs:
        for bone in rig.bones:
            for key in bone.keyframes:
                key.time = round(key.time * factor, 5)
    scene.duration, scene.fps = target_duration, draft.fps
    scene.width, scene.height, scene.samples = draft.width, draft.height, draft.samples
    scene.voice_audio = draft.voice_file if draft.voice_mode == "upload" else None
    scene.audio, scene.music, scene.music_volume = None, draft.music or scene.music, draft.music_volume
    scene.voice_volume, scene.duck_music = draft.voice_volume, draft.duck_music
    scene.subtitles, scene.font = draft.subtitles, draft.font or scene.font
    return _extend_for_uploaded_voice(SceneSpec.model_validate(scene.model_dump()), draft)


def render_project(pid, mode):
    with LOCK:
        project = read_project(pid)
        ensure_idle(project)
        draft = Draft.model_validate(project["draft"])
        if mode == 'video':
            validate_voice_input(draft)
        if draft.prompt.strip() and (not draft.scene or draft.source_signature != signature(draft)
                                     or draft.scene.renderer != draft.renderer):
            return start_plan(pid, auto_render=True, render_mode=mode)
        if draft.scene and draft.scene.renderer == 'unity' and project.get('screenplay'):
            from .models import VideoPlan
            from .unity_layout_cache import storyboard_intent
            try:
                storyboard = VideoPlan.model_validate(project['screenplay'])
            except ValueError:
                return start_plan(pid, auto_render=True, render_mode=mode)
            if storyboard_intent(draft.scene) != storyboard_intent(storyboard):
                return start_plan(pid, auto_render=True, render_mode=mode)
        scene = scene_for_render(draft)
        root = assets_dir()
        if draft.prompt.strip() and draft.generation_workflow == 'prepared' and draft.asset_generation_mode != 'full_ai' and not (project.get('asset_preparation') or {}).get('ready'):
            return start_plan(pid, auto_render=True, render_mode=mode)
        preparation=project.get('asset_preparation')
        if scene.renderer == 'unity' and preparation and preparation.get('requirements'):
            from .unity_planner import validate_render_scene
            try:
                catalog = json.loads((project_path(pid)/'unity-preparation/unity-asset-catalog.json').read_text(encoding='utf-8'))
                if not isinstance(catalog, dict):
                    raise ValueError('Invalid saved assembly catalog')
                validate_render_scene(scene,catalog,draft,root)
            except (OSError, ValueError, KeyError, TypeError):
                return start_plan(pid, auto_render=True, render_mode=mode)
        if preparation and scene.renderer != 'unity':
            from .asset_preparation import check_scene_assets
            check_scene_assets(scene,root,preparation)
        else:
            validate_assets(scene,root)
        if abs(scene.duration - draft.duration) > .001:
            draft.scene = scene
            draft.duration = scene.duration
            draft.source_signature = signature(draft)
            save_project(pid, draft=draft.model_dump(mode='json'))
        timed_voice = scene.audio_mode != 'music_only' and scene.speech_enabled and any(shot.narration for shot in scene.shots)
        sound_design = scene.effects or scene.music_cues or scene.music_style != 'none'
        if mode == "video" and (scene.renderer == 'unity' or timed_voice or sound_design or draft.voice_mode == "tts"):
            save_project(pid, state="preparing_audio", error=None)
            if scene.renderer == 'unity':
                save_project(pid,pending_unity_video={'mode':mode},
                    resume_options={**project.get('resume_options',{}),'render_mode':mode})
            POOL.submit(prepare_and_render, pid, draft, scene, root, mode)
        else:
            job = submit(scene, mode, root, project_name=scene.project_name, project_id=pid)
            save_project(pid, current_job=job["id"], jobs=project["jobs"]+[job["id"]], state="ready", error=None)
    return read_project(pid)


def prepare_and_render(pid, draft, scene, root, mode):
    import asyncio
    from .audio import synthesize_narration, synthesize_cues, audio_duration, extend_scene_to_audio
    try:
        checkpoint(pid)
        progress(pid,'audio',0,1,'Đang chuẩn bị nhạc và âm thanh')
        if scene.audio_mode == 'music_only':
            pass
        elif scene.shots and scene.speech_enabled:
            def cue_progress(done, total):
                checkpoint(pid)
                progress(pid, 'audio', done, max(1,total), 'Đang tạo lời đọc theo cảnh')
            asyncio.run(synthesize_cues(scene, root, on_progress=cue_progress))
            from .audio import pace_plan_to_speech
            scene = pace_plan_to_speech(scene, root)
        elif draft.voice_mode == 'tts':
            folder = root / "voices"
            folder.mkdir(exist_ok=True)
            path = asset_path(scene.voice_audio, root) if scene.voice_audio else None
            if path is not None and path.name.startswith('tts-') and path.suffix.lower() == '.mp3':
                path = None
            if path is None or not path.is_file() or not path.stat().st_size:
                def tts_progress(done, total):
                    checkpoint(pid)
                    progress(pid, 'audio', done, max(1, total), 'Đang ghép lời đọc theo câu và thêm nhịp nghỉ')
                path, _ = asyncio.run(synthesize_narration(draft.narration, draft.voice_id, draft.rate,
                    folder / f"tts-{uuid.uuid4().hex}.wav", word_timing=bool(scene.subtitles),
                    on_progress=tts_progress))
            scene.voice_audio = path.relative_to(root).as_posix()
            scene = extend_scene_to_audio(scene, audio_duration(path))
        from .sounddesign import prepare_sound
        prepare_sound(scene, root)
        checkpoint(pid)
        if scene.renderer == 'unity' and mode == 'video':
            from .unity_quality import review_scene
            from .unity_assets import prepare
            from .asset_preparation import AssetPreparation
            latest = read_project(pid)
            prepared = latest.get('asset_preparation') or {}
            if not prepared.get('requirements'):
                raise ValueError('Unity cần asset đã chuẩn bị để kiểm tra bố cục và diễn hoạt trước khi xuất video')
            preparation = AssetPreparation.model_validate({key:prepared[key] for key in ('requirements','constraints')})
            catalog = prepare(preparation.requirements,root,project_path(pid)/'unity-preparation')
            scene = review_scene(pid,draft,scene,catalog,root)
            from .unity_quality import layouts_from_scene, _plan
            from .unity_layout_cache import LayoutContracts, save_layout_checkpoint
            save_layout_checkpoint(project_path(pid),layouts_from_scene(scene,catalog),
                LayoutContracts(_plan(scene,draft),catalog,draft,root))
        job = submit(scene, mode, root, project_name=scene.project_name or draft.title, project_id=pid)
        progress(pid,'audio',1,1)
        latest = read_project(pid)
        latest_draft = Draft.model_validate(latest['draft'])
        latest_draft.scene = scene
        latest_draft.duration = scene.duration
        latest_draft.source_signature = signature(latest_draft)
        save_project(pid, draft=latest_draft.model_dump(mode='json'))
        save_project(pid, current_job=job["id"], jobs=latest["jobs"]+[job["id"]], state="ready", error=None,
                     quality_job=None,planning_detail=None,pending_unity_video=None,interrupted_stage=None)
    except ProcessPaused:
        pass
    except Exception as exc:
        save_project(pid, state="error", pause_requested=False, interrupted_stage='preparing_audio',
                     error="Chưa hoàn tất chuẩn bị video: "+str(exc))
        from .automatic_visual_review import schedule_if_pending
        schedule_if_pending(pid, exc)


def control_render(pid, action):
    with LOCK:
        project = read_project(pid)
        if action == 'pause' and (project.get('automatic_visual_review') or {}).get('status') == 'waiting':
            from .automatic_visual_review import pause
            pause(pid)
            return read_project(pid)
        if project['state']=='paused' and action=='resume':
            return resume_process(pid)
        if project['state'] in {'planning','preparing_audio','exporting'}:
            if action!='pause':
                raise ValueError('Chờ hoàn tất bước hiện tại để tạm dừng.')
            save_project(pid,pause_requested=True)
            return read_project(pid)
        if project["state"] in {"planning", "preparing_audio", "exporting"} or not project.get("current_job"):
            raise ValueError("Dự án chưa có tác vụ render có thể điều khiển")
        control(project["current_job"], action)
        return read_project(pid)


def retry_render(pid):
    with LOCK:
        project = read_project(pid)
        ensure_idle(project)
        if pending := project.get('pending_unity_video'):
            return render_project(pid,pending['mode'])
        if project.get('interrupted_stage') == 'preparing_audio':
            return render_project(pid, project.get('resume_options', {}).get('render_mode','video'))
        if failed := project.get('failed_plan'):
            return start_plan(pid, auto_render=failed['auto_render'], render_mode=failed['mode'])
        if project['state'] == 'error' and not project['scene_current']:
            return start_plan(pid, auto_render=True)
        if not project.get("current_job"):
            raise ValueError("Dự án chưa có job render để tiếp tục")
        try:
            retry(project["current_job"])
        except ModelAssetError:
            if not project['draft']['prompt'].strip():
                raise
            return start_plan(pid, auto_render=True, render_mode=project['job']['mode'])
        save_project(pid, state="ready", error=None)
    return read_project(pid)


def export_asset(pid, job_id, name, names, description, tags):
    project = read_project(pid)
    ensure_idle(project)
    if job_id not in project["jobs"]:
        raise ValueError("Chỉ lưu asset từ bản render thuộc dự án này")
    info = status(job_id)
    if info["state"] != "completed":
        raise ValueError("Chờ bản render hoàn tất trước khi lưu asset")
    allowed = {name for name, _ in object_names(json.loads((job_path(job_id)/"scene.json").read_text(encoding="utf-8")))}
    if not names or not set(names).issubset(allowed):
        raise ValueError("Chọn ít nhất một đối tượng hợp lệ")
    if not name.strip() or len(name) > 100:
        raise ValueError("Tên asset phải dài từ 1 đến 100 ký tự")
    root = assets_dir()
    path = root / "generated" / (uuid.uuid4().hex+".glb")
    path.parent.mkdir(parents=True, exist_ok=True)
    options = project_path(pid) / f"export-{uuid.uuid4().hex}.json"
    write_json(options, {"blend": info["artifacts"]["scene.blend"], "output": str(path), "names": names})
    save_project(pid, state="exporting", error=None,resume_export={
        'options':str(options),'path':str(path),'name':name,'description':description,'tags':tags})
    POOL.submit(run_export, pid, options, path, name, description, tags)
    return {"state": "exporting"}


def run_export(pid, options, path, name, description, tags):
    try:
        checkpoint(pid)
        env = os.environ.copy()
        runtime = project_path(pid) / "blender-user"
        runtime.mkdir(exist_ok=True)
        env["BLENDER_USER_RESOURCES"] = str(runtime)
        with (project_path(pid)/"export.log").open("w",encoding="utf-8") as log:
            subprocess.run(blender_command()+[str(ROOT/"codex_blender"/"export_asset.py"),"--",str(options)],
                           cwd=ROOT, env=env, stdout=log, stderr=log, timeout=300, check=True)
        if not path.is_file():
            raise RuntimeError("Blender không tạo được GLB")
        write_json(path.with_suffix(".asset.json"), {"name": name, "description": description, "tags": tags,
                   "source": "blender", "preview": path.with_suffix(".png").relative_to(path.parent.parent).as_posix()})
        from .asset_manager import AssetManager
        AssetManager(path.parent.parent).sync_existing()
        save_project(pid, state="ready", error=None, pause_requested=False,last_saved_asset=str(path))
    except ProcessPaused:
        pass
    except Exception as exc:
        save_project(pid, state="error", pause_requested=False,error="Không lưu được asset: "+str(exc))
