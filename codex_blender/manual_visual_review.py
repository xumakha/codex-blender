"""Retained review evidence and legacy explicit decisions, scoped to a project."""
import hashlib
import json
from pathlib import Path
from .jobs import write_json


def record_path(project, name):
    path=(project/name).resolve()
    if (not path.is_relative_to(project.resolve()) or path.parent.name!='visual-review'
            or path.suffix!='.json' or not path.is_file()):
        raise ValueError('Không tìm thấy nhận xét hình ảnh của dự án')
    return path


def evidence_image(record, index, project, assets):
    path=Path(record['images'][index]['path']).resolve()
    if (not any(path.is_relative_to(root.resolve()) for root in (project, assets))
            or path.suffix.lower() not in {'.png','.jpg','.jpeg'} or not path.is_file()):
        raise ValueError('Ảnh preview nằm ngoài dữ liệu dự án')
    if hashlib.sha256(path.read_bytes()).hexdigest()!=record['images'][index]['sha256']:
        raise ValueError('Ảnh đã thay đổi; cần chạy lại bước preview')
    return path


def list_reviews(project, *, current=False):
    selected = project
    if current:
        try:
            data = json.loads((project/'project.json').read_text(encoding='utf-8'))
            job = data.get('quality_job')
            active = next((path.parent for path in (project/'unity-quality').glob('*/preview-job.json')
                           if job and json.loads(path.read_text(encoding='utf-8')).get('id') == job), None)
            report = (data.get('unity_quality') or {}).get('report')
            if active:
                selected = active
            elif report:
                folder = Path(report).resolve().parent
                if folder.is_relative_to(project.resolve()):
                    selected = folder
        except (OSError, ValueError, TypeError):
            pass
    rows=[]
    for path in selected.rglob('visual-review/*.json'):
        value=json.loads(path.read_text(encoding='utf-8'))
        if current:
            stale = False
            for item in value.get('images', []):
                image = Path(item['path']).resolve()
                if image.is_relative_to(project.resolve()) and (
                        not image.is_file() or hashlib.sha256(image.read_bytes()).hexdigest() != item['sha256']):
                    stale = True
                    break
            if stale:
                continue  # Keep historical decisions, show only their matching current evidence.
        task=value.get('task',{})
        rows.append({'record':path.relative_to(project).as_posix(),'status':value.get('status'),
                     'review':value.get('review'), 'error':value.get('error'),
                     'image_count':len(value.get('images',[])),
                     'shot_index':task.get('shot_index'),
                     'label':task.get('brief',task.get('shot',task.get('requirement',{}))).get('title',
                         task.get('requirement',{}).get('label','Hình ảnh thực tế')),
                     'reviewer':value.get('reviewer','vision-model')})
    return rows


def decide(project, assets, name, approve, note):
    path=record_path(project,name)
    value=json.loads(path.read_text(encoding='utf-8'))
    if not value.get('images'):
        raise ValueError('Không thể duyệt khi chưa có ảnh')
    for index in range(len(value['images'])):
        evidence_image(value,index,project,assets)
    note=note.strip()[:2000]
    if not approve and not note:
        raise ValueError('Ghi lỗi cần sửa trước khi từ chối')
    value.setdefault('original_decision', {key:value.get(key) for key in ('status','reviewer','review','error')})
    value.update(status='approved' if approve else 'failed',reviewer='human',
                 review={'issues':[] if approve else [note], 'warnings':[note] if approve and note else []})
    write_json(path,value)
    # A new explicit decision must be applied on resume, including when an older
    # whole-video approval exists. Retain that approval as evidence.
    approval = path.parent.parent.parent/'approved.json'
    if approval.exists():
        saved=json.loads(approval.read_text(encoding='utf-8'))
        saved['superseded_by']=path.relative_to(project).as_posix()
        write_json(approval,saved)
    return {'status':value['status'],'reviewer':'human'}
