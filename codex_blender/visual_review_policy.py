"""Shared review contracts, independent of cached rendering/review workflows."""
from typing import ClassVar, Literal

from pydantic import Field, model_validator

from .models import Model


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
