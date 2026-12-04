"""Context assembly: one builder, declared reads, hard budget.

Rules: X-01 (build, don't accumulate), X-02 (only declared reads), X-03
(deterministic truncation, recorded in the trace), X-06 (static instruction is
separate from assembled context).
"""

from __future__ import annotations

import json
from typing import Any

from core.types import AgentResult, Step
from core.utils import is_slug, truncate_text

# Agent-specific context budgets (characters). The planner only needs the
# question and schema, the investigator carries a tool transcript, and the
# reporter needs the findings but not every query preview.
AGENT_CONTEXT_BUDGETS = {
    "planner": 6_000,
    "investigator": 10_000,
    "reporter": 10_000,
}

_ARTIFACT_MARKER = "[artifact: "
_STRUCTURED_MARKER = "\n[structured]\n"
# Truncation marker format - shared with core.utils.truncate_text
TRUNCATION_MARKER = "\n\n... [context truncated: {omitted} chars omitted] ...\n\n"


def build_context(
    step: Step,
    artifacts: dict[str, AgentResult],
    settings: Settings,
    budget: int,
) -> tuple[str, bool]:
    """Assemble the step's input from its declared reads only.

    Applies agent-specific evidence limits to keep context within budget.

    Returns `(context, truncated)`. The result never exceeds `budget` characters.
    """
    parts = [f"[step: {step.id}]\n{step.instruction}"]
    for artifact_id in step.reads:
        artifact = artifacts.get(artifact_id)
        if artifact is None or artifact.status != "ok":
            continue
        # Apply evidence limits from settings to reduce token usage
        limit = settings.evidence_limits.get(artifact_id, 6)
        if limit > 0 and artifact.data:
            body = render_artifact_limited(artifact, limit, artifact_id)
        else:
            body = render_artifact(artifact)
        # An empty artifact (e.g. no metrics catalog configured) adds no signal.
        if body.strip():
            parts.append(f"[artifact: {artifact_id}]\n{body}")
    return truncate("\n\n".join(parts), budget)


def _json(data: Any) -> str:
    """Compact single-line JSON: no indentation, deterministic key order."""
    return json.dumps(data, ensure_ascii=False, sort_keys=True)


def render_artifact(artifact: AgentResult) -> str:
    """One representation per artifact: structured JSON when there is a payload.

    Sending both the structured payload and the rendered prose doubled the size
    of every context. Agents that need the machine half read it back with
    `read_artifact`; the prose half is only used when there is no payload.
    """
    if not artifact.data:
        return artifact.text
    return f"[structured]\n{_json(artifact.data)}"


def render_artifact_limited(
    artifact: AgentResult, limit: int, artifact_id: str = ""
) -> str:
    """Render an artifact with its structured payload actually limited.

    The investigation payload is the one that grows: it carries every query,
    its SQL and a preview. The reporter only needs the findings and the queries
    those findings cite, so the rest is dropped and previews are capped.
    """
    if not artifact.data:
        return artifact.text[:2_000]

    data = artifact.data
    if artifact_id == "investigate":
        data = _slim_investigation(data, limit)
    return f"[structured]\n{_json(data)}"


def _slim_investigation(data: dict[str, Any], limit: int) -> dict[str, Any]:
    """Findings + the queries they cite, capped at `limit` queries."""
    findings = data.get("findings")
    if not isinstance(findings, list):
        findings = []
    queries = data.get("queries")
    if not isinstance(queries, list):
        queries = []

    cited: set[str] = set()
    for finding in findings:
        if not isinstance(finding, dict):
            continue
        for query_id in finding.get("evidence_query_ids") or []:
            cited.add(str(query_id))

    kept: list[dict[str, Any]] = []
    for record in queries:
        if not isinstance(record, dict):
            continue
        query_id = str(record.get("id"))
        # Keep cited queries (their ids back the answer) and failures (they
        # explain limitations), but drop un-cited successes. Row previews are
        # not needed: the reporter validates against the findings' numbers.
        if query_id in cited or record.get("status") != "ok":
            kept.append(_slim_query(record))

    if not kept:
        kept = [
            _slim_query(record)
            for record in queries[:limit]
            if isinstance(record, dict)
        ]

    return {
        "findings": findings,
        "queries": kept[: max(1, limit)],
        "notes": data.get("notes") or [],
        "open_questions": data.get("open_questions") or [],
        "stop_reason": data.get("stop_reason"),
    }


def _slim_query(record: dict[str, Any]) -> dict[str, Any]:
    sql = record.get("sql") or ""
    return {
        "id": record.get("id"),
        "status": record.get("status"),
        "sql": sql[:400],
        "row_count": record.get("row_count"),
        "duration_ms": record.get("duration_ms"),
        "truncated": record.get("truncated"),
        "columns": record.get("columns"),
        "error_kind": record.get("error_kind"),
        "error_message": record.get("error_message"),
    }


def read_artifact(context: str, artifact_id: str) -> dict[str, Any] | None:
    """The structured payload of a declared artifact, as the agent received it.

    Agents have to check their own output against upstream evidence, and the
    evidence reaches them as text. The `[structured]` block is the machine-readable
    half of that text, so this is the supported way to read it back: no agent
    hand-parses the rendering, and no agent reaches past the context it was given
    (X-02).

    Returns `None` when the artifact is absent, carries no payload, or its payload
    was cut by truncation. Callers must fail closed on `None` rather than proceeding
    without the evidence they meant to check against.
    """
    header = f"{_ARTIFACT_MARKER}{artifact_id}]"
    start = context.find(header)
    if start < 0:
        return None

    body_start = start + len(header)
    next_start = context.find(f"\n\n{_ARTIFACT_MARKER}", body_start)
    block = context[body_start:next_start] if next_start >= 0 else context[body_start:]

    marker = block.find(_STRUCTURED_MARKER)
    if marker < 0:
        return None

    after = block[marker + len(_STRUCTURED_MARKER) :]
    # The structured payload is first in the block; trailing text after the
    # JSON object is the prose half. raw_decode parses the first JSON value
    # and ignores whatever follows, so braces inside the prose (e.g. in SQL
    # strings) cannot throw off the boundary.
    decoder = json.JSONDecoder()
    try:
        payload, _ = decoder.raw_decode(after)
    except json.JSONDecodeError:
        return None
    return payload if isinstance(payload, dict) else None


def truncate(text: str, budget: int) -> tuple[str, bool]:
    """Deterministic head/tail truncation. Never returns more than `budget` chars.
    
    Delegates to the shared ``core.utils.truncate_text`` implementation to ensure
    the truncation marker is never split and the result always fits within budget.
    """
    return truncate_text(text, budget)


def _compact_json(data: dict) -> str:
    """Compact JSON serialization for smaller token usage.
    
    Uses minimal whitespace while remaining valid JSON.
    """
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def _split(available: int) -> tuple[int, int]:
    head = (available * 3) // 5
    return head, available - head
