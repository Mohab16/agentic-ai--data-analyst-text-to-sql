"""Live evaluation harness for the analyst pipeline.

The golden tests in ``tests/`` use a scripted model: they prove the pipeline is
consistent, not that a real model answers correctly. This package runs a small
dataset of questions against the **configured model** and checks deterministic
facts — expected numbers, required entities, and answerability — then reports
pass rate, tokens, and latency.

Design choices:

- A case pins the mock fixture (seed, months, reference date) so the data does
  not move with the calendar. A real Postgres backend is evaluated as-is.
- The answer cache is disabled, so every case measures a real run.
- Checks are deterministic (numbers within tolerance, case-insensitive mentions,
  findings/limitations), never an LLM judge.
- The runner is injectable, so the harness itself is unit-tested without a model.
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import date
from pathlib import Path
from typing import Any

import wire
from core.config import Settings
from core.orchestrator import RunOutcome
from core.types import AgentResult

DEFAULT_DATASET = Path("evals/dataset.json")
_ARTIFACTS = ("plan", "investigate", "answer")


# ---------------------------------------------------------------------------
# Contracts
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ExpectedNumber:
    """One number the answer must contain, with an optional absolute tolerance."""

    name: str
    value: float
    tolerance: float | None = None
    prose: bool = False


@dataclass(frozen=True)
class EvalCase:
    id: str
    question: str
    answerable: bool = True
    expected_numbers: tuple[ExpectedNumber, ...] = ()
    expect_mentions: tuple[str, ...] = ()
    min_findings: int = 1
    max_findings: int | None = None
    tags: tuple[str, ...] = ()


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str = ""


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    question: str
    attempt: int
    passed: bool
    checks: tuple[Check, ...]
    failures: tuple[str, ...]
    task_id: str
    status: str
    stop_reason: str | None
    headline: str
    tokens_in: int
    tokens_out: int
    duration_s: float
    cached: bool
    error: str | None = None
    # Computed by core.confidence from the evidence, not chosen by the model.
    confidence: str = ""
    confidence_score: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "question": self.question,
            "attempt": self.attempt,
            "passed": self.passed,
            "failures": list(self.failures),
            "checks": [
                {"name": c.name, "passed": c.passed, "detail": c.detail}
                for c in self.checks
            ],
            "task_id": self.task_id,
            "status": self.status,
            "stop_reason": self.stop_reason,
            "headline": self.headline,
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "duration_s": round(self.duration_s, 2),
            "cached": self.cached,
            "error": self.error,
            "confidence": self.confidence,
            "confidence_score": self.confidence_score,
        }


@dataclass(frozen=True)
class SuiteResult:
    results: tuple[CaseResult, ...]
    fixture: dict[str, Any]
    model: str

    @property
    def total(self) -> int:
        return len(self.results)

    @property
    def passed(self) -> int:
        return sum(1 for r in self.results if r.passed)

    @property
    def pass_rate(self) -> float:
        return (self.passed / self.total) if self.total else 0.0

    @property
    def tokens_in(self) -> int:
        return sum(r.tokens_in for r in self.results)

    @property
    def tokens_out(self) -> int:
        return sum(r.tokens_out for r in self.results)

    @property
    def duration_s(self) -> float:
        return sum(r.duration_s for r in self.results)

    @property
    def calibration(self) -> list[dict[str, Any]]:
        """Pass rate and mean score per computed confidence level.

        This is what "calibrated" means here: a level is only useful if the runs
        it labels as high pass more often than the ones it labels low. The
        harness reports both so a drift in either direction is visible.
        """
        order = {"high": 0, "medium": 1, "low": 2}
        buckets: dict[str, list[CaseResult]] = {}
        for result in self.results:
            buckets.setdefault(result.confidence or "unscored", []).append(result)

        rows: list[dict[str, Any]] = []
        for level, group in sorted(
            buckets.items(), key=lambda item: order.get(item[0], 99)
        ):
            passed = sum(1 for result in group if result.passed)
            scores = [r.confidence_score for r in group if r.confidence_score]
            rows.append(
                {
                    "level": level,
                    "runs": len(group),
                    "passed": passed,
                    "pass_rate": round(passed / len(group), 4),
                    "mean_score": (
                        round(sum(scores) / len(scores), 1) if scores else None
                    ),
                }
            )
        return rows

    def to_dict(self) -> dict[str, Any]:
        return {
            "model": self.model,
            "fixture": self.fixture,
            "summary": {
                "total": self.total,
                "passed": self.passed,
                "pass_rate": round(self.pass_rate, 4),
                "tokens_in": self.tokens_in,
                "tokens_out": self.tokens_out,
                "duration_s": round(self.duration_s, 2),
            },
            "calibration": self.calibration,
            "results": [r.to_dict() for r in self.results],
        }


Runner = Callable[[Settings, str], RunOutcome]


# ---------------------------------------------------------------------------
# Dataset
# ---------------------------------------------------------------------------


def load_dataset(path: Path | str = DEFAULT_DATASET) -> tuple[dict[str, Any], tuple[EvalCase, ...]]:
    """Load ``{"fixture": {...}, "cases": [...]}`` (or a bare list of cases)."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if isinstance(raw, list):
        fixture: dict[str, Any] = {}
        rows = raw
    elif isinstance(raw, dict):
        fixture = raw.get("fixture") or {}
        rows = raw.get("cases") or []
    else:  # pragma: no cover - defensive
        raise ValueError("the dataset must be an object or a list")

    cases = tuple(_load_case(row) for row in rows)
    if not cases:
        raise ValueError("the dataset has no cases")
    return fixture, cases


def _load_case(raw: Any) -> EvalCase:
    if not isinstance(raw, dict):
        raise ValueError("each case must be an object")
    identifier = str(raw.get("id") or "").strip()
    question = str(raw.get("question") or "").strip()
    if not identifier or not question:
        raise ValueError("each case needs a non-empty id and question")

    numbers = []
    for item in raw.get("expected_numbers") or []:
        if not isinstance(item, dict) or "value" not in item:
            raise ValueError(
                f"{identifier}: each expected number needs a name and a value"
            )
        numbers.append(
            ExpectedNumber(
                name=str(item.get("name") or "number"),
                value=float(item["value"]),
                tolerance=(
                    float(item["tolerance"])
                    if item.get("tolerance") is not None
                    else None
                ),
                prose=bool(item.get("prose", False)),
            )
        )

    return EvalCase(
        id=identifier,
        question=question,
        answerable=bool(raw.get("answerable", True)),
        expected_numbers=tuple(numbers),
        expect_mentions=tuple(str(m) for m in raw.get("expect_mentions") or []),
        min_findings=int(raw.get("min_findings", 1)),
        max_findings=(
            int(raw["max_findings"]) if raw.get("max_findings") is not None else None
        ),
        tags=tuple(str(t) for t in raw.get("tags") or []),
    )


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def apply_fixture(settings: Settings, fixture: dict[str, Any]) -> Settings:
    """Pin the mock fixture (and any explicit overrides) for reproducibility."""
    overrides: dict[str, Any] = {}
    if "database_backend" in fixture:
        overrides["database_backend"] = str(fixture["database_backend"])
    if "mock_seed" in fixture:
        overrides["mock_seed"] = int(fixture["mock_seed"])
    if "mock_months" in fixture:
        overrides["mock_months"] = int(fixture["mock_months"])
    if "reference_date" in fixture:
        overrides["reference_date"] = date.fromisoformat(str(fixture["reference_date"]))
    return replace(settings, **overrides)


def run_suite(
    settings: Settings,
    cases: Iterable[EvalCase],
    *,
    fixture: dict[str, Any] | None = None,
    runner: Runner | None = None,
    repeat: int = 1,
    on_result: Callable[[CaseResult], None] | None = None,
) -> SuiteResult:
    """Run every case ``repeat`` times and evaluate each run.

    The answer cache is off so a hit cannot mask a prompt or model regression.
    """
    fixture = fixture or {}
    eval_settings = replace(apply_fixture(settings, fixture), answer_cache=False)
    run = runner or (lambda s, q: wire.answer_question(s, q))
    results: list[CaseResult] = []

    for case in cases:
        for attempt in range(1, max(1, repeat) + 1):
            started = time.monotonic()
            try:
                outcome = run(eval_settings, case.question)
            except Exception as exc:  # noqa: BLE001 - a failed case is a result
                result = CaseResult(
                    case_id=case.id,
                    question=case.question,
                    attempt=attempt,
                    passed=False,
                    checks=(),
                    failures=(f"runner raised: {type(exc).__name__}: {exc}",),
                    task_id="",
                    status="error",
                    stop_reason=None,
                    headline="",
                    tokens_in=0,
                    tokens_out=0,
                    duration_s=time.monotonic() - started,
                    cached=False,
                    error=str(exc),
                )
            else:
                result = evaluate(
                    case,
                    outcome,
                    duration_s=time.monotonic() - started,
                    attempt=attempt,
                )
            results.append(result)
            if on_result is not None:
                on_result(result)

    return SuiteResult(
        results=tuple(results),
        fixture=dict(fixture),
        model=settings.llm_model,
    )


# ---------------------------------------------------------------------------
# Evaluation
# ---------------------------------------------------------------------------


def evaluate(
    case: EvalCase, outcome: RunOutcome, *, duration_s: float = 0.0, attempt: int = 1
) -> CaseResult:
    """Check one run against the case's deterministic expectations."""
    plan = _data(outcome, "plan")
    investigation = _data(outcome, "investigate")
    answer = _data(outcome, "answer")
    checks: list[Check] = []

    status = outcome.state.status
    checks.append(_check("status done", status == "done", f"status was {status}"))
    if status != "done":
        return _result(
            case, outcome, checks, duration_s=duration_s, attempt=attempt
        )

    if case.answerable:
        checks.append(
            _check(
                "plan says answerable",
                plan.get("answerable") is not False,
                "the plan marked the question unanswerable",
            )
        )
        findings = _findings(investigation)
        checks.append(
            _check(
                "investigation has findings",
                len(findings) >= case.min_findings,
                f"{len(findings)} finding(s), need {case.min_findings}",
            )
        )
        answer_findings = _findings(answer)
        checks.append(
            _check(
                "answer presents findings",
                len(answer_findings) >= 1,
                f"{len(answer_findings)} answer finding(s)",
            )
        )
        if case.max_findings is not None:
            checks.append(
                _check(
                    "finding count within cap",
                    len(findings) <= case.max_findings,
                    f"{len(findings)} finding(s), cap {case.max_findings}",
                )
            )
    else:
        checks.append(
            _check(
                "plan says unanswerable",
                plan.get("answerable") is False,
                "the plan did not mark the question unanswerable",
            )
        )
        checks.append(
            _check(
                "investigation has no findings",
                len(_findings(investigation)) == 0,
                f"{len(_findings(investigation))} finding(s) were produced",
            )
        )
        checks.append(
            _check(
                "answer has no findings",
                len(_findings(answer)) == 0,
                f"{len(_findings(answer))} answer finding(s) were produced",
            )
        )
        checks.append(
            _check(
                "answer confidence is low",
                answer.get("confidence") == "low",
                f"confidence was {answer.get('confidence')!r}",
            )
        )

    limitations = answer.get("limitations") or []
    checks.append(
        _check("answer states limitations", bool(limitations), "no limitations listed")
    )

    numbers = _structured_numbers(outcome)
    text = _answer_text(outcome)
    for expected in case.expected_numbers:
        candidates = list(numbers)
        if expected.prose:
            candidates.extend(_numbers_in_text(text))
        passed = any(
            _matches(candidate, expected.value, expected.tolerance)
            for candidate in candidates
        )
        detail = (
            f"{expected.name}={expected.value:g} was not found"
            if not passed
            else f"{expected.name}={expected.value:g}"
        )
        checks.append(_check(f"number {expected.name}", passed, detail))

    lowered = text.lower()
    for mention in case.expect_mentions:
        checks.append(
            _check(
                f"mentions {mention!r}",
                mention.lower() in lowered,
                f"the answer does not mention {mention!r}",
            )
        )

    return _result(case, outcome, checks, duration_s=duration_s, attempt=attempt)


def _result(
    case: EvalCase,
    outcome: RunOutcome,
    checks: list[Check],
    *,
    duration_s: float,
    attempt: int,
) -> CaseResult:
    failures = tuple(c.detail for c in checks if not c.passed)
    answer = _data(outcome, "answer")
    investigation = _data(outcome, "investigate")
    tokens_in = sum(
        getattr(outcome.artifacts.get(name), "tokens_in", 0) for name in _ARTIFACTS
    )
    tokens_out = sum(
        getattr(outcome.artifacts.get(name), "tokens_out", 0) for name in _ARTIFACTS
    )
    return CaseResult(
        case_id=case.id,
        question=case.question,
        attempt=attempt,
        passed=not failures,
        checks=tuple(checks),
        failures=failures,
        task_id=outcome.state.task_id,
        status=outcome.state.status,
        stop_reason=(
            str(investigation.get("stop_reason"))
            if investigation.get("stop_reason")
            else None
        ),
        headline=str(answer.get("headline") or ""),
        tokens_in=tokens_in,
        tokens_out=tokens_out,
        duration_s=duration_s,
        cached=outcome.cached,
        error=outcome.state.error,
        confidence=str(answer.get("confidence") or ""),
        confidence_score=int(answer.get("confidence_score") or 0),
    )


def _check(name: str, passed: bool, detail: str = "") -> Check:
    return Check(name=name, passed=passed, detail="" if passed else detail)


def _data(outcome: RunOutcome, name: str) -> dict[str, Any]:
    result: AgentResult | None = outcome.artifacts.get(name)
    if result is None or not isinstance(result.data, dict):
        return {}
    return result.data


def _findings(data: dict[str, Any]) -> list[Any]:
    findings = data.get("findings")
    return list(findings) if isinstance(findings, list) else []


def _structured_numbers(outcome: RunOutcome) -> list[float]:
    numbers: list[float] = []
    for name in ("investigate", "answer"):
        for finding in _findings(_data(outcome, name)):
            if not isinstance(finding, dict):
                continue
            values = finding.get("numbers")
            if not isinstance(values, dict):
                continue
            for value in values.values():
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    continue
                number = float(value)
                if math.isfinite(number):
                    numbers.append(number)
    return numbers


_NUMBER = re.compile(r"(?<![\d.-])-?\d[\d,]*(?:\.\d+)?")


def _numbers_in_text(text: str) -> list[float]:
    numbers: list[float] = []
    for match in _NUMBER.findall(text):
        try:
            numbers.append(float(match.replace(",", "")))
        except ValueError:  # pragma: no cover - the regex only yields numbers
            continue
    return numbers


def _answer_text(outcome: RunOutcome) -> str:
    answer = _data(outcome, "answer")
    parts = [str(answer.get("headline") or ""), str(answer.get("answer") or "")]
    for finding in _findings(answer):
        if isinstance(finding, dict):
            parts.append(str(finding.get("claim") or ""))
    return "\n".join(parts)


def _matches(candidate: float, expected: float, tolerance: float | None) -> bool:
    if tolerance is not None and tolerance > 0:
        return abs(candidate - expected) <= tolerance
    return math.isclose(candidate, expected, rel_tol=1e-3, abs_tol=1e-9)


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def render_console(suite: SuiteResult) -> str:
    lines = [
        f"Eval: {suite.total} run(s) | model {suite.model or '-'} | cache off",
    ]
    if suite.fixture:
        fixture = ", ".join(f"{key}={value}" for key, value in sorted(suite.fixture.items()))
        lines.append(f"Fixture: {fixture}")
    lines.append("")
    lines.extend(format_result(result) for result in suite.results)
    lines.append("")
    lines.append(render_calibration(suite))
    lines.append("")
    lines.append(render_summary(suite))
    return "\n".join(lines)


def render_calibration(suite: SuiteResult) -> str:
    """One line per confidence level: runs, passes, pass rate, mean score."""
    rows = suite.calibration
    if not rows:
        return "Calibration: no scored runs."
    lines = ["Calibration (computed confidence vs checked outcomes):"]
    for row in rows:
        mean = "-" if row["mean_score"] is None else f"{row['mean_score']:.0f}"
        lines.append(
            f"  {row['level']:<8} {row['runs']:>2} run(s)  "
            f"{row['passed']:>2} passed  {row['pass_rate'] * 100:>5.1f}%  "
            f"mean score {mean}"
        )
    return "\n".join(lines)


def format_result(result: CaseResult) -> str:
    """One case as a compact block, shared by the live printer and the report."""
    label = "PASS" if result.passed else "FAIL"
    name = (
        f"{result.case_id} (attempt {result.attempt})"
        if result.attempt > 1
        else result.case_id
    )
    lines = [
        f"{label}  {name:<28} "
        f"{_compact(result.tokens_in)}->{_compact(result.tokens_out)} tok  "
        f"{result.duration_s:6.1f}s"
    ]
    if result.headline:
        lines.append(f"      {result.headline}")
    for failure in result.failures:
        lines.append(f"      x {failure}")
    return "\n".join(lines)


def render_summary(suite: SuiteResult) -> str:
    return (
        f"Result: {suite.passed}/{suite.total} passed "
        f"({suite.pass_rate * 100:.1f}%) | "
        f"tokens {suite.tokens_in:,} in / {suite.tokens_out:,} out | "
        f"{suite.duration_s:.1f}s total"
    )


def render_json(suite: SuiteResult) -> str:
    return json.dumps(suite.to_dict(), ensure_ascii=False, indent=2)


def _compact(value: int) -> str:
    if value < 1000:
        return str(value)
    return f"{value / 1000:.1f}k"