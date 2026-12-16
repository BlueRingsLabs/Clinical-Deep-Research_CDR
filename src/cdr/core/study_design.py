"""
Study design classification shared by the evidence gates.

Classifies a record from, in order of reliability: its publication types (PubMed's
controlled vocabulary), the normalized ``study_type`` set at retrieval, and finally
its title and abstract. Phrases are matched on word boundaries, and randomization
language preceded by a negation ("non-randomized", "not randomised",
"quasi-randomized") does not make a record an RCT.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass

from cdr.core.enums import StudyType

EXPERIMENTAL = "experimental"
OBSERVATIONAL = "observational"
SECONDARY = "secondary"
CASE_LEVEL = "case_level"
LETTER_EDITORIAL = "letter_editorial"


@dataclass(frozen=True)
class StudyDesign:
    """A detected study design: a broad ``category`` and a ``specific_type``."""

    category: str
    specific_type: str

    @property
    def is_rct(self) -> bool:
        return self.specific_type == "rct"


def _phrase(*words: str) -> re.Pattern[str]:
    return re.compile(r"\b(?:" + "|".join(words) + r")\b", re.IGNORECASE)


# Publication types, highest priority first. A record tagged both "Review" and
# "Case Reports" is a case report; a meta-analysis tagged "Review" is a meta-analysis.
_PUBLICATION_TYPE_RULES: tuple[tuple[re.Pattern[str], StudyDesign], ...] = (
    (_phrase("letter", "editorial", "comment", "news"), StudyDesign(LETTER_EDITORIAL, "letter")),
    (_phrase("meta-analysis"), StudyDesign(SECONDARY, "meta_analysis")),
    (_phrase("systematic review"), StudyDesign(SECONDARY, "systematic_review")),
    (_phrase(r"randomi[sz]ed controlled trial"), StudyDesign(EXPERIMENTAL, "rct")),
    (_phrase("case reports?", "case series"), StudyDesign(CASE_LEVEL, "case_report")),
    (_phrase("cohort"), StudyDesign(OBSERVATIONAL, "cohort")),
    (_phrase("case-control"), StudyDesign(OBSERVATIONAL, "case_control")),
    (_phrase("cross-sectional"), StudyDesign(OBSERVATIONAL, "cross_sectional")),
    (_phrase("observational study"), StudyDesign(OBSERVATIONAL, "observational")),
    (_phrase("practice guideline", "guideline"), StudyDesign(SECONDARY, "guideline")),
    (_phrase("scoping review"), StudyDesign(SECONDARY, "scoping_review")),
    (_phrase("review"), StudyDesign(SECONDARY, "review")),
)

# "Clinical Trial", "Controlled Clinical Trial" and the phase types do not say whether
# allocation was random. The text decides; without randomization language the record
# is a trial of unknown allocation, which is not an RCT.
_TRIAL_PUBLICATION_TYPE = _phrase("clinical trial")

_NORMALIZED_TYPES: dict[StudyType, StudyDesign] = {
    StudyType.RCT: StudyDesign(EXPERIMENTAL, "rct"),
    StudyType.COHORT: StudyDesign(OBSERVATIONAL, "cohort"),
    StudyType.CASE_CONTROL: StudyDesign(OBSERVATIONAL, "case_control"),
    StudyType.CROSS_SECTIONAL: StudyDesign(OBSERVATIONAL, "cross_sectional"),
    StudyType.CASE_SERIES: StudyDesign(CASE_LEVEL, "case_series"),
    StudyType.CASE_REPORT: StudyDesign(CASE_LEVEL, "case_report"),
    StudyType.SYSTEMATIC_REVIEW: StudyDesign(SECONDARY, "systematic_review"),
    StudyType.META_ANALYSIS: StudyDesign(SECONDARY, "meta_analysis"),
    StudyType.NARRATIVE_REVIEW: StudyDesign(SECONDARY, "narrative_review"),
    StudyType.GUIDELINE: StudyDesign(SECONDARY, "guideline"),
    StudyType.EDITORIAL: StudyDesign(LETTER_EDITORIAL, "editorial"),
    StudyType.LETTER: StudyDesign(LETTER_EDITORIAL, "letter"),
}

# Text rules. Secondary designs named in the title come first: a systematic review
# of randomized trials talks about randomization throughout its abstract.
_SECONDARY_TEXT = (
    (_phrase("meta-analys[ie]s", "meta analys[ie]s"), "meta_analysis"),
    (_phrase("systematic reviews?"), "systematic_review"),
    (_phrase("scoping reviews?"), "scoping_review"),
    (_phrase("umbrella reviews?"), "umbrella_review"),
    (_phrase("narrative reviews?"), "narrative_review"),
    (_phrase("pooled analys[ie]s"), "pooled_analysis"),
)
_CASE_TEXT = (
    (_phrase("case reports?"), "case_report"),
    (_phrase("case series"), "case_series"),
    (_phrase("case study"), "case_study"),
)
_OBSERVATIONAL_TEXT = (
    (_phrase("cohort"), "cohort"),
    (_phrase("case-control", "case control"), "case_control"),
    (_phrase("cross-sectional", "cross sectional"), "cross_sectional"),
    (_phrase("observational"), "observational"),
    (_phrase("registry", "registries"), "registry"),
    (_phrase("retrospective"), "retrospective"),
    (_phrase("prospective"), "prospective"),
    (_phrase("real-world"), "real-world"),
)

_RANDOMIZATION = re.compile(r"\brandomi[sz](?:ed|ation|ing)\b|\brandomly\b", re.IGNORECASE)
_NEGATION_BEFORE = re.compile(
    r"(?:\bnon|\bnot|\bquasi|\bpseudo|\bwithout|\bun)[\s-]*$", re.IGNORECASE
)
_RCT_ABBREVIATION = re.compile(r"(?<![-\w])RCT\b")
# A mention of randomization is not enough: observational studies and reviews talk
# about "randomized controlled trials". The record has to describe its own random
# allocation ("patients were randomized", "randomly assigned"), call itself a
# randomized trial ("in this randomized, double-blind trial"), or say so in its title.
_ALLOCATION = _phrase(
    r"(?:were|was|we|been|being|are|is) randomi[sz]ed",
    r"randomly (?:assigned|allocated)",
    r"random (?:assignment|allocation)",
)
_SELF_REFERENCE_BEFORE = re.compile(
    r"\b(?:this|a|an|our|the present)\s+(?:[\w-]+,?\s+){0,4}$", re.IGNORECASE
)
_SELF_DESCRIBED = _phrase("trials?", "stud(?:y|ies)", "controlled", "placebo")
_SAMPLING_AFTER = re.compile(r"\s+(?:sample|selection|subsample|order)", re.IGNORECASE)
_NON_RANDOMIZED_TRIAL = re.compile(
    r"\b(?:non|not|quasi|pseudo|un)[\s-]*randomi[sz]ed\b[^.]{0,40}?\btrials?\b|\bnon-RCTs?\b",
    re.IGNORECASE,
)


def _describes_own_randomization(text: str, in_title: bool) -> bool:
    for match in _RANDOMIZATION.finditer(text):
        before = text[: match.start()]
        if _NEGATION_BEFORE.search(before):
            continue
        after = text[match.end() : match.end() + 60]
        if _ALLOCATION.search(text[max(0, match.start() - 12) : match.end() + 25]):
            return True
        if _SAMPLING_AFTER.match(after):
            continue
        if (in_title or _SELF_REFERENCE_BEFORE.search(before)) and _SELF_DESCRIBED.search(
            after.split(".")[0]
        ):
            return True
    return False


def has_randomization(text: str, title: str = "") -> bool:
    """True when the record describes its own random allocation (not negated)."""
    if _RCT_ABBREVIATION.search(f"{title} {text}"):
        return True
    return _describes_own_randomization(title, in_title=True) or _describes_own_randomization(
        text, in_title=False
    )


def _first_match(rules: Iterable[tuple[re.Pattern[str], str]], text: str) -> str | None:
    return next((name for pattern, name in rules if pattern.search(text)), None)


def classify_study_design(
    publication_types: Iterable[str],
    title: str | None,
    abstract: str | None,
    study_type: StudyType | None = None,
) -> StudyDesign | None:
    """Classify a study design, or return None when nothing identifies it."""
    publication_types = [pt.strip() for pt in publication_types if pt and pt.strip()]
    for pattern, design in _PUBLICATION_TYPE_RULES:
        if any(pattern.search(pt) for pt in publication_types):
            return design

    if study_type in _NORMALIZED_TYPES:
        return _NORMALIZED_TYPES[study_type]

    title = title or ""
    text = f"{title} {abstract or ''}"

    if secondary := _first_match(_SECONDARY_TEXT, title):
        return StudyDesign(SECONDARY, secondary)
    if case := _first_match(_CASE_TEXT, title):
        return StudyDesign(CASE_LEVEL, case)
    if has_randomization(abstract or "", title):
        return StudyDesign(EXPERIMENTAL, "rct")
    if _NON_RANDOMIZED_TRIAL.search(text) or any(
        _TRIAL_PUBLICATION_TYPE.search(pt) for pt in publication_types
    ):
        return StudyDesign(EXPERIMENTAL, "non_randomized_trial")
    if secondary := _first_match(_SECONDARY_TEXT, text):
        return StudyDesign(SECONDARY, secondary)
    if case := _first_match(_CASE_TEXT, text):
        return StudyDesign(CASE_LEVEL, case)
    if observational := _first_match(_OBSERVATIONAL_TEXT, text):
        return StudyDesign(OBSERVATIONAL, observational)
    return None


# Primary designs a PICO can ask for. Reviews, guidelines and letters are never the
# primary evidence for a claim (see the P0-03 and P0-05 gates).
PRIMARY_STUDY_TYPES = frozenset(
    {
        StudyType.RCT,
        StudyType.COHORT,
        StudyType.CASE_CONTROL,
        StudyType.CROSS_SECTIONAL,
        StudyType.CASE_SERIES,
        StudyType.CASE_REPORT,
    }
)

# StudyType values a detected design satisfies. An RCT also counts wherever cohort
# studies are allowed: it follows a defined group forward in time, with the exposure
# assigned at random, so it is never weaker evidence than a cohort.
_SATISFIES: dict[str, frozenset[StudyType]] = {
    "rct": frozenset({StudyType.RCT, StudyType.COHORT}),
    "non_randomized_trial": frozenset({StudyType.COHORT}),
    "cohort": frozenset({StudyType.COHORT}),
    "prospective": frozenset({StudyType.COHORT}),
    "retrospective": frozenset({StudyType.COHORT, StudyType.CASE_CONTROL}),
    "registry": frozenset({StudyType.COHORT}),
    "real-world": frozenset({StudyType.COHORT}),
    "observational": frozenset(
        {StudyType.COHORT, StudyType.CASE_CONTROL, StudyType.CROSS_SECTIONAL}
    ),
    "case_control": frozenset({StudyType.CASE_CONTROL}),
    "cross_sectional": frozenset({StudyType.CROSS_SECTIONAL}),
    "case_report": frozenset({StudyType.CASE_REPORT}),
    "case_series": frozenset({StudyType.CASE_SERIES}),
    "case_study": frozenset({StudyType.CASE_REPORT}),
    "meta_analysis": frozenset({StudyType.META_ANALYSIS, StudyType.SYSTEMATIC_REVIEW}),
    "pooled_analysis": frozenset({StudyType.META_ANALYSIS}),
    "systematic_review": frozenset({StudyType.SYSTEMATIC_REVIEW, StudyType.META_ANALYSIS}),
    "scoping_review": frozenset({StudyType.NARRATIVE_REVIEW}),
    "umbrella_review": frozenset({StudyType.SYSTEMATIC_REVIEW}),
    "narrative_review": frozenset({StudyType.NARRATIVE_REVIEW}),
    "review": frozenset({StudyType.NARRATIVE_REVIEW}),
    "guideline": frozenset({StudyType.GUIDELINE}),
    "letter": frozenset({StudyType.LETTER}),
    "editorial": frozenset({StudyType.EDITORIAL}),
}


def design_allowed(design: StudyDesign, allowed: Iterable[StudyType | str]) -> bool:
    """True when ``design`` is one of the ``allowed`` study types."""
    allowed_types = {StudyType(t) for t in allowed}
    return bool(_SATISFIES.get(design.specific_type, frozenset()) & allowed_types)


def requires_rct(study_types: Iterable[StudyType | str]) -> bool:
    """True when RCTs are the only primary design the PICO allows."""
    primary = {StudyType(t) for t in study_types} & PRIMARY_STUDY_TYPES
    return primary == {StudyType.RCT}


def describe_study_types(study_types: Iterable[StudyType | str]) -> str:
    """Human-readable list, e.g. "RCT, cohort or case_control"."""
    names = ["RCT" if StudyType(t) is StudyType.RCT else StudyType(t).value for t in study_types]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"
