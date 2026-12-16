"""The question type decides which study designs the evidence gates accept."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from cdr.core.enums import GRADECertainty, RecordSource, StudyType
from cdr.core.schemas import PICO, EvidenceClaim, Record, Snippet, SourceRef
from cdr.core.study_design import StudyDesign, design_allowed, requires_rct
from cdr.interface.question_parser import (
    QUESTION_PARSER_PROMPT,
    QUESTION_TYPE_STUDY_TYPES,
    QuestionParser,
)
from cdr.verification.dod3_gates import EvidenceAnchoringGate, StudyTypeEnforcementGate
from cdr.verification.evidence_gates import GateResult, StudyTypeConsistencyGate

ROOT = Path(__file__).resolve().parent.parent
CASES = [json.loads(p.read_text()) for p in sorted((ROOT / "eval" / "cases").glob("*.json"))]
SCHEMA = json.loads((ROOT / "schemas" / "case_file.schema.json").read_text())

HARM = [StudyType.RCT, StudyType.COHORT, StudyType.CASE_CONTROL]


def parse(**fields) -> PICO:
    response = {
        "population": "Adults with migraine",
        "intervention": "Magnesium",
        "comparator": "Placebo",
        "comparator_source": "user_specified",
        "outcome": "Migraine frequency",
        **fields,
    }
    return QuestionParser(MagicMock())._parse_response(json.dumps(response))


class TestQuestionParser:
    def test_prompt_no_longer_hardcodes_rct(self):
        assert '"study_types": ["RCT"]' not in QUESTION_PARSER_PROMPT
        assert '"question_type"' in QUESTION_PARSER_PROMPT

    @pytest.mark.parametrize(
        ("question_type", "expected"),
        [
            ("therapy", [StudyType.RCT]),
            ("harm", HARM),
            ("prognosis", [StudyType.COHORT]),
            ("diagnosis", [StudyType.CROSS_SECTIONAL, StudyType.COHORT]),
            ("prevalence", [StudyType.CROSS_SECTIONAL, StudyType.COHORT]),
            ("exploratory", []),
        ],
    )
    def test_question_type_sets_study_types(self, question_type, expected):
        assert parse(question_type=question_type, study_types=[]).study_types == expected

    @pytest.mark.parametrize("question_type", [None, "", "mechanism-ish"])
    def test_missing_or_unknown_question_type_keeps_rct(self, question_type):
        assert parse(question_type=question_type).study_types == [StudyType.RCT]

    def test_designs_named_in_the_question_win(self):
        pico = parse(question_type="therapy", study_types=["Cohort", "case-control"])
        assert pico.study_types == [StudyType.COHORT, StudyType.CASE_CONTROL]


class TestCaseFiles:
    def test_schema_lists_the_parser_question_types(self):
        assert SCHEMA["properties"]["question_type"]["enum"] == list(QUESTION_TYPE_STUDY_TYPES)

    @pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
    def test_composition_cases_are_not_restricted_by_design(self, case):
        """Composing A + B => C draws on mechanistic and animal work, not only trials."""
        if case["composition_expected"]:
            assert QUESTION_TYPE_STUDY_TYPES[case["question_type"]] == []

    @pytest.mark.parametrize("case", CASES, ids=lambda c: c["id"])
    def test_every_case_declares_a_question_type(self, case):
        assert case.get("question_type") in QUESTION_TYPE_STUDY_TYPES


class TestAllowedDesigns:
    @pytest.mark.parametrize(
        ("study_types", "expected"),
        [
            ([StudyType.RCT], True),
            ([StudyType.RCT, StudyType.SYSTEMATIC_REVIEW, StudyType.META_ANALYSIS], True),
            (HARM, False),
            ([], False),
            (["rct"], True),
        ],
    )
    def test_requires_rct_only_when_rct_is_the_only_primary_design(self, study_types, expected):
        assert requires_rct(study_types) is expected

    @pytest.mark.parametrize(
        ("design", "allowed"),
        [
            (StudyDesign("observational", "cohort"), True),
            (StudyDesign("observational", "case_control"), True),
            (StudyDesign("experimental", "rct"), True),
            (StudyDesign("observational", "cross_sectional"), False),
            (StudyDesign("secondary", "meta_analysis"), False),
        ],
    )
    def test_design_allowed_for_harm_questions(self, design, allowed):
        assert design_allowed(design, HARM) is allowed

    def test_rct_is_never_flagged_where_cohorts_are_allowed(self):
        rct = StudyDesign("experimental", "rct")
        assert design_allowed(rct, [StudyType.COHORT])
        assert not design_allowed(rct, [StudyType.CROSS_SECTIONAL])

    def test_other_observational_designs_fail_a_cohort_question(self):
        assert not design_allowed(
            StudyDesign("observational", "cross_sectional"), [StudyType.COHORT]
        )
        assert not design_allowed(StudyDesign("case_level", "case_series"), [StudyType.COHORT])


def record(abstract: str) -> Record:
    return Record(
        record_id="pubmed_1",
        pmid="1",
        source=RecordSource.PUBMED,
        content_hash="hash_1",
        title="Magnesium and migraine",
        abstract=abstract,
    )


COHORT = record("A prospective cohort of 4,000 adults followed for ten years.")


@pytest.mark.parametrize(
    "gate",
    [StudyTypeEnforcementGate(strict=True), StudyTypeConsistencyGate(study_type_strict=True)],
    ids=["dod3", "evidence"],
)
class TestGatesUseAllowedDesigns:
    def pico(self, study_types):
        return PICO(
            population="Adults",
            intervention="Magnesium",
            comparator="Placebo",
            outcome="Migraine",
            study_types=study_types,
        )

    def test_cohort_passes_a_harm_question(self, gate):
        assert gate.check_record(COHORT, self.pico(HARM)).result == GateResult.PASS

    def test_cohort_still_fails_a_therapy_question(self, gate):
        result = gate.check_record(COHORT, self.pico([StudyType.RCT]))
        assert result.result == GateResult.FAIL
        assert "PICO requires RCT but record is observational/cohort" in (
            result.violations[0].message
        )

    def test_exploratory_question_is_not_restricted(self, gate):
        assert gate.check_record(COHORT, self.pico([])).result == GateResult.SKIP


def test_harm_claims_need_no_direct_rct():
    """P0-03 asks for direct RCT evidence only when RCTs are the only design allowed."""
    snippet = Snippet(
        snippet_id="pubmed_1_snip_0",
        text="Low serum magnesium was associated with more frequent migraine attacks.",
        source_ref=SourceRef(record_id="pubmed_1", pmid="1"),
    )
    claim = EvidenceClaim(
        claim_id="c1",
        claim_text="Low magnesium is associated with more frequent migraine in adults.",
        certainty=GRADECertainty.LOW,
        supporting_snippet_ids=[snippet.snippet_id],
    )
    gate = EvidenceAnchoringGate(strict=True)

    def violations(study_types):
        pico = PICO(
            population="Adults",
            intervention="Magnesium",
            comparator="Placebo",
            outcome="Migraine",
            study_types=study_types,
        )
        result = gate.check_claim_anchoring(claim, [snippet], [COHORT], pico)
        return [v.mismatch_type.value for v in result.violations]

    assert "evidence_not_direct_rct" in violations([StudyType.RCT])
    assert "evidence_not_direct_rct" not in violations(HARM)
