"""Bounded, durable retries of AI image review; no human approval handoff."""
import hashlib
import json
import logging
from pathlib import Path
import threading
import time


DELAYS = (3, 10, 30)
LOGGER = logging.getLogger(__name__)
_LOCK = threading.RLock()
_TIMERS = {}


def _arm(pid, state):
    key, attempt = state['key'], state['attempt']
    with _LOCK:
        previous = _TIMERS.get(pid)
        if previous and previous[0:2] == (key, attempt):
            return
        if previous:
            previous[2].cancel()
        timer = threading.Timer(max(0, state['next_retry_at']-time.time()), _retry, args=(pid, key, attempt))
        timer.daemon = True
        _TIMERS[pid] = (key, attempt, timer)
        timer.start()


def schedule_if_pending(pid, error):
    from . import studio
    from .visual_validation import VisualReviewPending
    from .unity_quality import UnityQualityBlocked
    critical = isinstance(error, UnityQualityBlocked)
    if not isinstance(error, (VisualReviewPending, UnityQualityBlocked)):
        # An unrelated failure ends this retry cycle. A later restart must not
        # mistake its stale running marker for another image-service failure.
        try:
            with studio.LOCK:
                previous = studio.read_project(pid).get('automatic_visual_review') or {}
                if previous.get('status') in {'waiting', 'running'}:
                    studio.save_project(pid, automatic_visual_review={**previous,
                        'status': 'superseded', 'next_retry_at': None})
                    with _LOCK:
                        current = _TIMERS.pop(pid, None)
                        if current:
                            current[2].cancel()
        except (OSError, ValueError):
            pass
        return False
    with studio.LOCK:
        project = studio.read_project(pid)
        if project.get('pause_requested') or project.get('state') == 'paused':
            return False
        record = str(getattr(error, 'record', '') or '')
        kind = 'unity_quality' if critical else 'image_service'
        if critical:
            from .planning import signature
            cycle = signature(studio.Draft.model_validate(project['draft']))
            key = hashlib.sha256(('unity-quality:'+cycle).encode()).hexdigest()
        else:
            key = hashlib.sha256((record or str(error)).encode()).hexdigest()
        previous = project.get('automatic_visual_review') or {}
        if (previous.get('key') == key and previous.get('status') == 'waiting'
                and previous.get('error') == project.get('error') and previous.get('next_retry_at') is not None):
            _arm(pid, previous)
            return True
        attempt = previous.get('attempt', 0) if previous.get('key') == key else 0
        if critical:
            budget = project.get('unity_quality_recovery') or {}
            attempt = budget.get('attempt', 0) if budget.get('key') == key else 0
        state = {'mode': 'automatic', 'kind':kind, 'key': key, 'record': record, 'attempt': attempt,
                 'error': project.get('error') or str(error), 'next_retry_at': None}
        if attempt >= len(DELAYS):
            state['status'] = 'unavailable'
        else:
            state.update(status='waiting', attempt=attempt+1, next_retry_at=time.time()+DELAYS[attempt])
        if critical:
            studio.save_project(pid, unity_quality_recovery={'key':key,'attempt':state['attempt']})
        studio.save_project(pid, automatic_visual_review=state, planning_detail=(
            ('AI đang tự tiếp tục kiểm tra và sửa cảnh lỗi từ checkpoint' if critical
             else 'AI đang tự thử lại bước kiểm tra hình ảnh; tiến trình sẽ tự tiếp tục')
            if state['status'] == 'waiting' else 'AI chưa hoàn tất kiểm tra hình ảnh; bằng chứng và checkpoint đã được giữ'))
    if state['status'] == 'waiting':
        _arm(pid, state)
    return True


def _retry(pid, key, attempt):
    from . import studio
    with _LOCK:
        current = _TIMERS.get(pid)
        if current is None or current[0:2] != (key, attempt):
            return
        _TIMERS.pop(pid)
    state = {}
    try:
        with studio.LOCK:
            project = studio.read_project(pid)
            state = project.get('automatic_visual_review') or {}
            if state.get('key') != key or state.get('attempt') != attempt or state.get('status') != 'waiting':
                return
            if project.get('pause_requested') or project.get('state') == 'paused':
                studio.save_project(pid, automatic_visual_review={**state, 'status': 'paused', 'next_retry_at': None})
                return
            if project.get('state') != 'error' or project.get('error') != state['error']:
                studio.save_project(pid, automatic_visual_review={**state, 'status': 'superseded', 'next_retry_at': None})
                return
            studio.save_project(pid, automatic_visual_review={**state, 'status': 'running', 'next_retry_at': None})
            if state.get('kind') == 'unity_quality':
                quality = project.get('unity_quality') or {}
                # Refresh failed evidence once before another local repair cycle.
                studio.save_project(pid, unity_quality_recheck={
                    'id': f'automatic-{key}-{attempt}',
                    'visual_key': Path(state['record']).parent.name,
                    'shots': quality.get('failed_shots', [])})
            studio.resume_process(pid)
    except studio.ProjectDeleted:
        return
    except (OSError, ValueError, RuntimeError) as exc:
        # Deleted projects must remain deleted, and failed starts must not spawn a loop.
        try:
            studio.save_project(pid, automatic_visual_review={**state, 'status': 'unavailable',
                                'next_retry_at': None, 'error': str(exc)})
        except (OSError, ValueError):
            pass
        LOGGER.warning('Automatic image-review resume failed for %s: %s', pid, exc)


def pause(pid):
    from . import studio
    with _LOCK:
        current = _TIMERS.pop(pid, None)
        if current:
            current[2].cancel()
    with studio.LOCK:
        project = studio.read_project(pid)
        state = project.get('automatic_visual_review') or {}
        studio.save_project(pid, state='paused', pause_requested=True,
            interrupted_stage=project.get('interrupted_stage') or 'planning',
            automatic_visual_review={**state, 'status': 'paused', 'next_retry_at': None})


def mark_completed(pid, record, *, decision_record=None):
    from . import studio
    try:
        decision = json.loads(Path(decision_record or record).read_text(encoding='utf-8'))
        if decision.get('status') not in {'approved', 'failed'}:
            return
        with studio.LOCK:
            project = studio.read_project(pid)
            state = project.get('automatic_visual_review') or {}
            if state.get('record') != str(record):
                return
            studio.save_project(pid, automatic_visual_review={**state, 'status': 'completed',
                                'next_retry_at': None, 'error': None})
        with _LOCK:
            current = _TIMERS.pop(pid, None)
            if current:
                current[2].cancel()
    except (OSError, ValueError):
        pass


def quality_completed(pid):
    """Finish a recovery only after actual review has cleared every blocker."""
    from . import studio
    try:
        with studio.LOCK:
            project = studio.read_project(pid)
            state = project.get('automatic_visual_review') or {}
            if state.get('kind') != 'unity_quality' or (project.get('unity_quality') or {}).get('failed_shots'):
                return
            studio.save_project(pid, automatic_visual_review={**state, 'status':'completed',
                'next_retry_at':None,'error':None},
                unity_quality_recovery={'key':state['key'],'attempt':0})
        with _LOCK:
            current = _TIMERS.pop(pid, None)
            if current:
                current[2].cancel()
    except (OSError, ValueError):
        pass


def restore():
    """Resume scheduled reviews after Studio restarts, while respecting saved pauses."""
    from . import studio
    from .visual_validation import VisualReviewPending
    from .unity_quality import UnityQualityBlocked
    for path in (studio.DATA/'projects').glob('*/project.json'):
        if (path.parent/'.deleted').exists():
            continue
        try:
            project = json.loads(path.read_text(encoding='utf-8'))
            state = project.get('automatic_visual_review') or {}
            if project.get('state') != 'error' or project.get('pause_requested'):
                continue
            if state.get('status') == 'waiting' and state.get('next_retry_at') is not None:
                _arm(path.parent.name, state)
            elif state.get('status') == 'running':
                if state.get('kind') == 'unity_quality':
                    state.update(status='waiting',next_retry_at=time.time()+DELAYS[0],
                                 error=project.get('error') or state.get('error'))
                    studio.save_project(path.parent.name,automatic_visual_review=state)
                    _arm(path.parent.name,state)
                    continue
                error_type = UnityQualityBlocked if state.get('kind') == 'unity_quality' else VisualReviewPending
                schedule_if_pending(path.parent.name, error_type(
                    project.get('error') or 'AI đang tiếp tục kiểm tra ảnh', record=state.get('record')))
            elif not state:
                error = str(project.get('error', ''))
                quality = project.get('unity_quality') or {}
                if quality.get('failed_shots') and quality.get('report') and any(marker in error for marker in (
                        'hình ảnh hoặc hành động chưa đạt', 'chưa sửa được các cảnh còn lỗi')):
                    schedule_if_pending(path.parent.name, UnityQualityBlocked(error,record=quality['report']))
                    continue
                if not any(marker in error for marker in (
                        'Chưa duyệt được hình ảnh;', 'AI chưa hoàn tất kiểm tra hình ảnh tự động;')):
                    continue
                pending = []
                for record in path.parent.rglob('visual-review/*.json'):
                    try:
                        value = json.loads(record.read_text(encoding='utf-8'))
                        if value.get('status') == 'pending':
                            pending.append(record)
                    except (OSError, ValueError, AttributeError):
                        continue
                if pending:
                    record = max(pending, key=lambda value: value.stat().st_mtime)
                    schedule_if_pending(path.parent.name, VisualReviewPending(error, record=record))
        except (OSError, ValueError, KeyError, TypeError):
            continue


def stop():
    with _LOCK:
        for _, _, timer in _TIMERS.values():
            timer.cancel()
        _TIMERS.clear()
