"""Calibrated confidence: deterministic, explainable, and conservative."""

from __future__ import annotations

from core.confidence import LEVELS, Confidence, assess


def plan(*, answerable: bool = True, checks: int = 2) -> dict:
    return {
        "answerable": answerable,
        "checks": [{"id": f"c{i}"} for i in range(checks)],
    }


def evidence(
    *,
    findings: int = 2,
    queries: int = 4,
    stop_reason: str = "model_finished",
    failed: int = 0,
    truncated: int = 0,
) -> dict:
    statuses = ["ok"] * max(0, queries - failed) + ["error"] * failed
    return {
        "findings": [
            {"id": f"f{i}", "evidence_query_ids": [f"q_{i:03d}"], "numbers": {"n": i}}
            for i in range(findings)
        ],
        "queries": [
            {"id": f"q_{i:03d}", "status": status, "truncated": i < truncated}
            for i, status in enumerate(statuses)
        ],
        "stop_reason": stop_reason,
    }


def test_a_clean_multi_finding_run_is_high() -> None:
    result = assess(plan(), evidence(findings=2, queries=4))
    assert result.level == "high"
    assert result.score >= 80
    assert set(result.reasons)


def test_a_single_finding_run_is_medium_not_high() -> None:
    result = assess(plan(checks=1), evidence(findings=1, queries=1))
    assert result.level == "medium"
    assert 45 <= result.score < 80


def test_a_budget_stop_can_never_be_high() -> None:
    result = assess(
        plan(checks=3),
        evidence(findings=3, queries=6, failed=1, stop_reason="query_budget"),
    )
    assert result.level != "high"
    assert any("query_budget" in reason for reason in result.reasons)


def test_an_unknown_stop_reason_can_never_be_high() -> None:
    result = assess(plan(), evidence(findings=3, queries=5, stop_reason="report_invalid"))
    assert result.level != "high"


def test_an_unanswerable_plan_is_always_low() -> None:
    result = assess(
        plan(answerable=False),
        evidence(findings=3, queries=5),
    )
    assert result.level == "low"
    assert result.score <= 20
    assert any("cannot answer" in reason for reason in result.reasons)


def test_no_findings_is_always_low() -> None:
    result = assess(plan(), evidence(findings=0, queries=2))
    assert result.level == "low"
    assert any("no findings" in reason for reason in result.reasons)


def test_no_successful_query_is_low() -> None:
    result = assess(
        plan(),
        evidence(findings=0, queries=2, failed=2),
    )
    assert result.level == "low"
    assert any("no query returned rows" in reason for reason in result.reasons)


def test_failed_queries_lower_the_score() -> None:
    clean = assess(plan(), evidence(findings=2, queries=4))
    degraded = assess(plan(), evidence(findings=2, queries=4, failed=2))
    assert degraded.score < clean.score
    assert any("failed query" in reason for reason in degraded.reasons)


def test_truncated_results_lower_the_score() -> None:
    clean = assess(plan(), evidence(findings=2, queries=4))
    truncated = assess(plan(), evidence(findings=2, queries=4, truncated=2))
    assert truncated.score < clean.score
    assert any("truncated" in reason for reason in truncated.reasons)


def test_partial_check_coverage_lowers_the_score() -> None:
    covered = assess(plan(checks=2), evidence(findings=2, queries=4))
    partial = assess(plan(checks=3), evidence(findings=1, queries=4))
    assert partial.score < covered.score
    assert any("planned checks" in reason for reason in partial.reasons)


def test_the_score_is_bounded_and_the_level_is_known() -> None:
    for findings, queries, failed in ((0, 0, 0), (5, 20, 10), (1, 1, 0)):
        result = assess(plan(), evidence(findings=findings, queries=queries, failed=failed))
        assert 0 <= result.score <= 100
        assert result.level in LEVELS


def test_the_assessment_is_deterministic() -> None:
    first = assess(plan(), evidence(findings=2, queries=3, failed=1))
    second = assess(plan(), evidence(findings=2, queries=3, failed=1))
    assert first == second
    assert isinstance(first, Confidence)


def test_empty_context_does_not_crash() -> None:
    result = assess(None, None)
    assert result.level == "low"
    assert any("no findings" in reason for reason in result.reasons)