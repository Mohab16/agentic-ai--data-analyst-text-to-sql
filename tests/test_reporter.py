"""The reporter's answer contract, in isolation.

The reporter is the last place a checked investigation can turn into an
unchecked claim, so the important behavior is what it refuses. These tests pin
the deterministic confidence (the model's own value is ignored) and the hard
rejects (a number the evidence does not support cannot pass).
"""

from __future__ import annotations

import pytest

from agents.reporter import AnswerInvalid, parse_final_answer


def evidence(**overrides: object) -> dict:
    base: dict = {
        "queries": [{"id": "q_001", "status": "ok"}],
        "findings": [
            {
                "id": "f1",
                "evidence_query_ids": ["q_001"],
                "numbers": {"orders": 2631},
            }
        ],
        "stop_reason": "model_finished",
    }
    base.update(overrides)
    return base


def answer(**overrides: object) -> dict:
    base: dict = {
        "headline": "Completed orders rose.",
        "answer": "Completed orders reached 2631.",
        "findings": [
            {
                "claim": "Completed orders reached 2631.",
                "evidence_query_ids": ["q_001"],
                "numbers": {"orders": 2631},
            }
        ],
        "assumptions": [],
        "limitations": ["the data covers a single month"],
    }
    base.update(overrides)
    return base


def parse(
    payload: dict,
    *,
    ev: dict | None = None,
    plan: dict | None = None,
) -> object:
    return parse_final_answer(
        payload,
        evidence=ev or evidence(),
        plan=plan or {"answerable": True},
    )


def test_confidence_is_computed_without_a_model_field() -> None:
    result = parse(answer())
    assert result.confidence == "medium"
    assert 0 <= result.confidence_score <= 100
    assert result.confidence_reasons


def test_the_models_confidence_value_is_ignored() -> None:
    baseline = parse(answer())
    assert parse(answer(confidence="high")).confidence == baseline.confidence
    assert parse(answer(confidence="very high")).confidence == baseline.confidence
    assert parse(answer(confidence="low")).confidence == baseline.confidence


def test_high_confidence_is_never_reported_when_the_run_was_cut_short() -> None:
    result = parse(answer(confidence="high"), ev=evidence(stop_reason="query_budget"))
    assert result.confidence != "high"
    assert "query_budget" in " ".join(result.confidence_reasons)


def test_no_findings_forces_low_confidence() -> None:
    result = parse(
        answer(findings=[]),
        ev=evidence(findings=[]),
    )
    assert result.confidence == "low"


def test_an_unanswerable_plan_forces_low_confidence() -> None:
    result = parse(answer(), plan={"answerable": False})
    assert result.confidence == "low"


def test_a_number_the_evidence_does_not_support_is_rejected() -> None:
    bad = answer(
        findings=[
            {
                "claim": "Completed orders reached 9999.",
                "evidence_query_ids": ["q_001"],
                "numbers": {"orders": 9999},
            }
        ]
    )
    with pytest.raises(AnswerInvalid):
        parse(bad)


def test_an_over_long_headline_is_trimmed_not_repaired() -> None:
    long_headline = "word " * 60  # 300 characters
    result = parse(answer(headline=long_headline.strip()))
    assert len(result.headline) <= 160
    assert result.headline.endswith("word")


def test_a_non_slug_number_key_is_normalised() -> None:
    payload = answer(
        findings=[
            {
                "claim": "Completed orders reached 2631.",
                "evidence_query_ids": ["q_001"],
                "numbers": {"Completed Orders": 2631},
            }
        ]
    )
    assert parse(payload).findings[0].numbers == {"completed_orders": 2631}
