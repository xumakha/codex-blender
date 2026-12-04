"""Persistent visual decisions, kept separate from successful geometry/render checks."""
import hashlib
import json
from pathlib import Path
from typing import ClassVar, Literal
from pydantic import Field, model_validator
from .models import Model
from .jobs import write_json


REVIEW_POLICY = 4
FUNCTIONAL_REVIEW = """
Use the user's RELAXED acceptance standard: the current simple stylized visual quality is sufficient.
Approve as soon as the main subject is recognizable and the main action/message is understandable
across the sampled sequence. Simple poses, approximate contact, color changes and before/after states
are acceptable. No polish pass is required. Prefer keeping the existing scene over requesting repairs.
Return verdict=pass for usable shots, advisory for usable shots with optional improvements, and critical
ONLY for clear, severe defects that prevent understanding the central subject/action/message: an entirely
missing or unrecognizable main subject, an unreadable main action throughout the sequence, unusable
rendered images, or an unmistakably wrong core mechanism/result that reverses the intended explanation.
A missing/cropped secondary prop, imperfect hand/foot contact, a small gap or overlap, a simplified
connection, rough posing/timing, limited expression, or an unclear small flow indicator is NOT critical
when the overall scene still communicates its point, even if that detail was requested in the brief.
Do not require every action beat or secondary detail to be visible in every sample. A sampled still may
miss a gesture or contact. Uncertainty and refinements belong in warnings, never blocking issues.
issues must contain ONLY demonstrated critical defects with the object, timestamp and visible evidence.
For verdict=pass/advisory, use issues=[]; keep at most three useful optional warnings. Do not invent new
requirements, demand photorealism, or repeatedly improve a scene whose meaning already reads.
"""


class FunctionalReview(Model):
    """Only an explicit critical verdict can turn visual notes into repair work."""
    max_warning_count: ClassVar[int] = 20
    # Historical reports contain only issues/warnings. Keep their blocking
    # meaning until actual images are reviewed under the new policy.
    verdict: Literal['pass', 'advisory', 'critical'] = Field(default='critical',
        description='pass/advisory when the main subject and action are understandable; critical only for a severe defect that prevents understanding the main message')
    issues: list[str] = Field(default_factory=list, max_length=20,
        description='Only demonstrated critical blockers; optional improvements belong in warnings')
    warnings: list[str] = Field(default_factory=list, max_length=20)

    @model_validator(mode='after')
    def separate_advisories(self):
        if self.verdict != 'critical' and self.issues:
            self.warnings = list(dict.fromkeys([*self.warnings, *self.issues]))[:self.max_warning_count]
            self.issues = []
        if not self.issues:
            self.verdict = 'advisory' if self.warnings else 'pass'
        return self


class VisualReviewPending(RuntimeError):
    pass


class ShotNeedsRepair(ValueError):
    def __init__(self, message, design, images):
        super().__init__(message)
        self.design = design
        self.images = images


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
    def record_path(data):
        return folder/(hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()+'.json')
    legacy = (*[record_path({**evidence, 'policy': policy}) for policy in range(1, REVIEW_POLICY)],
              record_path(evidence))
    evidence['policy'] = REVIEW_POLICY
    target = record_path(evidence)
    decisions = []
    for path in (target, *legacy):
        try:
            saved = json.loads(path.read_text(encoding='utf-8'))
            if saved.get('status') not in {'approved', 'failed'}:
                continue
            human = saved.get('reviewer') == 'human'
            if path == target or human or saved['status'] == 'approved':
                decisions.append((human, PreviewReview.model_validate(saved['review'])))
        except (OSError, ValueError, KeyError):
            continue
    if decisions:
        _, value = max(decisions, key=lambda decision: decision[0])
        if value.issues and block:
            raise ValueError('Visual review: '+'; '.join(value.issues)+f'. Preview: {folder}')
        return value
    write_json(target, {**evidence, 'status': 'pending'})
    if not images:
        raise VisualReviewPending(f'Chưa có ảnh thật để duyệt. Preview: {folder}')
    try:
        review = planner(pid, draft, root, PreviewReview, task, REVIEW,
                         stage, images=images, attempts=1, timeout_seconds=180)
    except (ValueError, RuntimeError, OSError) as exc:
        write_json(target, {**evidence, 'status': 'pending', 'error': str(exc)})
        raise VisualReviewPending(f'Chưa duyệt được hình ảnh; giữ preview để kiểm tra: {folder}. {exc}') from exc
    write_json(target, {**evidence, 'status': 'failed' if review.issues else 'approved',
                        'review': review.model_dump(mode='json')})
    if review.issues and block:
        raise ValueError('Visual review: '+'; '.join(review.issues)+f'. Preview: {folder}')
    return review


def review_prepared_shot(pid, draft, root, plan, brief, design, folder, validate, planner, *, verify_only=False):
    from .director import PlannerTimedOut, preview_visibility_warnings
    from .process_control import ProcessPaused
    from .shot_repairs import ShotVisualRepair, INSTRUCTIONS, apply_repair, repair_context
    attempts = 1+(draft.max_repair_attempts if draft.auto_repair and not verify_only else 0)
    start = 0
    for attempt in range(attempts-1):
        work = folder/f'attempt-{attempt:02d}'
        try:
            previous = json.loads((work/'failure.json').read_text(encoding='utf-8'))
            if previous['design'] != design.model_dump(mode='json'):
                break
            repaired = type(design).model_validate_json((work/'repaired-design.json').read_text(encoding='utf-8'))
            validate(repaired)
        except (OSError, ValueError, KeyError):
            break
        design, start = repaired, attempt+1
    for attempt in range(start, attempts):
        work = folder/f'attempt-{attempt:02d}'
        report, images = cached_shot_preview(work, root, plan, brief, design, draft.samples)
        try:
            warnings = preview_visibility_warnings(brief, report)
            review = inspect_frames(pid, draft, root,
                {'shot': brief.model_dump(mode='json'), 'preview': report,
                 'camera': design.camera.model_dump(mode='json'), 'prompt': draft.prompt},
                images, work/'visual-review', 'shot-'+folder.name+'-review', planner)
            return design, warnings+review.warnings
        except ProcessPaused:
            raise
        except ValueError as exc:
            write_json(work/'failure.json', {'error': str(exc), 'design': design.model_dump(mode='json')})
            if attempt+1 == attempts:
                raise ShotNeedsRepair(str(exc), design, images) from exc
            def validate_patch(patch):
                repaired = apply_repair(design, patch)
                if repaired == design:
                    raise ValueError('Bản sửa phải điều chỉnh cảnh để xử lý vấn đề đã thấy trong ảnh.')
                validate(repaired)
                return repaired
            try:
                patch = planner(pid, draft, root, ShotVisualRepair,
                    {'shot': brief.model_dump(mode='json'), 'previous_design': repair_context(design),
                     'preview': report, 'repair_feedback': {'error': str(exc),'repair_attempt':attempt},
                     'prompt': draft.prompt}, INSTRUCTIONS,
                    'shot-'+folder.name+f'-visual-repair-{attempt+1}', validate_patch,
                    images=images, attempts=2, timeout_seconds=300)
                repaired = validate_patch(patch)
            except ProcessPaused:
                raise
            except (ValueError, PlannerTimedOut) as repair_error:
                raise ShotNeedsRepair(f'{exc}\nBản sửa cục bộ chưa đạt: {repair_error}', design, images) from repair_error
            design = repaired
            write_json(work/'repaired-design.json',design.model_dump(mode='json'))
    raise AssertionError('Unreachable')
