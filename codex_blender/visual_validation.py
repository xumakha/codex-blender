"""Persistent visual decisions, kept separate from successful geometry/render checks."""
import hashlib
import json
from pathlib import Path
from .jobs import write_json


class VisualReviewPending(RuntimeError):
    pass


def cached_shot_preview(folder, root, plan, brief, design, samples):
    from .director import render_shot_review
    from .config import asset_path
    from .render_artifacts import complete_png
    sources = {obj.asset for obj in design.objects if obj.asset}
    if plan.font:
        sources.add(plan.font)
    identity = {'design': design.model_dump(mode='json'), 'brief': brief.model_dump(mode='json'),
                'width': plan.width, 'height': plan.height, 'fps': plan.fps, 'samples': samples,
                'renderer': {name:hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest()
                             for name in ('render_scene.py','camera_framing.py','rigging.py','blender_utilities.py')},
                'sources': {name: hashlib.sha256(asset_path(name,root).read_bytes()).hexdigest()
                            for name in sorted(sources)}}
    digest = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
    target = folder/digest
    target.mkdir(parents=True,exist_ok=True)
    manifest = target/'preview-evidence.json'
    try:
        saved = json.loads(manifest.read_text(encoding='utf-8'))
        images = [target/item['name'] for item in saved['images']]
        if all(complete_png(path) and hashlib.sha256(path.read_bytes()).hexdigest()==item['sha256']
               for path,item in zip(images,saved['images'])) and images:
            return saved['report'], images
    except (OSError,ValueError,KeyError):
        pass
    report, images = render_shot_review(target, root, plan, brief, design, samples)
    write_json(manifest, {'report':report,'images':[{'name':path.name,
        'sha256':hashlib.sha256(path.read_bytes()).hexdigest()} for path in images]})
    return report, images


def inspect_frames(pid, draft, root, task, images, folder, stage, planner, *, block=True):
    from .director import PreviewReview, REVIEW
    folder.mkdir(parents=True, exist_ok=True)
    evidence = {'task': task, 'images': [{'path': str(path),
        'sha256': hashlib.sha256(path.read_bytes()).hexdigest()} for path in images]}
    key = hashlib.sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()
    target = folder/(key+'.json')
    if target.exists():
        saved = json.loads(target.read_text(encoding='utf-8'))
        if saved.get('status') in {'approved', 'failed'}:
            value = PreviewReview.model_validate(saved['review'])
            if value.issues and block:
                raise ValueError('Visual review: '+'; '.join(value.issues)+f'. Preview: {folder}')
            return value
    write_json(target, {**evidence, 'status': 'pending', 'policy': 1})
    if not images:
        raise VisualReviewPending(f'Chưa có ảnh thật để duyệt. Preview: {folder}')
    try:
        review = planner(pid, draft, root, PreviewReview, task, REVIEW,
                         stage, images=images, attempts=1, timeout_seconds=180)
    except (ValueError, RuntimeError, OSError) as exc:
        write_json(target, {**evidence, 'status': 'pending', 'error': str(exc), 'policy': 1})
        raise VisualReviewPending(f'Chưa duyệt được hình ảnh; giữ preview để kiểm tra: {folder}. {exc}') from exc
    write_json(target, {**evidence, 'status': 'failed' if review.issues else 'approved',
                        'review': review.model_dump(mode='json'), 'policy': 1})
    if review.issues and block:
        raise ValueError('Visual review: '+'; '.join(review.issues)+f'. Preview: {folder}')
    return review


def review_prepared_shot(pid, draft, root, plan, brief, design, folder, validate, planner):
    from .director import ShotDesign, DESIGN, preview_visibility_warnings
    attempts = 1+(draft.max_repair_attempts if draft.auto_repair else 0)
    for attempt in range(attempts):
        work = folder/f'attempt-{attempt:02d}'
        report, images = cached_shot_preview(work, root, plan, brief, design, draft.samples)
        warnings = preview_visibility_warnings(brief, report)
        try:
            review = inspect_frames(pid, draft, root,
                {'shot': brief.model_dump(mode='json'), 'preview': report,
                 'camera': design.camera.model_dump(mode='json'), 'prompt': draft.prompt},
                images, work/'visual-review', 'shot-'+folder.name+'-review', planner)
            return design, warnings+review.warnings
        except ValueError as exc:
            write_json(work/'failure.json', {'error': str(exc), 'design': design.model_dump(mode='json')})
            if attempt+1 == attempts:
                raise ValueError(f'{brief.title}: {exc}. Đã giữ các cảnh đạt và preview lỗi.') from exc
            design = planner(pid, draft, root, ShotDesign,
                {'shot': brief.model_dump(mode='json'), 'previous_design': design.model_dump(mode='json'),
                 'repair_feedback': {'error': str(exc)}, 'prompt': draft.prompt},
                DESIGN+'\nRepair ONLY the demonstrated defects of this shot; preserve all other components, '
                'rigs, timings and bindings. Return the complete edited shot JSON.',
                'shot-'+folder.name+f'-visual-repair-{attempt+1}', validate,
                images=images, attempts=1, timeout_seconds=180)
            validate(design)
    raise AssertionError('Unreachable')
