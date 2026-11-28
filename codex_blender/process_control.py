"""Pause project workflows at durable stage boundaries."""


class ProcessPaused(Exception):
    pass


class ProjectDeleted(ProcessPaused, ValueError):
    """Stop project tasks without writing errors or publishing further results."""


def stop_project_processes(folder, job_ids):
    """Stop only subprocesses whose arguments identify this project or its jobs."""
    import os
    from pathlib import Path
    import psutil
    prefix = str(Path(folder).resolve()).casefold() + os.sep
    jobs = set(job_ids)
    current = psutil.Process()
    candidates = current.children(recursive=True)
    # Render workers can outlive a previous Studio server.
    from .jobs import job_path
    import json
    for jid in jobs:
        try:
            data = json.loads((job_path(jid)/'status.json').read_text(encoding='utf-8'))
            worker = psutil.Process(data['pid'])
            if abs(worker.create_time()-data['process_created']) < 1:
                candidates.append(worker)
        except (OSError, ValueError, KeyError, psutil.Error):
            continue
    targets = {}
    for process in candidates:
        try:
            args = process.cmdline()
            matches_folder = any(str(arg).strip('"').casefold().startswith(prefix) for arg in args)
            matches_job = 'codex_blender.worker' in args and bool(jobs.intersection(args))
            if process.pid == current.pid or not (matches_folder or matches_job):
                continue
            for child in process.children(recursive=True):
                targets[child.pid] = child
            targets[process.pid] = process
        except psutil.NoSuchProcess:
            continue
    for process in reversed(list(targets.values())):
        try:
            process.terminate()
        except psutil.NoSuchProcess:
            pass
    _, remaining = psutil.wait_procs(list(targets.values()), timeout=2)
    for process in remaining:
        try:
            process.kill()
        except psutil.NoSuchProcess:
            pass


def checkpoint(pid):
    from . import studio
    project = studio.read_project(pid)
    if project.get('pause_requested'):
        studio.save_project(pid,state='paused',interrupted_stage=project['state'],error=None)
        raise ProcessPaused()
