"""Safe public video names while retaining the render worker's stable artifact path."""
import json
import os
from pathlib import Path
import re
import shutil
import unicodedata
import uuid

from . import config
from .project_naming import topic_name


def video_filename(name):
    """Convert a Vietnamese project name to a portable, lowercase MP4 filename."""
    value = unicodedata.normalize('NFKD', str(name or '').replace('đ', 'd').replace('Đ', 'D'))
    value = value.encode('ascii', 'ignore').decode('ascii').lower()
    slug = re.sub(r'[^a-z0-9]+', '-', value).strip('-')[:160].rstrip('-')
    # Windows reserves these basenames even with a file extension.
    if re.fullmatch(r'(con|prn|aux|nul|com[1-9]|lpt[1-9])', slug):
        slug += '-video'
    return (slug or 'video') + '.mp4'


def job_project_name(job_id, metadata, project_root=None):
    """Prefer the owning project's current name, including manual renames of old jobs."""
    root = Path(project_root) if project_root is not None else config.DATA / 'projects'
    matches = []
    for path in root.glob('*/project.json'):
        if (path.parent / '.deleted').exists():
            continue
        try:
            project = json.loads(path.read_text(encoding='utf-8'))
            if project.get('kind') == 'asset-generation':
                continue
            if job_id != project.get('current_job') and job_id not in project.get('jobs', []):
                continue
            name = project.get('draft', {}).get('title', '').strip()
            if name:
                rank = (project.get('id') == metadata.get('project_id'),
                        project.get('current_job') == job_id, project.get('updated', ''), path.parent.name)
                matches.append((rank, name))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    if matches:
        return max(matches)[1]
    return str(metadata.get('project_name') or topic_name(metadata.get('title'))).strip()


def publish_video_alias(path, name):
    """Publish a named final MP4 without moving or modifying video.mp4 or saved frames."""
    folder = Path(path).resolve()
    source = folder / 'video.mp4'
    if source.resolve().parent != folder or not source.is_file() or not source.stat().st_size:
        raise ValueError('Video chưa sẵn sàng để đặt tên')
    target = folder / video_filename(name)
    if target == source:
        return target
    if target.is_file() and not target.is_symlink() and source.samefile(target):
        return target
    temporary = folder / ('.video-name-' + uuid.uuid4().hex + '.tmp')
    try:
        try:
            os.link(source, temporary)
        except OSError:
            shutil.copy2(source, temporary)
        # Replace a stale alias atomically, including a symlink rather than its destination.
        temporary.replace(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target
