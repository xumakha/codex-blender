"""Loopback-only local web UI. No cloud hosting or API key storage."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid
import logging
from contextlib import asynccontextmanager

from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.exceptions import HTTPException
from starlette.responses import JSONResponse, FileResponse
from starlette.routing import Route, Mount
from starlette.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.background import BackgroundTask

from .config import ROOT, OUTPUTS, assets_dir, asset_path, blender_command, codex_command, source_revision
from .models import SceneSpec
from .jobs import status, job_path
from . import studio, library, asset_transfer
from .server_control import schedule_shutdown
from .audio import VOICES, voice_options, synthesize_narration

SERVER_REVISION = source_revision()
LOGGER = logging.getLogger(__name__)


class LocalRequests(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            if request.headers.get("x-studio-request") != "1":
                return JSONResponse({"error": "Yêu cầu không hợp lệ"}, status_code=403)
            origin = request.headers.get("origin")
            if origin and origin != f"{request.url.scheme}://{request.headers.get('host')}":
                return JSONResponse({"error": "Chỉ chấp nhận giao diện trên máy này"}, status_code=403)
            try:
                importing = request.url.path == '/api/library/import'
                limit = asset_transfer.MAX_ARCHIVE_BYTES + 1024**2 if importing else 210*1024*1024
                if int(request.headers.get("content-length", 0)) > limit:
                    message = 'Gói assets vượt quá 2 GB' if importing else 'File quá lớn (tối đa 200 MB)'
                    return JSONResponse({"error": message}, status_code=413)
            except ValueError:
                return JSONResponse({"error": "Content-Length không hợp lệ"}, status_code=400)
        try:
            response = await call_next(request)
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers['Cache-Control'] = 'no-store' if request.url.path.startswith('/api/') else 'no-cache'
            return response
        except (ValueError, OSError, RuntimeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except Exception:
            request_id = uuid.uuid4().hex[:12]
            LOGGER.exception('Studio request failed: %s %s [%s]',request.method,request.url.path,request_id)
            return JSONResponse({'error':f'Studio gặp lỗi khi xử lý yêu cầu. Mã tra cứu: {request_id}. Xem studio-data/server.log.',
                                 'request_id':request_id},status_code=500)


async def error_handler(request, exc):
    return JSONResponse({"error": str(exc)}, status_code=400)


async def http_error_handler(request, exc):
    if request.url.path.startswith('/api/'):
        message = 'API không có trong server đang chạy. Chạy lại start-studio.cmd để cập nhật Studio.' if exc.status_code==404 else f'Yêu cầu API không được hỗ trợ (HTTP {exc.status_code}).'
        return JSONResponse({'error':message},status_code=exc.status_code)
    return JSONResponse({'error':str(exc.detail)},status_code=exc.status_code)


async def health(request):
    return JSONResponse({'application': 'frame-studio', 'server_revision': SERVER_REVISION})


def bootstrap(request):
    # Starlette runs synchronous endpoints in its thread pool, leaving HTTP
    # acceptance and readiness responsive while a large library is scanned.
    try:
        codex_available = bool(codex_command())
    except RuntimeError:
        codex_available = False
    try:
        command, error = blender_command(), None
    except Exception as exc:
        command, error = None, str(exc)
    return JSONResponse({"application": "frame-studio", "server_revision": SERVER_REVISION, "settings": library.settings(), "assets": library.catalog(), "projects": studio.projects(),
                         "voices": voice_options(), "blender_ready": bool(command), "blender_error": error,
                         "codex_available": codex_available, "capabilities": ["delete_project", "delete_project_frames", "shutdown_server", "named_video_downloads", "codex_account", "codex_usage", "optional_integrations"]})


async def shutdown_server(request):
    if (await request.json()).get('confirm') is not True:
        raise ValueError('Cần xác nhận tắt server và ngắt các tác vụ đang chạy')
    return JSONResponse({'state': 'stopping'}, background=BackgroundTask(schedule_shutdown))


async def list_library(request):
    return JSONResponse({"assets": library.catalog(), "settings": library.settings()})


async def export_library(request):
    path = await run_in_threadpool(asset_transfer.export_library, assets_dir())
    return JSONResponse({'download_url': '/api/library/exports/' + path.name})


async def library_archive(request):
    name = request.path_params['name']
    if not name.endswith('.zip') or not name.replace('-', '').replace('_', '').replace('.', '').isalnum():
        raise ValueError('Gói assets không hợp lệ')
    path = asset_transfer.target_path(asset_transfer.work_directory(), name)
    if not path.is_file():
        raise ValueError('Gói assets không còn sẵn. Bấm Xuất assets để tạo lại.')
    return FileResponse(path, media_type='application/zip', filename='studio-assets.zip',
                        background=BackgroundTask(path.unlink, missing_ok=True))


async def import_library(request):
    root = assets_dir()
    async with request.form(max_files=1, max_fields=0, max_part_size=1024**2) as form:
        file = form.get('file')
        if not file or not hasattr(file, 'filename') or not file.filename.lower().endswith('.zip'):
            raise ValueError('Chọn gói ZIP được tạo bằng nút Xuất assets')
        result = await run_in_threadpool(asset_transfer.import_library, file.file, root)
    return JSONResponse(result)


async def asset_generations(request):
    from . import assetgen
    if request.method == 'POST':
        try:
            draft = assetgen.AssetRequest.model_validate(await request.json())
        except ValueError:
            raise ValueError('Nhập tên, ảnh PNG/JPG và mô tả tối đa 10000 ký tự. Chế độ nhiều asset cần đúng 1 ảnh; tối đa 40 món.') from None
        return JSONResponse(assetgen.start(draft),status_code=202)
    return JSONResponse(assetgen.collection())


async def resume_asset_generation(request):
    from . import assetgen
    return JSONResponse(assetgen.resume(request.path_params['pid']),status_code=202)


async def asset_generation_detail(request):
    from . import assetgen
    return JSONResponse(assetgen.public(request.path_params['pid']))


async def asset_generation_artifact(request):
    from . import assetgen
    name = request.path_params['name']
    path = assetgen.artifact(request.path_params['pid'],name,request.path_params.get('item_id'))
    return FileResponse(path,filename=name if request.query_params.get('download') else None)


async def elevenlabs_credentials(request):
    from . import credentials
    if request.method == 'POST':
        return JSONResponse(credentials.save_elevenlabs((await request.json()).get('api_key')))
    if request.method == 'DELETE':
        return JSONResponse(credentials.delete_elevenlabs())
    return JSONResponse(credentials.status())


def codex_usage(request):
    from .codex_auth import auth, ACTIVE
    from .codex_usage import read_usage, usage_windows
    account = auth.status()
    if account['method'] == 'chatgpt' and account['login']['state'] not in ACTIVE:
        try:
            return JSONResponse(read_usage())
        except (OSError, ValueError, RuntimeError):
            pass
    return JSONResponse(usage_windows(None))


def codex_account(request):
    from .codex_auth import auth
    if request.method == 'POST':
        return JSONResponse(auth.start(), status_code=202)
    if request.method == 'DELETE':
        return JSONResponse(auth.cancel())
    return JSONResponse(auth.status(refresh=request.query_params.get('refresh') == '1'))


async def gemini_settings(request):
    from . import gemini
    if request.method == 'POST':
        return JSONResponse(await run_in_threadpool(gemini.configure,await request.json()))
    if request.method == 'DELETE':
        return JSONResponse(await run_in_threadpool(gemini.delete_key))
    return JSONResponse(gemini.status())


def check_gemini(request):
    from .gemini import check, GeminiUnavailable
    try:
        return JSONResponse(check())
    except GeminiUnavailable as exc:
        return JSONResponse({'reachable':False,'message':str(exc)})


async def animation_library(request):
    from . import mixamo
    if request.method=='GET':return JSONResponse(await run_in_threadpool(mixamo.catalog))
    async with request.form(max_files=1,max_fields=1,max_part_size=200*1024*1024) as form:
        file=form.get('file')
        if not file or not getattr(file,'filename',None):raise ValueError('Chọn FBX để nhập')
        result=await run_in_threadpool(mixamo.import_fbx,file.file,file.filename,form.get('name',''))
    return JSONResponse(result,status_code=202)


async def project_collection(request):
    if request.method == "GET":
        return JSONResponse(studio.projects())
    body = await request.json()
    template = body.get("template")
    if template in {"product", "elevator"}:
        name = "product.json" if template == "product" else "elevator-opening-5s.json"
        scene = SceneSpec.model_validate_json((ROOT/"examples"/name).read_text(encoding="utf-8"))
        draft = studio.Draft(title=scene.title, prompt=scene.prompt, script=scene.content, scene=scene,
                             duration=scene.duration, fps=scene.fps, width=scene.width, height=scene.height,
                             font=scene.font, music=scene.audio)
    else:
        from .preferences import new_draft
        draft = new_draft(body.get("draft", {}))
    return JSONResponse(studio.create_project(draft),status_code=201)


async def user_preferences(request):
    from . import preferences
    return JSONResponse(preferences.read() if request.method=='GET' else preferences.save(await request.json()))


async def project_detail(request):
    pid = request.path_params["pid"]
    if request.method == 'DELETE':
        return JSONResponse(studio.delete_project(pid))
    if request.method == "GET":
        return JSONResponse(studio.read_project(pid))
    project = studio.read_project(pid)
    studio.ensure_idle(project)
    draft = studio.Draft.model_validate(await request.json())
    return JSONResponse(studio.save_project(pid, draft=draft.model_dump(mode="json"), error=None))


async def plan(request):
    body = await request.json()
    return JSONResponse(studio.start_plan(request.path_params["pid"], auto_render=body.get("auto_render") is True))


async def local_video_context(request):
    from .local_video import generator_prompt, demo
    root = assets_dir()
    if request.method == 'POST':
        body = await request.json()
        query = str(body.get('query', ''))[:70002]
        return JSONResponse({'prompt': await run_in_threadpool(generator_prompt, root, query)})
    return JSONResponse(await run_in_threadpool(demo, root))


async def render(request):
    mode = (await request.json()).get("mode", "preview")
    if mode not in {"preview","video"}:
        raise ValueError("Chế độ render không hợp lệ")
    return JSONResponse(studio.render_project(request.path_params["pid"], mode))


async def export(request):
    body = await request.json()
    if not isinstance(body.get("names"),list) or len(body["names"]) > 150:
        raise ValueError("Danh sách đối tượng không hợp lệ")
    return JSONResponse(studio.export_asset(request.path_params["pid"], body["job_id"], str(body.get("name","")),
                                           body["names"], str(body.get("description",""))[:3000],
                                           [str(t)[:50] for t in body.get("tags",[])][:20]))


async def retry_render(request):
    return JSONResponse(studio.retry_render(request.path_params["pid"]))


async def control_render(request):
    return JSONResponse(studio.control_render(request.path_params["pid"], request.path_params["action"]))


async def voice_preview(request):
    import hashlib
    body = await request.json()
    root = assets_dir()
    folder = root / "voices"
    folder.mkdir(parents=True,exist_ok=True)
    text=str(body.get('text','Xin chào! Đây là giọng đọc cho video của bạn.'))[:300]
    voice=body.get('voice',VOICES[0]['id'])
    rate=int(body.get('rate',0))
    selected=next((item for item in voice_options() if item['id']==voice),None)
    edge=selected is not None and not selected.get('provider')
    digest=hashlib.sha256(json.dumps([voice,rate,text],ensure_ascii=False).encode('utf-8')).hexdigest()[:32]
    output = folder / (f'preview-edge-{digest}.wav' if edge else f'preview-{uuid.uuid4().hex}.wav')
    if edge and output.is_file() and output.stat().st_size:
        return JSONResponse({'path':output.relative_to(root).as_posix()})
    try:
        await synthesize_narration(text,voice,rate,output)
    except Exception as exc:
        raise RuntimeError("Chưa tạo được giọng đọc: "+str(exc).rstrip('. ')+". Bạn vẫn có thể tải file voice có sẵn.") from exc
    return JSONResponse({"path": output.relative_to(root).as_posix()})


async def uploads(request):
    async with request.form(max_files=1, max_fields=5, max_part_size=200*1024*1024) as form:
        file = form.get("file")
        if not file or not hasattr(file,"filename"):
            raise ValueError("Chọn một file để tải lên")
        root, path = library.upload_path(file.filename, form.get("category", "images"))
        count = 0
        try:
            with path.open("xb") as out:
                while chunk := await file.read(1024*1024):
                    count += len(chunk)
                    if count > 200*1024*1024:
                        raise ValueError("File vượt quá 200 MB")
                    out.write(chunk)
            if not count:
                raise ValueError("File rỗng")
        except Exception:
            path.unlink(missing_ok=True)
            raise
    return JSONResponse({"path":path.relative_to(root).as_posix(),"assets":library.catalog(root)})


async def asset_file(request):
    path = asset_path(request.query_params.get("path", ""))
    if path.suffix.lower() not in library.KINDS:
        raise ValueError("Không thể mở loại file này")
    return FileResponse(path)


async def configure(request):
    return JSONResponse(library.set_directory((await request.json())["assets_directory"]))


def pick_folder():
    # Opens only when the user clicks the folder picker; never at server startup.
    program = "import tkinter as t;from tkinter import filedialog;r=t.Tk();r.withdraw();r.attributes('-topmost',True);print(filedialog.askdirectory(title='Chọn thư mục assets cố định'));r.destroy()"
    result = subprocess.run([sys.executable,"-X","utf8","-c",program],capture_output=True,text=True,encoding="utf-8",timeout=180)
    if result.returncode:
        raise RuntimeError("Không mở được hộp chọn thư mục. Hãy dán đường dẫn thư mục vào ô cài đặt.")
    return result.stdout.strip()


async def folder_picker(request):
    return JSONResponse({"path": await run_in_threadpool(pick_folder)})


async def job_detail(request):
    return JSONResponse(status(request.path_params["jid"]))


async def job_artifact(request):
    name = request.path_params["name"]
    jid = request.path_params["jid"]
    details = status(jid) if name.endswith('.mp4') else None
    named_video = details['video_filename'] if details else None
    if name not in {"preview.png","scene.blend","scene.json","video.mp4","render.log","ngoi-nha-10-tang-5s.mp4",named_video}:
        raise ValueError("File kết quả không hợp lệ")
    # Both public names stream the stable artifact, so renames cannot invalidate old jobs.
    path = job_path(jid)/('video.mp4' if name == named_video else name)
    if not path.is_file():
        return JSONResponse({"error":"File chưa sẵn sàng"},status_code=404)
    filename = named_video if name in {'video.mp4', named_video} else name
    return FileResponse(path,filename=filename if request.query_params.get("download") else None)


async def history(request):
    result=[]
    for p in sorted(OUTPUTS.glob("*/status.json"),key=lambda p:p.stat().st_mtime,reverse=True)[:100]:
        try:
            result.append(status(p.parent.name))
        except (ValueError,OSError):
            pass
    return JSONResponse(result)


async def import_job(request):
    jid=(await request.json())["job_id"]
    scene=SceneSpec.model_validate_json((job_path(jid)/"scene.json").read_text(encoding="utf-8"))
    project=studio.create_project(studio.Draft(renderer=scene.renderer,title=scene.title, prompt=scene.prompt,script=scene.content,
        duration=scene.duration,fps=scene.fps,width=scene.width,height=scene.height,scene=scene,font=scene.font,
        music=scene.music or scene.audio,voice_mode="upload" if scene.voice_audio else "none",voice_file=scene.voice_audio))
    return JSONResponse(studio.save_project(project["id"],current_job=jid,jobs=[jid]))


async def processes(request):
    result=[]
    for path in (studio.DATA/'projects').glob('*/project.json'):
        try:
            project=studio.read_project(path.parent.name)
            job=project.get('job') or {}
            state=project['state'] if project['state'] in {'planning','preparing_audio','exporting','error','paused'} else job.get('state',project['state'])
            items=project.get('asset_items',[])
            result.append({'id':project['id'],'title':project['draft']['title'],
                'kind':project.get('kind','video'),'state':state,'updated':project['updated'],
                'stage':project.get('asset_stage') or project.get('planning_detail') or state,
                'error':project.get('error'),'frames_rendered':job.get('frames_rendered',0),
                'frames_total':job.get('frames_total',0),'items_total':len(items),
                'items_completed':sum(i['state']=='completed' for i in items),
                'can_resume':state in {'error','failed','paused','pausing'} or any(i['state']!='completed' for i in items) and state=='ready'})
        except (ValueError,OSError):
            continue
    return JSONResponse(sorted(result,key=lambda p:p['updated'],reverse=True))


async def asset_registry(request):
    from .asset_manager import AssetManager
    manager=AssetManager()
    if request.method=='POST':return JSONResponse(manager.sync_existing())
    return JSONResponse(manager.search(request.query_params.get('q',''),category=request.query_params.get('category')))


async def resume_process(request):
    return JSONResponse(studio.resume_process(request.path_params['pid']),status_code=202)


@asynccontextmanager
async def lifespan(app):
    for p in (studio.DATA / "projects").glob("*/project.json"):
        if (p.parent/'.deleted').exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        if data.get("state") in {"planning", "preparing_audio", "exporting"}:
            extra = {'asset_stage':'failed'} if data.get('kind') == 'asset-generation' else {}
            studio.save_project(p.parent.name, state="error", interrupted_stage=data['state'], error="Tác vụ đã bị ngắt khi đóng app. Tiến trình đã lưu; bấm Tiếp tục để xử lý phần còn lại.", **extra)
    from .automatic_visual_review import restore, stop
    restore()
    from . import project_cleanup
    project_cleanup.restore()
    try:
        yield
    finally:
        from .codex_auth import auth
        await run_in_threadpool(auth.cancel)
        stop()
        project_cleanup.stop()


async def visual_reviews(request):
    from .manual_visual_review import list_reviews, decide
    project=studio.project_path(request.path_params['pid'])
    if request.method=='GET':
        return JSONResponse(await run_in_threadpool(list_reviews,project,current=request.query_params.get('current')=='1'))
    body=await request.json()
    if type(body.get('approve')) is not bool:
        raise ValueError('Quyết định duyệt phải là true hoặc false')
    result=await run_in_threadpool(decide,project,assets_dir(),
        body.get('record',''),body['approve'],str(body.get('note','')))
    state=studio.read_project(request.path_params['pid'])
    if state['state']=='error' and not state.get('pause_requested'):
        await run_in_threadpool(studio.resume_process,request.path_params['pid'])
        result['resumed']=True
    return JSONResponse(result)


async def visual_review_image(request):
    from .manual_visual_review import record_path, evidence_image
    project=studio.project_path(request.path_params['pid'])
    value=json.loads(record_path(project,request.query_params.get('record','')).read_text(encoding='utf-8'))
    index=int(request.query_params.get('index','0'))
    if not 0<=index<len(value.get('images',[])):
        raise ValueError('Ảnh preview không tồn tại')
    path=await run_in_threadpool(evidence_image,value,index,project,assets_dir())
    return FileResponse(path)


routes=[Route('/api/health',health),Route("/api/preferences",user_preferences,methods=["GET","POST"]),Route("/api/bootstrap",bootstrap),Route("/api/library",list_library),Route("/api/projects",project_collection,methods=["GET","POST"]),
    Route('/api/projects/{pid}/visual-reviews',visual_reviews,methods=['GET','POST']),
    Route('/api/projects/{pid}/visual-reviews/image',visual_review_image),
    Route('/api/library/export',export_library,methods=['POST']),
    Route('/api/library/import',import_library,methods=['POST']),
    Route('/api/library/exports/{name}',library_archive),
    Route('/api/server/shutdown',shutdown_server,methods=['POST']),
    Route('/api/processes',processes),
    Route('/api/asset-registry',asset_registry,methods=['GET','POST']),
    Route('/api/processes/{pid}/resume',resume_process,methods=['POST']),
    Route('/api/asset-generations',asset_generations,methods=['GET','POST']),
    Route('/api/asset-generations/{pid}',asset_generation_detail),
    Route('/api/asset-generations/{pid}/resume',resume_asset_generation,methods=['POST']),
    Route('/api/asset-generations/{pid}/files/{name}',asset_generation_artifact),
    Route('/api/asset-generations/{pid}/items/{item_id}/files/{name}',asset_generation_artifact),
    Route('/api/local-video/context', local_video_context, methods=['GET', 'POST']),
    Route("/api/projects/{pid}/control/{action}",control_render,methods=["POST"]),
    Route("/api/projects/{pid}",project_detail,methods=["GET","PUT","DELETE"]),Route("/api/projects/{pid}/plan",plan,methods=["POST"]),
    Route("/api/projects/{pid}/render",render,methods=["POST"]),Route("/api/projects/{pid}/retry",retry_render,methods=["POST"]),Route("/api/projects/{pid}/export",export,methods=["POST"]),
    Route("/api/voice-preview",voice_preview,methods=["POST"]),Route("/api/uploads",uploads,methods=["POST"]),
    Route("/api/credentials/elevenlabs",elevenlabs_credentials,methods=["GET","POST","DELETE"]),
    Route('/api/codex/account',codex_account,methods=['GET','POST','DELETE']),
    Route('/api/codex/usage',codex_usage,methods=['POST']),
    Route('/api/gemini',gemini_settings,methods=['GET','POST','DELETE']),
    Route('/api/gemini/check',check_gemini,methods=['POST']),
    Route('/api/animations/mixamo',animation_library,methods=['GET','POST']),
    Route("/api/assets/file",asset_file),Route("/api/settings",configure,methods=["POST"]),Route("/api/folder-picker",folder_picker,methods=["POST"]),
    Route("/api/jobs",history),Route("/api/jobs/{jid}",job_detail),Route("/api/jobs/{jid}/{name}",job_artifact),
    Route("/api/import-job",import_job,methods=["POST"]),
    Mount("/",StaticFiles(directory=Path(__file__).parent/"web",html=True),name="web")]
app=Starlette(routes=routes,lifespan=lifespan,exception_handlers={ValueError:error_handler,OSError:error_handler,RuntimeError:error_handler,HTTPException:http_error_handler})
app.add_middleware(LocalRequests)
app.add_middleware(TrustedHostMiddleware,allowed_hosts=["localhost","127.0.0.1","testserver","[::1]"])


def main(port=8765):
    import uvicorn
    from .unity_sync import start_background
    sync_stop = start_background()
    try:
        if sys.platform == 'win32':
            import asyncio
            # A cancelled incoming connection can raise WinError 64 in
            # Proactor's AcceptEx and permanently close the listening socket.
            # Use a selector only for HTTP; worker/audio loops keep their
            # default policy and Windows subprocess support.
            server = uvicorn.Server(uvicorn.Config(app, host='127.0.0.1', port=port))
            with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                runner.run(server.serve())
        else:
            uvicorn.run(app,host="127.0.0.1",port=port)
    finally:
        if sync_stop:
            sync_stop.set()


if __name__=="__main__":
    main()
