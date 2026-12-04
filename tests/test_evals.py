"""The live eval harness: loading, deterministic checks, and aggregation.

These tests inject a runner, so they exercise the harness without calling a model.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from core.config import Settings
from core.orchestrator import RunOutcome
from core.types import AgentResult, TaskState
from evals.harness import (
    EvalCase,
    ExpectedNumber,
    apply_fixture,
    evaluate,
    load_dataset,
    render_json,
    run_suite,
)


def make_outcome(
    *,
    plan_answerable: bool = True,
    investigation_findings: list[dict] | None = None,
    answer_findings: list[dict] | None = None,
    confidence: str = "medium",
    confidence_score: int = 0,
    limitations: tuple[str, ...] = ("only two months of data",),
    numbers: dict[str, float] | None = None,
    headline: str = "Orders rose to 274 in November 2026.",
    text: str = "There were 274 orders in November 2026.",
    status: str = "done",
) -> RunOutcome:
    if investigation_findings is None:
        investigation_findings = [
            {"id": "f1", "claim": text, "numbers": numbers or {}}
        ]
    if answer_findings is None:
        answer_findings = [
            {"claim": text, "numbers": numbers or {}, "evidence_query_ids": ["q_001"]}
        ]
    plan = AgentResult(status="ok", data={"answerable": plan_answerable})
    investigation = AgentResult(
        status="ok",
        data={
            "findings": investigation_findings,
            "queries": [],
            "stop_reason": "model_finished",
        },
    )
    answer = AgentResult(
        status="ok",
        data={
            "headline": headline,
            "answer": text,
            "findings": answer_findings,
            "limitations": list(limitations),
            "confidence": confidence,
            "confidence_score": confidence_score,
        },
    )
    return RunOutcome(
        state=TaskState(
            task_id="tsk_eval",
            status=status,
            error=None if status == "done" else "boom",
        ),
        artifacts={"plan": plan, "investigate": investigation, "answer": answer},
    )


def case(**overrides) -> EvalCase:
    base = {
        "id": "c1",
        "question": "How many orders in November 2026?",
        "expected_numbers": (ExpectedNumber("orders", 274),),
        "expect_mentions": ("November",),
        "min_findings": 1,
    }
    base.update(overrides)
    return EvalCase(**base)


# ---------------------------------------------------------------------------
# Checks
# ---------------------------------------------------------------------------


def test_a_passing_case_passes_every_check() -> None:
    result = evaluate(case(), make_outcome(numbers={"orders": 274}))
    assert result.passed is True
    assert result.failures == ()
    assert result.tokens_in == 0


def test_a_missing_number_fails() -> None:
    result = evaluate(case(), make_outcome(numbers={"orders": 300}))
    assert result.passed is False
    assert any("orders=274" in failure for failure in result.failures)


def test_a_number_within_tolerance_passes() -> None:
    expected = EvalCase(
        id="c",
        question="q",
        expected_numbers=(ExpectedNumber("revenue", 100403.23, tolerance=1.0),),
        expect_mentions=(),
        min_findings=1,
    )
    result = evaluate(expected, make_outcome(numbers={"revenue": 100403.0}))
    assert result.passed is True


def test_a_missing_mention_fails() -> None:
    result = evaluate(
        case(expect_mentions=("South",), expected_numbers=()),
        make_outcome(text="The North led with 86 orders."),
    )
    assert result.passed is False
    assert any("South" in failure for failure in result.failures)


def test_prose_numbers_are_checked_when_requested() -> None:
    expected = EvalCase(
        id="c",
        question="q",
        expected_numbers=(ExpectedNumber("revenue", 100403.23, prose=True),),
        expect_mentions=(),
        min_findings=1,
    )
    result = evaluate(expected, make_outcome(text="Revenue was 100,403 in October."))
    assert result.passed is True


def test_an_answerable_case_requires_findings() -> None:
    result = evaluate(
        case(expected_numbers=()),
        make_outcome(investigation_findings=[], answer_findings=[]),
    )
    assert result.passed is False
    assert any("investigation has findings" in c.name for c in result.checks if not c.passed)


def test_an_unanswerable_case_passes() -> None:
    expected = EvalCase(
        id="u",
        question="What was marketing spend?",
        answerable=False,
        expect_mentions=("marketing",),
        min_findings=0,
    )
    outcome = make_outcome(
        plan_answerable=False,
        investigation_findings=[],
        answer_findings=[],
        confidence="low",
        limitations=("the schema has no marketing table",),
        headline="Cannot answer from this data.",
        text="The schema has no marketing spend table.",
    )
    assert evaluate(expected, outcome).passed is True


def test_an_unanswerable_case_fails_if_it_answers_anyway() -> None:
    expected = EvalCase(
        id="u",
        question="What was marketing spend?",
        answerable=False,
        expect_mentions=(),
        min_findings=0,
    )
    outcome = make_outcome(
        plan_answerable=True,
        answer_findings=[{"claim": "spend was 100", "numbers": {"spend": 100}}],
        numbers={"spend": 100},
    )
    result = evaluate(expected, outcome)
    assert result.passed is False
    assert any("unanswerable" in failure for failure in result.failures)


def test_a_failed_run_is_a_failed_case() -> None:
    result = evaluate(case(), make_outcome(status="error"))
    assert result.passed is False
    assert result.status == "error"
    assert any("status was error" in failure for failure in result.failures)


# ---------------------------------------------------------------------------
# Suite and dataset
# ---------------------------------------------------------------------------


def test_the_runner_gets_cache_off_and_the_fixture(settings: Settings) -> None:
    seen: dict[str, object] = {}

    def runner(run_settings: Settings, _question: str) -> RunOutcome:
        seen["cache"] = run_settings.answer_cache
        seen["seed"] = run_settings.mock_seed
        seen["reference"] = run_settings.reference_date
        return make_outcome(numbers={"orders": 274})

    suite = run_suite(
        settings,
        [case()],
        fixture={"mock_seed": 7, "reference_date": "2026-12-02"},
        runner=runner,
    )

    assert seen["cache"] is False
    assert seen["seed"] == 7
    assert seen["reference"] == date(2026, 12, 2)
    assert suite.passed == 1


def test_the_suite_aggregates_results(settings: Settings) -> None:
    good = make_outcome(numbers={"orders": 274})
    bad = make_outcome(numbers={"orders": 1})

    def runner(_settings: Settings, question: str) -> RunOutcome:
        return good if question == "good" else bad

    suite = run_suite(
        settings,
        [
            case(id="good", question="good"),
            case(id="bad", question="bad"),
        ],
        runner=runner,
    )

    assert (suite.total, suite.passed) == (2, 1)
    assert suite.pass_rate == 0.5


def test_calibration_groups_runs_by_computed_confidence(
    settings: Settings,
) -> None:
    def runner(_settings: Settings, question: str) -> RunOutcome:
        if question == "high-pass":
            return make_outcome(
                numbers={"orders": 274}, confidence="high", confidence_score=90
            )
        if question == "high-fail":
            return make_outcome(
                numbers={"orders": 1}, confidence="high", confidence_score=85
            )
        return make_outcome(
            numbers={"orders": 274}, confidence="low", confidence_score=20
        )

    suite = run_suite(
        settings,
        [
            case(id="high-pass", question="high-pass"),
            case(id="high-fail", question="high-fail"),
            case(id="low-pass", question="low-pass"),
        ],
        runner=runner,
    )

    rows = {row["level"]: row for row in suite.calibration}
    assert rows["high"]["runs"] == 2
    assert rows["high"]["passed"] == 1
    assert rows["high"]["pass_rate"] == 0.5
    assert rows["high"]["mean_score"] == 87.5
    assert rows["low"]["runs"] == 1
    assert rows["low"]["passed"] == 1
    assert rows["low"]["mean_score"] == 20


def test_render_calibration_shows_each_level(settings: Settings) -> None:
    from evals.harness import render_calibration

    suite = run_suite(
        settings,
        [case()],
        runner=lambda _s, _q: make_outcome(
            numbers={"orders": 274}, confidence="high", confidence_score=90
        ),
    )
    text = render_calibration(suite)
    assert "Calibration" in text
    assert "high" in text
    assert "90" in text


def test_repeat_runs_each_case(settings: Settings) -> None:
    calls = {"n": 0}

    def runner(_settings: Settings, _question: str) -> RunOutcome:
        calls["n"] += 1
        return make_outcome(numbers={"orders": 274})

    suite = run_suite(settings, [case()], runner=runner, repeat=3)
    assert calls["n"] == 3
    assert suite.total == 3
    assert [r.attempt for r in suite.results] == [1, 2, 3]


def test_load_dataset_reads_the_fixture(tmp_path) -> None:
    path = tmp_path / "dataset.json"
    path.write_text(
        json.dumps(
            {
                "fixture": {"mock_seed": 1},
                "cases": [{"id": "c", "question": "q"}],
            }
        ),
        encoding="utf-8",
    )
    fixture, cases = load_dataset(path)
    assert fixture == {"mock_seed": 1}
    assert cases[0].id == "c"


def test_load_dataset_accepts_a_bare_list(tmp_path) -> None:
    path = tmp_path / "dataset.json"
    path.write_text(json.dumps([{"id": "c", "question": "q"}]), encoding="utf-8")
    fixture, cases = load_dataset(path)
    assert fixture == {}
    assert len(cases) == 1


def test_apply_fixture_overrides_only_the_named_fields(settings: Settings) -> None:
    pinned = apply_fixture(
        settings,
        {"mock_seed": 9, "mock_months": 3, "reference_date": "2026-01-31"},
    )
    assert pinned.mock_seed == 9
    assert pinned.mock_months == 3
    assert pinned.reference_date == date(2026, 1, 31)
    assert pinned.llm_model == settings.llm_model


def test_the_shipped_dataset_is_valid() -> None:
    from pathlib import Path

    dataset = Path(__file__).resolve().parents[1] / "evals" / "dataset.json"
    fixture, cases = load_dataset(dataset)
    assert fixture["reference_date"] == "2026-12-02"
    assert len(cases) >= 5
    assert any(not c.answerable for c in cases)


def test_json_report_has_a_summary(settings: Settings) -> None:
    suite = run_suite(
        settings,
        [case()],
        fixture={"mock_seed": 7},
        runner=lambda _s, _q: make_outcome(numbers={"orders": 274}),
    )
    payload = json.loads(render_json(suite))
    assert payload["summary"]["passed"] == 1
    assert payload["results"][0]["passed"] is True
    assert payload["calibration"][0]["level"] == "medium"