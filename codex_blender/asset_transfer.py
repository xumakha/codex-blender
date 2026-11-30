"""Portable library archives. Merge without replacing existing assets or running Blender."""
import hashlib
import json
import math
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import tempfile
import zipfile

from . import config
from .asset_manager import AssetManager, FIELDS, LOCK, registry_transaction
from .jobs import write_json
from .library import KINDS, catalog

MANIFEST = 'codex-assets-manifest.json'
FORMAT = 'codex-blender-assets'
MAX_ARCHIVE_BYTES = 2 * 1024**3
MAX_EXPANDED_BYTES = 8 * 1024**3
MAX_FILES = 100000
MAX_JSON_BYTES = 32 * 1024**2
SUFFIXES = set(KINDS) | {'.blend', '.json', '.md', '.txt', '.bin', '.gltf', '.obj', '.mtl',
                         '.webp', '.hdr', '.exr', '.tga', '.bmp', '.tif', '.tiff'}


def relative_path(value):
    if not isinstance(value, str) or not value or re.search(r'[\\:<>"|?*\x00-\x1f]', value):
        raise ValueError('Đường dẫn trong gói assets không hợp lệ')
    path = PurePosixPath(value)
    if not path.parts or path.is_absolute() or path.as_posix() != value or any(
        part in {'.', '..'} or part.startswith('.') or part.endswith((' ', '.')) or
        re.match(r'^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)', part, re.I)
        for part in path.parts
    ):
        raise ValueError('Đường dẫn trong gói assets không hợp lệ: ' + value)
    return value


def target_path(root, relative):
    path = root / relative_path(relative)
    if not path.resolve().is_relative_to(root):
        raise ValueError('Đường dẫn assets nằm ngoài thư viện')
    for parent in (path, *path.parents):
        if parent == root:
            break
        if parent.is_symlink() or getattr(parent, 'is_junction', lambda: False)():
            raise ValueError('Không nhập assets qua liên kết thư mục hoặc file')
    return path


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def work_directory():
    folder = config.OUTPUTS / 'asset-transfers'
    folder.mkdir(parents=True, exist_ok=True)
    return folder.resolve()


def export_library(root):
    root = Path(root).resolve()
    paths = [path for path in sorted(root.rglob('*')) if path.is_file() and
             path.suffix.lower() in SUFFIXES and '.partial' not in path.name and
             not any(part.startswith('.') for part in path.relative_to(root).parts) and
             not path.is_symlink() and path.resolve().is_relative_to(root)]
    if not paths:
        raise ValueError('Thư viện chưa có assets để xuất')
    if len(paths) > MAX_FILES or sum(path.stat().st_size for path in paths) > MAX_EXPANDED_BYTES:
        raise ValueError('Thư viện vượt giới hạn gói assets (100000 file, 8 GB sau giải nén)')
    target_path(root, 'asset_registry.json')
    target_path(root, 'asset_registry.lock')
    with tempfile.NamedTemporaryFile(dir=work_directory(), suffix='.zip', delete=False) as temporary:
        output = Path(temporary.name)
    try:
        files = {}
        with LOCK, registry_transaction(root / 'asset_registry.json'), zipfile.ZipFile(
            output, 'w', compression=zipfile.ZIP_DEFLATED, compresslevel=3, allowZip64=True
        ) as archive:
            for path in paths:
                name = relative_path(path.relative_to(root).as_posix())
                if name == MANIFEST:
                    raise ValueError('Thư viện chứa tên file dành riêng cho gói xuất: ' + MANIFEST)
                before = path.stat()
                checksum, size = hashlib.sha256(), 0
                with path.open('rb') as source, archive.open(name, 'w', force_zip64=True) as destination:
                    while chunk := source.read(1024**2):
                        destination.write(chunk)
                        checksum.update(chunk)
                        size += len(chunk)
                after = path.stat()
                if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
                    raise ValueError('Assets đang thay đổi. Hãy xuất lại sau khi lưu xong: ' + name)
                files[name] = {'size': size, 'sha256': checksum.hexdigest()}
            archive.writestr(MANIFEST, json.dumps({'format': FORMAT, 'version': 1, 'files': files},
                                                ensure_ascii=False, sort_keys=True))
        if output.stat().st_size > MAX_ARCHIVE_BYTES:
            raise ValueError('Gói assets vượt quá 2 GB. Chọn thư viện nhỏ hơn để chuyển.')
        return output
    except BaseException:
        output.unlink(missing_ok=True)
        raise


def read_json(path):
    if path.stat().st_size > MAX_JSON_BYTES:
        raise ValueError('File metadata assets quá lớn: ' + path.name)
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('Metadata assets không phải JSON hợp lệ: ' + path.name) from None


def registry_entries(document):
    if not isinstance(document, dict) or not isinstance(document.get('assets'), list):
        raise ValueError('Registry trong gói assets không hợp lệ')
    seen = set()
    for entry in document['assets']:
        if not isinstance(entry, dict) or set(FIELDS) - entry.keys():
            raise ValueError('Registry trong gói assets thiếu metadata bắt buộc')
        if not isinstance(entry.get('asset_id'), str) or not entry['asset_id']:
            raise ValueError('Asset ID trong registry không hợp lệ')
        if entry['asset_id'] in seen:
            raise ValueError('Asset ID bị trùng trong registry')
        seen.add(entry['asset_id'])
        relative_path(entry.get('source_file'))
        dimensions = entry.get('dimensions')
        if not isinstance(dimensions, list) or len(dimensions) != 3 or not all(
            isinstance(v, (float, int)) and math.isfinite(v) and v > 0 for v in dimensions
        ):
            raise ValueError('Kích thước asset trong registry không hợp lệ')
    return document['assets']


def validate_references(value, files, key=''):
    if isinstance(value, dict):
        for name, item in value.items():
            validate_references(item, files, name)
    elif isinstance(value, list):
        for item in value:
            validate_references(item, files, key)
    elif isinstance(value, str) and value and key in {
        'asset', 'source_file', 'assembly_recipe', 'component_assets', 'preview',
        'preview_image', 'component_of', 'reference_assets', 'blend'
    }:
        relative_path(value)
        if key in {'asset', 'source_file', 'assembly_recipe', 'component_assets'} and value not in files:
            raise ValueError('Gói assets thiếu file phụ thuộc: ' + value)


def rewrite_references(value, paths, ids, key=''):
    if isinstance(value, dict):
        return {name: rewrite_references(item, paths, ids, name) for name, item in value.items()}
    if isinstance(value, list):
        return [rewrite_references(item, paths, ids, key) for item in value]
    if isinstance(value, str):
        return ids.get(value, value) if key == 'asset_id' else paths.get(value, value)
    return value


def unpack(archive, staging):
    infos, names = {}, set()
    total = 0
    for info in archive.infolist():
        name = relative_path(info.filename.rstrip('/') if info.is_dir() else info.filename)
        if name.casefold() in names:
            raise ValueError('Gói assets chứa đường dẫn trùng nhau')
        names.add(name.casefold())
        if len(names) > MAX_FILES + 1:
            raise ValueError('Gói assets chứa quá nhiều file hoặc thư mục')
        mode = stat.S_IFMT(info.external_attr >> 16)
        if mode not in (0, stat.S_IFREG, stat.S_IFDIR) or info.flag_bits & 1:
            raise ValueError('Gói assets chứa liên kết, file đặc biệt hoặc mật khẩu')
        if info.is_dir():
            continue
        total += info.file_size
        if total > MAX_EXPANDED_BYTES or len(infos) >= MAX_FILES + 1:
            raise ValueError('Gói assets vượt giới hạn giải nén (100000 file, 8 GB)')
        if name != MANIFEST and (PurePosixPath(name).suffix.lower() not in SUFFIXES or '.partial' in name):
            raise ValueError('Loại file không được hỗ trợ trong gói assets: ' + name)
        infos[name] = info
    manifest_info = infos.pop(MANIFEST, None)
    if manifest_info is None or manifest_info.file_size > MAX_JSON_BYTES:
        raise ValueError('Chọn gói ZIP được tạo bằng nút Xuất assets của Studio')
    try:
        manifest = json.loads(archive.read(manifest_info))
    except (ValueError, UnicodeError, RecursionError):
        raise ValueError('Manifest gói assets không hợp lệ') from None
    if not isinstance(manifest, dict) or manifest.get('format') != FORMAT or manifest.get('version') != 1:
        raise ValueError('Định dạng hoặc phiên bản gói assets không được hỗ trợ')
    files = manifest.get('files')
    if not isinstance(files, dict) or not files or files.keys() != infos.keys():
        raise ValueError('Danh sách file trong gói assets không khớp manifest')
    for name, info in infos.items():
        metadata = files[name]
        if not isinstance(metadata, dict) or metadata.get('size') != info.file_size or not re.fullmatch(
            r'[0-9a-f]{64}', str(metadata.get('sha256', ''))
        ):
            raise ValueError('Thông tin kiểm tra file assets không hợp lệ: ' + name)
        path = target_path(staging, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        checksum, size = hashlib.sha256(), 0
        with archive.open(info) as source, path.open('xb') as destination:
            while chunk := source.read(1024**2):
                size += len(chunk)
                if size > info.file_size:
                    raise ValueError('Kích thước file assets không khớp')
                checksum.update(chunk)
                destination.write(chunk)
        if size != info.file_size or checksum.hexdigest() != metadata['sha256']:
            raise ValueError('Gói assets bị hỏng hoặc đã thay đổi: ' + name)
    return files


def import_library(source, root):
    root = Path(root).resolve()
    source.seek(0, 2)
    if source.tell() > MAX_ARCHIVE_BYTES:
        raise ValueError('Gói assets vượt quá 2 GB')
    source.seek(0)
    with tempfile.TemporaryDirectory(dir=work_directory(), prefix='import-') as temporary:
        staging = Path(temporary).resolve()
        assert staging.is_relative_to(work_directory())
        try:
            with zipfile.ZipFile(source) as archive:
                files = unpack(archive, staging)
        except (zipfile.BadZipFile, zipfile.LargeZipFile, NotImplementedError, EOFError):
            raise ValueError('File ZIP assets bị hỏng hoặc không được hỗ trợ') from None
        documents = {}
        for name in files:
            path = staging / name
            if path.suffix.lower() == '.glb':
                config.validate_glb(path)
            if path.suffix.lower() == '.json':
                documents[name] = read_json(path)
                validate_references(documents[name], files)
        incoming = registry_entries(documents.get('asset_registry.json', {'assets': []}))
        declared_ids = {entry['asset_id'] for entry in incoming}
        sidecar_sources = {}
        for name, document in documents.items():
            if name.endswith('.asset.json') and isinstance(document, dict) and document.get('asset_id'):
                asset_id = document['asset_id']
                if not isinstance(asset_id, str):
                    raise ValueError('Asset ID trong metadata không hợp lệ')
                declared_ids.add(asset_id)
                source_name = next((name[:-11] + suffix for suffix in ('.glb', '.blend')
                                    if name[:-11] + suffix in files), None)
                if source_name:
                    if asset_id in sidecar_sources and sidecar_sources[asset_id] != source_name:
                        raise ValueError('Asset ID bị trùng trong metadata')
                    sidecar_sources[asset_id] = source_name
        for entry in incoming:
            if entry['asset_id'] in sidecar_sources and sidecar_sources[entry['asset_id']] != entry['source_file']:
                raise ValueError('Asset ID trong registry và metadata trỏ đến hai model khác nhau')
        payload = [name for name in files if name != 'asset_registry.json']
        bundle = hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()[:16]
        manager = AssetManager(root)
        target_path(root, 'asset_registry.json')
        target_path(root, 'asset_registry.lock')
        with LOCK, registry_transaction(manager.registry):
            current = manager.read()
            existing = {entry['asset_id']: entry for entry in current['assets']}
            known_sources = {asset_id: {entry['source_file']} for asset_id, entry in existing.items()}
            # Finished assets can be discovered before the next planner sync writes their registry entries.
            for item in catalog(root):
                if item['kind'] == 'model' and isinstance(item.get('asset_id'), str) and item['asset_id']:
                    known_sources.setdefault(item['asset_id'], set()).add(item['path'])
            conflict = any(entry['asset_id'] in known_sources and known_sources[entry['asset_id']] != {entry['source_file']}
                           for entry in incoming)
            conflict = conflict or any(asset_id in known_sources and known_sources[asset_id] != {name}
                                       for asset_id, name in sidecar_sources.items())
            for name in payload:
                path = target_path(root, name)
                if path.exists() and (not path.is_file() or digest(path) != files[name]['sha256']):
                    conflict = True
            prefix = f'imports/{bundle}/' if conflict else ''
            paths = {name: prefix + name for name in payload}
            ids = {asset_id: asset_id + '-import-' + bundle for asset_id in declared_ids} if prefix else {}
            for name in payload:
                if prefix and name in documents:
                    write_json(staging / name, rewrite_references(documents[name], paths, ids))
            entries = [rewrite_references(entry, paths, ids) for entry in incoming]
            for entry in entries:
                previous = existing.get(entry['asset_id'])
                if previous is not None and previous['source_file'] != entry['source_file']:
                    raise ValueError('Asset ID bản nhập trùng với dữ liệu đang có; thư viện được giữ nguyên')
            # Preflight every target before publishing any files.
            skipped, pending = 0, []
            for name in payload:
                target = target_path(root, paths[name])
                if target.exists():
                    if not target.is_file() or digest(target) != digest(staging / name):
                        raise ValueError('File bản nhập trùng với dữ liệu đang có: ' + paths[name])
                    skipped += 1
                else:
                    pending.append((staging / name, target))
            created = []
            try:
                for staged, target in pending:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open('xb') as destination:
                        created.append(target)
                        with staged.open('rb') as data:
                            shutil.copyfileobj(data, destination, 1024**2)
                additions = [entry for entry in entries if entry['asset_id'] not in existing]
                if additions:
                    write_json(manager.registry, {**current, 'assets': current['assets'] + additions})
            except BaseException:
                for path in reversed(created):
                    path.unlink(missing_ok=True)
                raise
        return {'imported': len(created), 'skipped': skipped, 'registered': len(additions),
                'conflicts_preserved': conflict, 'directory': prefix or None}
