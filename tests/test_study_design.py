"""Tests for the shared study design classifier and the gates that use it."""

import pytest

from cdr.core.enums import RecordSource, StudyType
from cdr.core.schemas import PICO, Record
from cdr.core.study_design import StudyDesign, classify_study_design, has_randomization
from cdr.verification.dod3_gates import StudyTypeEnforcementGate
from cdr.verification.evidence_gates import GateResult, StudyTypeConsistencyGate


def make_pico(study_types: list[StudyType]) -> PICO:
    return PICO(
        population="patients with atrial fibrillation",
        intervention="aspirin",
        comparator="placebo",
        outcome="stroke",
        study_types=study_types,
    )


def make_record(abstract: str, title: str = "Aspirin study") -> Record:
    return Record(
        record_id="pubmed_1",
        pmid="1",
        source=RecordSource.PUBMED,
        content_hash="hash_1",
        title=title,
        abstract=abstract,
    )


def design(text: str = "", title: str = "Study", publication_types=(), study_type=None):
    return classify_study_design(list(publication_types), title, text, study_type)


class TestRandomizationLanguage:
    @pytest.mark.parametrize(
        "text",
        [
            "In this randomized, double-blind controlled trial, 400 adults were enrolled.",
            "We randomized 1000 patients with atrial fibrillation to apixaban or aspirin.",
            "Participants were randomised to magnesium or placebo.",
            "Patients were randomly assigned to two groups.",
            "Results of the RCT are reported.",
            "This prospective, randomized, comparative study was carried out at a clinic.",
        ],
    )
    def test_random_allocation_is_detected(self, text):
        assert has_randomization(text)

    @pytest.mark.parametrize(
        "text",
        [
            "A non-randomized controlled trial of aspirin.",
            "A non randomised controlled trial of aspirin.",
            "This nonrandomized controlled trial compared two doses.",
            "Patients were not randomized; allocation followed clinician choice.",
            "A quasi-randomized trial by day of admission.",
            "A non-RCT comparison of two clinics.",
            "Survival after myocardial infarction in a population cohort.",
            "We reviewed a random sample of charts.",
            "In this study a randomized sample of households was surveyed.",
            "Unlike previous randomized controlled trials, this cohort followed 900 adults.",
            "A meta-analysis of 12 RCTs found no effect.",
        ],
    )
    def test_negated_or_absent_randomization_is_not_detected(self, text):
        assert not has_randomization(text)


class TestClassifyStudyDesign:
    def test_non_randomized_trial_is_not_an_rct(self):
        result = design("A non-randomized controlled trial of aspirin in atrial fibrillation.")
        assert result == StudyDesign("experimental", "non_randomized_trial")

    def test_randomized_in_title_is_an_rct(self):
        result = design("Adults with migraine.", title="Magnesium for migraine: a randomized trial")
        assert result == StudyDesign("experimental", "rct")

    def test_cohort_that_cites_trials_is_observational(self):
        result = design(
            "Unlike earlier randomized controlled trials, this prospective cohort followed 900 adults."
        )
        assert result == StudyDesign("observational", "cohort")

    def test_infarction_does_not_read_as_rct(self):
        result = design("Retrospective cohort of patients after myocardial infarction.")
        assert result == StudyDesign("observational", "cohort")

    def test_prose_mentioning_comments_or_letters_is_not_a_letter(self):
        result = design(
            "Patients were randomized to aspirin or placebo. We comment on adherence "
            "and the letter sent to participants."
        )
        assert result == StudyDesign("experimental", "rct")

    def test_review_of_trials_is_secondary(self):
        result = design(
            "We pooled randomized controlled trials of magnesium.",
            title="Magnesium for migraine: a systematic review and meta-analysis",
        )
        assert result == StudyDesign("secondary", "meta_analysis")

    def test_generic_clinical_trial_tag_needs_randomization_language(self):
        assert design(
            "Open-label, single-arm study of magnesium.", publication_types=["Clinical Trial"]
        ) == StudyDesign("experimental", "non_randomized_trial")
        assert design(
            "Patients were randomized to magnesium or placebo.",
            publication_types=["Clinical Trial, Phase III"],
        ) == StudyDesign("experimental", "rct")

    @pytest.mark.parametrize(
        ("publication_types", "expected"),
        [
            (
                ["Journal Article", "Randomized Controlled Trial"],
                StudyDesign("experimental", "rct"),
            ),
            (["Review", "Case Reports"], StudyDesign("case_level", "case_report")),
            (["Meta-Analysis", "Review"], StudyDesign("secondary", "meta_analysis")),
            (["Comment", "Letter"], StudyDesign("letter_editorial", "letter")),
            (["Observational Study"], StudyDesign("observational", "observational")),
            (["Review"], StudyDesign("secondary", "review")),
        ],
    )
    def test_publication_types(self, publication_types, expected):
        assert design("Patients were randomized.", publication_types=publication_types) == expected

    def test_normalized_study_type_is_used_before_text(self):
        assert design("Ambiguous text.", study_type=StudyType.COHORT) == StudyDesign(
            "observational", "cohort"
        )

    def test_nothing_identifies_the_design(self):
        assert design("Aspirin in patients with atrial fibrillation.") is None


NON_RANDOMIZED = make_record(
    title="Aspirin after stroke",
    abstract="A non-randomized controlled trial of aspirin in patients with atrial fibrillation.",
)


@pytest.mark.parametrize(
    "gate",
    [StudyTypeEnforcementGate(strict=True), StudyTypeConsistencyGate(study_type_strict=True)],
    ids=["dod3", "evidence"],
)
class TestGatesRequireRandomization:
    def test_non_randomized_trial_fails_when_rct_required(self, gate):
        result = gate.check_record(NON_RANDOMIZED, make_pico(study_types=[StudyType.RCT]))
        assert result.result == GateResult.FAIL

    def test_rct_passes_when_rct_required(self, gate):
        record = make_record(abstract="Patients were randomized to aspirin or placebo.")
        result = gate.check_record(record, make_pico(study_types=[StudyType.RCT]))
        assert result.result == GateResult.PASS
        assert result.metadata["specific_type"] == "rct"

    def test_rct_about_infarction_with_comments_passes(self, gate):
        pico: PICO = make_pico(study_types=[StudyType.RCT])
        record = make_record(
            abstract="Patients with myocardial infarction were randomized to aspirin or "
            "placebo. We comment on the results."
        )
        assert gate.check_record(record, pico).result == GateResult.PASS
