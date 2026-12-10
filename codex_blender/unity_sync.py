"""Incremental, opt-in copying of the existing asset library into a Unity project.

Unity's glTFast importer handles models. This module never loads Blender, rebuilds
geometry, edits a scene, removes files, or changes Unity .meta GUIDs.
"""
import argparse
from collections import Counter
import hashlib
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import threading
import time

from . import config
from .asset_manager import registry_transaction
from .jobs import write_json
from .library import KINDS

LOGGER = logging.getLogger(__name__)
ASSET_FOLDER = Path('Assets/FrameStudio/Library')
SUFFIXES = set(KINDS) | {'.json', '.md', '.txt', '.fbx'}


def _read(path, default):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding='utf-8'))


def _digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _stamp(path):
    stat = path.stat()
    return [stat.st_size, stat.st_mtime_ns]


def _target(root, relative):
    target = root / relative
    if not target.resolve().is_relative_to(root.resolve()):
        raise ValueError('Unity asset path escapes the destination library')
    # Refuse links at every level, including Assets and the integration root.
    for path in (target, *target.parents):
        if path.is_symlink() or getattr(path, 'is_junction', lambda: False)():
            raise ValueError('Refusing linked Unity asset path: ' + str(path))
    return target


def _project(project):
    project = Path(project).expanduser().resolve(strict=True)
    if not (project / 'ProjectSettings/ProjectVersion.txt').is_file():
        raise ValueError('Not a Unity project: ' + str(project))
    manifest = _read(project / 'Packages/manifest.json', {})
    if 'com.unity.cloud.gltfast' not in manifest.get('dependencies', {}):
        raise ValueError('Install com.unity.cloud.gltfast in Unity before enabling asset sync')
    _target(project, ASSET_FOLDER.as_posix())
    return project


def configure(project, *, enabled=True):
    project = _project(project)
    source = config.assets_dir().resolve(strict=True)
    destination = project / ASSET_FOLDER
    if source.is_relative_to(destination) or destination.is_relative_to(source):
        raise ValueError('Source library and Unity destination must be separate directories')
    value = {'version': 1, 'enabled': enabled, 'project_directory': str(project),
             'assets_directory': str(source), 'asset_folder': ASSET_FOLDER.as_posix(),
             'interval_seconds': 5}
    config.DATA.mkdir(parents=True, exist_ok=True)
    write_json(config.DATA / 'unity-sync.json', value)
    return value


def _copy(source, target, expected_stamp):
    target.parent.mkdir(parents=True, exist_ok=True)
    # Dot-prefixed temporary files are ignored by Unity. Publish complete files
    # atomically, and leave any existing .meta file beside the asset untouched.
    with tempfile.NamedTemporaryFile(dir=target.parent, prefix='.' + target.name + '-',
                                     suffix='.partial', delete=False) as stream:
        temporary = Path(stream.name)
    try:
        shutil.copyfile(source, temporary)
        if _stamp(source) != expected_stamp:
            raise ValueError('Asset is still being written: ' + str(source))
        checksum = _digest(temporary)
        temporary.replace(target)
        return checksum
    finally:
        temporary.unlink(missing_ok=True)


def sync_once():
    settings = _read(config.DATA / 'unity-sync.json', {})
    if not settings.get('enabled'):
        return {'enabled': False}
    source = config.assets_dir().resolve(strict=True)
    if source != Path(settings['assets_directory']).resolve():
        raise ValueError('Library folder changed; configure Unity sync for the new library first')
    project = _project(settings['project_directory'])
    destination = project / ASSET_FOLDER
    if source.is_relative_to(destination) or destination.is_relative_to(source):
        raise ValueError('Unity destination overlaps the source library')
    state_path = config.DATA / 'unity-sync-state.json'
    with registry_transaction(state_path):
        state = _read(state_path, {})
        identity = [str(source), str(destination)]
        old_files = state.get('files', {}) if state.get('identity') == identity else {}
        records = dict(old_files)
        errors, changed, unchanged, adopted = [], [], 0, 0
        kinds = Counter()
        paths = [path for path in sorted(source.rglob('*')) if path.is_file()
                 and path.suffix.lower() in SUFFIXES
                 and not any(part.startswith('.') for part in path.relative_to(source).parts)
                 and '.partial' not in path.name]
        for path in paths:
            relative = path.relative_to(source).as_posix()
            try:
                if path.is_symlink() or not path.resolve().is_relative_to(source):
                    raise ValueError('Asset source is outside the library')
                target = _target(destination, relative)
                stamp = _stamp(path)
                previous = old_files.get(relative, {})
                kinds[KINDS.get(path.suffix.lower(), 'metadata')] += 1
                target_stamp = _stamp(target) if target.is_file() else None
                if (previous.get('source_stamp') == stamp
                        and previous.get('destination_stamp') == target_stamp
                        and target_stamp is not None):
                    unchanged += 1
                    continue
                if path.suffix.lower() == '.glb':
                    config.validate_glb(path)
                elif path.suffix.lower() == '.json':
                    _read(path, None)  # Do not publish partially written JSON recipes/timings.
                source_hash = _digest(path)
                if target.exists():
                    target_hash = _digest(target)
                    if target_hash == source_hash:
                        records[relative] = {'source_stamp': stamp, 'sha256': source_hash,
                                             'destination_stamp': target_stamp}
                        adopted += 1
                        continue
                    if not previous or target_hash != previous.get('sha256'):
                        raise ValueError('Unity copy was edited locally; preserved without overwriting')
                copied_hash = _copy(path, target, stamp)
                if copied_hash != source_hash:
                    raise ValueError('Asset changed during copy; it will be retried')
                records[relative] = {'source_stamp': stamp, 'sha256': copied_hash,
                                     'destination_stamp': _stamp(target)}
                changed.append(relative)
            except (OSError, ValueError) as exc:
                errors.append({'path': relative, 'error': str(exc)})
        # Keep records for absent sources; never remove user assets from Unity.
        value = {'version': 1, 'identity': identity, 'files': records}
        if value != state:
            write_json(state_path, value)
        result = {'enabled': True, 'destination': str(destination), 'counts': dict(kinds),
                  'copied': len(changed), 'unchanged': unchanged, 'adopted': adopted,
                  'changed_paths': changed, 'errors': errors}
        previous_status = _read(config.DATA / 'unity-sync-status.json', {})
        now = time.time()
        if changed or errors or now - previous_status.get('checked_at', 0) >= 30:
            write_json(config.DATA / 'unity-sync-status.json', {**result, 'checked_at': now})
        return result


def watch(stop=None):
    stop = stop or threading.Event()
    config.DATA.mkdir(parents=True, exist_ok=True)
    try:
        # Studio, the Blender MCP host, and the optional standalone worker share
        # one OS lock. A second host never starts a competing copying loop.
        with registry_transaction(config.DATA / 'unity-sync-worker.json'):
            write_json(config.DATA / 'unity-sync-worker.json', {'pid': os.getpid()})
            while not stop.is_set():
                try:
                    settings = _read(config.DATA / 'unity-sync.json', {})
                    if settings.get('enabled'):
                        result = sync_once()
                        if result['copied']:
                            LOGGER.info('Copied %s new/changed assets to Unity', result['copied'])
                        if result['errors']:
                            LOGGER.warning('Unity sync deferred %s assets; see unity-sync-status.json', len(result['errors']))
                except (OSError, ValueError, TimeoutError):
                    LOGGER.exception('Unity asset sync deferred; Blender work continues normally')
                stop.wait(5)
    except TimeoutError:
        LOGGER.info('Unity sync is already running in another Studio/MCP process')


def start_background():
    try:
        enabled = _read(config.DATA / 'unity-sync.json', {}).get('enabled')
    except (OSError, ValueError):
        LOGGER.exception('Could not read Unity sync settings; Studio remains available')
        return None
    if not enabled:
        return None
    stop = threading.Event()
    thread = threading.Thread(target=watch, args=(stop,), name='unity-asset-sync', daemon=True)
    thread.start()
    return stop


def main():
    parser = argparse.ArgumentParser(description='Synchronize the existing Blender asset library to Unity')
    commands = parser.add_subparsers(dest='command', required=True)
    setup = commands.add_parser('configure')
    setup.add_argument('--project', required=True, type=Path)
    commands.add_parser('sync')
    commands.add_parser('watch')
    commands.add_parser('status')
    args = parser.parse_args()
    if args.command == 'configure':
        result = configure(args.project)
    elif args.command == 'sync':
        result = sync_once()
    elif args.command == 'status':
        result = {'settings': _read(config.DATA / 'unity-sync.json', {}),
                  'status': _read(config.DATA / 'unity-sync-status.json', {})}
    else:
        logging.basicConfig(level=logging.INFO)
        watch()
        return
    print(json.dumps(result, ensure_ascii=True, indent=2))
    if args.command == 'sync' and result.get('errors'):
        raise SystemExit(1)


if __name__ == '__main__':
    main()
