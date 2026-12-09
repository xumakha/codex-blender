"""Check the local Editor target without depending on MCP's transport settings."""
from pathlib import Path

import psutil


def running_editors():
    result = []
    for process in psutil.process_iter(['name']):
        if (process.info.get('name') or '').casefold() not in {'unity', 'unity.exe'}:
            continue
        project = None
        try:
            args = process.cmdline()
            for index, value in enumerate(args):
                if value.casefold() == '-projectpath' and index+1 < len(args):
                    project = Path(args[index+1].strip('"')).resolve()
                    break
                if value.casefold().startswith('-projectpath='):
                    project = Path(value.split('=', 1)[1].strip('"')).resolve()
                    break
            if project is None:
                candidate = Path(process.cwd()).resolve()
                if (candidate/'ProjectSettings/ProjectVersion.txt').is_file():
                    project = candidate
        except (psutil.Error, OSError, ValueError):
            pass  # An inaccessible process does not prove the target is closed.
        result.append({'pid': process.pid, 'project': project})
    return result


def check_project(project):
    project = Path(project).resolve()
    editors = running_editors()
    if any(editor['project'] == project for editor in editors):
        return
    if not editors:
        raise RuntimeError(f'Unity Editor is not open. Open {project.name} ({project}); '
                           'saved frames are retained.')
    known = [str(editor['project']) for editor in editors if editor['project'] is not None]
    if known and all(editor['project'] is not None for editor in editors):
        raise RuntimeError(f'Unity Editor project mismatch: rendering targets {project}, '
                           f'but the open Editor uses {", ".join(known)}. Open {project.name}; '
                           'saved frames are retained.')
    # Preserve the existing heartbeat wait when process access is restricted.


def unresponsive_message(project):
    project = Path(project)
    return (f'No render heartbeat from Unity project {project.name} ({project}). '
            'Check that this project is open, has finished importing/compiling, and its '
            'Console has no errors. Saved frames are retained.')
