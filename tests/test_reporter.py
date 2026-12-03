"""The reporter's answer contract, in isolation.

The reporter is the last place a checked investigation can turn into an
unchecked claim, so the important behavior is what it refuses. These tests pin
the safe defaults (a missing confidence must not cost a repair) and the hard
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
        "confidence": "medium",
    }
    base.update(overrides)
    return base


def parse(payload: dict, *, ev: dict | None = None) -> object:
    return parse_final_answer(
        payload, evidence=ev or evidence(), plan={"answerable": True}
    )


def test_a_missing_confidence_defaults_to_medium_without_a_repair() -> None:
    payload = answer()
    del payload["confidence"]
    assert parse(payload).confidence == "medium"


def test_an_unrecognised_confidence_defaults_to_medium() -> None:
    assert parse(answer(confidence="very high")).confidence == "medium"


def test_high_confidence_is_rejected_when_the_investigation_was_cut_short() -> None:
    with pytest.raises(AnswerInvalid):
        parse(answer(confidence="high"), ev=evidence(stop_reason="query_budget"))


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
