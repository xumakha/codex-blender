"""Start/reuse the local Studio server and open the browser on Windows."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request
from urllib.error import HTTPError
import webbrowser
import psutil
from .config import DATA, ROOT, source_revision

URL="http://127.0.0.1:8765"


class StudioBusy(RuntimeError):
    """A running workflow requires the current server to remain alive."""


def project_is_running(project):
    if project.get('state') not in {'planning', 'preparing_audio', 'exporting'}:
        return False
    owner = project.get('planning_owner') if project.get('state') == 'planning' else None
    if not owner:
        # Older projects may not record an owner; avoid interrupting live work.
        return True
    try:
        process = psutil.Process(owner['pid'])
        return process.is_running() and abs(process.create_time() - owner['created']) < 1
    except psutil.NoSuchProcess:
        return False
    except (psutil.AccessDenied, KeyError, TypeError, ValueError):
        return True


def server_info():
    # Readiness must not wait for the complete asset/project/voice catalog.
    for endpoint, timeout in (('/api/health', 2), ('/api/bootstrap', 10)):
        try:
            with urllib.request.urlopen(URL+endpoint, timeout=timeout) as response:
                value = json.load(response)
                return value if isinstance(value,dict) and value.get('application')=='frame-studio' else None
        except HTTPError as exc:
            if endpoint == '/api/health' and exc.code == 404:
                continue  # Compatibility with Studio versions before /api/health.
            return None
        except (OSError, ValueError):
            return None
    return None


def server_present():
    """An unresponsive listener or recorded process must not get a duplicate."""
    if any(c.status == psutil.CONN_LISTEN and c.laddr.ip == '127.0.0.1' and c.laddr.port == 8765
           for c in psutil.net_connections(kind='tcp')):
        return True
    try:
        return psutil.pid_exists(int((DATA/'server.pid').read_text(encoding='ascii')))
    except (OSError, ValueError):
        return False


def ready(revision=None):
    info = server_info()
    return bool(info) and info.get('server_revision') == (revision or source_revision())


def stop_stale_server():
    """Restart only verified Studio processes belonging to this workspace."""
    for path in (DATA/'projects').glob('*/project.json'):
        if (path.parent/'.deleted').exists():
            continue
        try:
            project = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if project_is_running(project):
            raise StudioBusy('Studio đang xử lý tác vụ; giữ server hiện tại để bảo toàn tiến trình.')
    try:
        # Windows venv launchers spawn a child Python that owns the socket.
        # A failed retry may also have replaced server.pid with an exited PID.
        owners = {c.pid for c in psutil.net_connections(kind='tcp')
                  if c.status == psutil.CONN_LISTEN and c.laddr.ip == '127.0.0.1'
                  and c.laddr.port == 8765 and c.pid is not None}
        if len(owners) > 1:
            raise RuntimeError('Multiple processes are listening on the Studio port.')
        process = psutil.Process(next(iter(owners)) if owners else
                                 int((DATA/'server.pid').read_text(encoding='ascii')))
        args = process.cmdline()
        if Path(process.cwd()).resolve()!=ROOT.resolve() or 'codex_blender.cli' not in args or 'studio' not in args:
            raise RuntimeError('Không xác minh được server cũ của workspace. Đóng server Studio cũ rồi chạy lại start-studio.cmd.')
        children = process.children(recursive=True)
        # Verify every child before terminating anything.
        for child in children:
            if (Path(child.cwd()).resolve() != ROOT.resolve()
                    or 'codex_blender.cli' not in child.cmdline()
                    or 'studio' not in child.cmdline()):
                raise RuntimeError('Studio has an unrecognized child process; close it manually.')
        for child in reversed(children):
            child.terminate()
        for child in children:
            child.wait(timeout=10)
        process.terminate()
        process.wait(timeout=10)
    except psutil.NoSuchProcess:
        return
    except (OSError, ValueError, psutil.AccessDenied, psutil.TimeoutExpired) as exc:
        raise RuntimeError('Chưa dừng được Studio cũ. Đóng server cũ rồi chạy lại start-studio.cmd.') from exc


def main():
    DATA.mkdir(parents=True,exist_ok=True)
    revision = source_revision()
    info = server_info()
    if not info or info.get('server_revision') != revision:
        if info or server_present():
            print('Updating Frame Studio server...')
            try:
                stop_stale_server()
            except StudioBusy:
                print('Studio is processing a task. Opening the current server; update deferred.')
                print('After the task finishes, run start-studio.cmd again to apply the update.')
                print('Frame Studio: '+URL)
                webbrowser.open(URL)
                return
        flags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0
        with (DATA/"server.log").open("a",encoding="utf-8") as log:
            proc=subprocess.Popen([sys.executable,"-m","codex_blender.cli","studio"],cwd=ROOT,stdin=subprocess.DEVNULL,
                                  stdout=log,stderr=log,creationflags=flags,start_new_session=os.name!="nt")
        (DATA/"server.pid").write_text(str(proc.pid),encoding="ascii")
        for _ in range(40):
            if ready(revision):break
            if proc.poll() is not None:
                raise RuntimeError("Không khởi động được Studio. Xem studio-data/server.log; cổng 8765 có thể đang được dùng.")
            time.sleep(.25)
        else:raise RuntimeError("Studio chưa phản hồi. Xem studio-data/server.log")
    print("Frame Studio: "+URL)
    webbrowser.open(URL)


if __name__=="__main__":main()
