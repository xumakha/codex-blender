"""Delete project-owned frame caches, preserving exports and reusable libraries."""
import json
import logging
from pathlib import Path
import re
import shutil
import threading
import time

from .jobs import write_json

_LOCK = threading.RLock()
_TIMERS = {}
DELAYS = (1, 5, 15)
LOGGER = logging.getLogger(__name__)


class CleanupPending(OSError):
    def __init__(self, message, freed_bytes):
        super().__init__(message)
        self.freed_bytes = freed_bytes


def _read(path):
    try:
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _linked(path):
    return path.is_symlink() or bool(getattr(path.lstat(), 'st_file_attributes', 0) & 0x400)


def job_directory(root, jid):
    root = Path(root).resolve()
    if not isinstance(jid, str) or not re.fullmatch('[0-9a-f]{32}', jid):
        raise ValueError('Invalid cleanup job ID')
    path = root/jid
    if path.exists() and _linked(path):
        raise ValueError('Render job is a filesystem link')
    if path.resolve().parent != root:
        raise ValueError('Render job is outside outputs')
    return path


def referenced_jobs(project, folder):
    values = project.get('jobs', [])
    ids = {value for value in values if isinstance(value, str)} if isinstance(values, list) else set()
    ids.update(project.get(key) for key in ('current_job', 'quality_job') if isinstance(project.get(key), str))
    records = [*(folder/'unity-quality').glob('*/preview-job.json'), *folder.glob('*-render.json')]
    ids.update(_read(record).get('id') for record in records if not _linked(record))
    return {value for value in ids if isinstance(value, str) and re.fullmatch('[0-9a-f]{32}', value)}


def owned_jobs(pid, project, folder, outputs):
    ids = referenced_jobs(project, folder)
    for entry in Path(outputs).glob('*/status.json'):
        try:
            job_directory(outputs, entry.parent.name)
            if _read(entry).get('project_id') == pid:
                ids.add(entry.parent.name)
        except (OSError, ValueError):
            continue
    return ids


def shared_jobs(projects, excluding=None):
    ids = set()
    for entry in Path(projects).glob('*/project.json'):
        if entry.parent.name == excluding or (entry.parent/'.deleted').exists():
            continue
        ids.update(referenced_jobs(_read(entry), entry.parent))
    return ids


def _tree_size(path):
    """Reject linked directories before a recursive operation can reach them."""
    if _linked(path):
        raise ValueError('Frame cache contains a filesystem link')
    if path.is_file():
        return path.stat().st_size
    return sum(_tree_size(child) for child in path.iterdir())


def clean_job(outputs, jid, libraries):
    job = job_directory(outputs, jid)
    if not job.exists():
        return 0
    if not (job/'.cancelled').is_file():
        raise ValueError('Cleanup requires a cancelled project job')
    # Unity is a separate Editor process: let its next tick acknowledge cancellation.
    deadline = time.monotonic()+3
    while _read(job/'unity-status.json').get('state') == 'rendering':
        if time.monotonic() >= deadline:
            raise OSError('Unity has not acknowledged render cancellation')
        time.sleep(.1)
    protected = [Path(path).resolve() for path in libraries]
    saved_library = _read(job/'status.json').get('assets_directory')
    if saved_library:
        if not isinstance(saved_library,str):
            raise ValueError('Invalid saved asset library path')
        protected.append(Path(saved_library).resolve())
    targets = []
    for name in ('frames', 'review'):
        target = job/name
        if not target.exists() and not target.is_symlink():
            continue
        resolved = target.resolve()
        if (resolved.parent != job.resolve() or _linked(target)
                or any(resolved.is_relative_to(root) or root.is_relative_to(resolved) for root in protected)):
            raise ValueError('Frame cache overlaps a protected library or linked path')
        targets.append((target, _tree_size(target)))
    freed = 0
    for target, before in targets:
        # Revalidate the absolute operation target immediately before removal.
        job_directory(outputs, jid)
        if target.resolve().parent != job.resolve() or _linked(target):
            raise CleanupPending('Frame cache path changed during cleanup', freed)
        try:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        except OSError as exc:
            # Earlier directories can already have been removed; the durable
            # manifest will retry locked paths, never report full success.
            try:
                remaining = _tree_size(target) if target.exists() else 0
                freed += max(0,before-remaining)
            except (OSError,ValueError):
                pass
            raise CleanupPending(str(exc),freed) from exc
        freed += before
    return freed


def run_cleanup(manifest, attempt=0):
    """Retry Windows locks automatically, with a durable manifest for restarts."""
    manifest = Path(manifest)
    with _LOCK:
        previous = _TIMERS.pop(str(manifest), None)
        if previous:
            previous.cancel()
        from . import studio, config
        roots = {(studio.DATA/name).resolve() for name in ('projects','deleted-projects')}
        if (manifest.name != 'output-cleanup.json' or manifest.parent.parent.resolve() not in roots
                or not re.fullmatch('[0-9a-f]{32}',manifest.parent.name)
                or _linked(manifest.parent) or not (manifest.parent/'.deleted').is_file()):
            raise ValueError('Cleanup manifest is outside a deleted project')
        state = _read(manifest)
        if not state:
            return {}
        # Roots come from this installation, never from editable manifest paths.
        active = shared_jobs(studio.DATA/'projects')
        pending, errors = [], {}
        libraries = [config.ASSETS, config.assets_dir()]
        for jid in state.get('pending_jobs', []):
            if jid in active:
                state.setdefault('preserved_shared_jobs', []).append(jid)
                continue
            try:
                state['freed_bytes'] = state.get('freed_bytes', 0)+clean_job(studio.OUTPUTS, jid, libraries)
            except (OSError, ValueError) as exc:
                state['freed_bytes'] = state.get('freed_bytes',0)+getattr(exc,'freed_bytes',0)
                pending.append(jid)
                errors[jid] = str(exc)
        state.update(pending_jobs=pending, errors=errors, status='pending' if pending else 'completed')
        write_json(manifest, state)
        if pending and attempt < len(DELAYS):
            old = _TIMERS.pop(str(manifest), None)
            if old:
                old.cancel()
            timer = threading.Timer(DELAYS[attempt], run_cleanup, args=(manifest, attempt+1))
            timer.daemon = True
            _TIMERS[str(manifest)] = timer
            timer.start()
        return state


def restore():
    from . import studio
    roots = (studio.DATA/'deleted-projects', studio.DATA/'projects')
    for root in roots:
        for manifest in root.glob('*/output-cleanup.json'):
            if (manifest.parent/'.deleted').is_file() and _read(manifest).get('pending_jobs'):
                try:
                    run_cleanup(manifest)
                except (OSError,ValueError) as exc:
                    LOGGER.warning('Could not restore frame cleanup for %s: %s',manifest,exc)


def stop():
    with _LOCK:
        for timer in _TIMERS.values():
            timer.cancel()
        _TIMERS.clear()
