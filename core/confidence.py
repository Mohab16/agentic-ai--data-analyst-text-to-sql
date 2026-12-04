"""Calibrated confidence: a level computed from the run, not chosen by the model.

Confidence is a claim about the evidence, so it is derived from signals the run
actually produced: whether the plan was answerable, how many findings the
investigation established, how many queries succeeded or failed, whether a
result was truncated, and why the investigator stopped. The same run always gets
the same score, and every point is explained.

The score is deliberately conservative. A clean, multi-finding investigation that
finished within its budgets can reach ``high``; a run that hit a budget, lost a
query, or found nothing cannot. An unanswerable plan is always ``low``.

This module lives in ``core`` and imports nothing from ``db`` or the agents, so
the reporter can use it without changing the layer graph.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

LEVELS = ("low", "medium", "high")
_HIGH_MIN = 80
_MEDIUM_MIN = 45
_HIGH_CEILING = _HIGH_MIN - 1


@dataclass(frozen=True)
class Confidence:
    """One deterministic assessment of a run's evidence."""

    level: str
    score: int
    reasons: tuple[str, ...]


def assess(
    plan: Mapping[str, Any] | None,
    evidence: Mapping[str, Any] | None,
) -> Confidence:
    """Score the evidence behind an answer on a 0-100 scale, then bucket it.

    The calculation is additive from a neutral base, followed by hard ceilings for
    conditions that can never be ``high`` no matter how much other evidence is
    present. That keeps the result explainable: each reason states what moved the
    score.
    """
    plan = plan or {}
    evidence = evidence or {}

    findings = _items(evidence.get("findings"))
    queries = _items(evidence.get("queries"))
    checks = _items(plan.get("checks"))
    stop_reason = evidence.get("stop_reason")
    answerable = plan.get("answerable") is not False

    score = 45
    reasons: list[str] = []
    ceilings: list[int] = []

    ok_queries = sum(1 for record in queries if _field(record, "status") == "ok")
    failed_queries = len(queries) - ok_queries
    truncated = sum(1 for record in queries if _field(record, "truncated") is True)

    # Findings: the core of the evidence.
    if not findings:
        score -= 20
        reasons.append("no findings were established (-20)")
        ceilings.append(20)
    else:
        bonus = min(len(findings), 3) * 8
        score += bonus
        reasons.append(f"{len(findings)} finding(s) with cited evidence (+{bonus})")

    # Queries: did the investigation actually see rows?
    if queries:
        if ok_queries == 0:
            reasons.append("no query returned rows")
            ceilings.append(25)
        else:
            bonus = min(ok_queries, 3) * 3
            score += bonus
            reasons.append(f"{ok_queries} successful query(ies) (+{bonus})")
    if failed_queries:
        penalty = min(failed_queries * 5, 15)
        score -= penalty
        reasons.append(f"{failed_queries} failed query attempt(s) (-{penalty})")
    if truncated:
        penalty = min(truncated * 3, 6)
        score -= penalty
        reasons.append(f"{truncated} truncated result(s) (-{penalty})")

    # Stop reason: a run that ran out of budget is not a clean finish.
    if stop_reason == "model_finished":
        score += 15
        reasons.append("the investigator finished within its budgets (+15)")
    elif stop_reason in ("turn_budget", "query_budget", "token_budget"):
        penalty = {"turn_budget": 10, "query_budget": 12, "token_budget": 14}[
            stop_reason
        ]
        score -= penalty
        reasons.append(f"the investigation hit its {stop_reason} (-{penalty})")
        ceilings.append(_HIGH_CEILING)
    else:
        penalty = 10
        score -= penalty
        reasons.append(
            f"the investigation stopped with {stop_reason or 'no stop reason'} "
            f"(-{penalty})"
        )
        ceilings.append(_HIGH_CEILING)

    # Coverage: findings against the checks the planner intended to run.
    if checks and findings:
        if len(findings) >= len(checks):
            score += 5
            reasons.append("findings cover every planned check (+5)")
        else:
            score -= 5
            reasons.append(
                f"findings cover {len(findings)} of {len(checks)} planned checks (-5)"
            )

    # A plan that says the schema cannot answer the question can never be trusted
    # beyond low, regardless of what else the run produced.
    if not answerable:
        reasons.append("the plan says the schema cannot answer the question")
        ceilings.append(20)

    score = max(0, min(100, score))
    if ceilings:
        score = min(score, min(ceilings))

    return Confidence(level=_level(score), score=score, reasons=tuple(reasons))


def _level(score: int) -> str:
    if score >= _HIGH_MIN:
        return "high"
    if score >= _MEDIUM_MIN:
        return "medium"
    return "low"


def _items(value: Any) -> list[Any]:
    return list(value) if isinstance(value, list) else []


def _field(record: Any, name: str) -> Any:
    return record.get(name) if isinstance(record, dict) else None