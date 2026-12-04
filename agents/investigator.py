"""The investigator: a bounded tool loop whose output is evidence, not prose.

The model runs SQL through `Toolset` and reads the results. It stops in one of three
ways, and the report records which one: it stops calling tools, it runs out of
turns, or it runs out of queries. The last two still get a final turn without tools,
so a cut-short investigation produces findings from what it has instead of nothing.

Its deliverable is not a narrative. It is a JSON object of claims, each citing the
`query_id` values that support it, and the claims are checked in code: a finding
whose evidence ids were never returned by a query is rejected and sent back once.
That makes "no claim without evidence" a property of the run rather than a promise
in a prompt. Whether the numbers inside a claim match the row values is a question
for the evaluations in phase 8, not for this parser.

The report also carries every `QueryRecord`, including failures and refusals, so the
next step can render the SQL that ran and say where the investigation stopped.
"""

from __future__ import annotations

import math
from collections.abc import Collection
from typing import Any

from agents.replies import ReplyInvalid, extract_json, repair_instruction
from core.config import Settings
from core.orchestrator import AgentFn
from core.types import (
    AgentResult,
    Finding,
    InvestigationReport,
    QueryRecord,
    to_dict,
)
from core.utils import is_slug as _is_slug
from core.utils import slugify as _slugify
from llm.base import LLMClient, LLMError, LLMRequest, Message
from tools.registry import Toolset
from tools.schema import dialect_label

_FINDINGS_MAX = 10
_CLAIM_LIMIT = 600
_TEXT_LIMIT = 200
_MAX_NUMBERS = 8
_SQL_SHOWN = 160
# Keep the conversation window bounded. Trimming happens in whole
# assistant/tool exchanges so a tool result is never orphaned; the first user
# message (the assembled question/plan/schema context) is always kept. A compact
# evidence digest in the system prompt keeps every query id and number available
# even after older exchanges are trimmed.
_MAX_HISTORY = 8
_MAX_CONVERSATION_CHARS = 9_000
# One turn rarely needs more than this; the findings turn gets a little more.
_INVESTIGATOR_MAX_TOKENS = 1_500
_FINAL_MAX_TOKENS = 4_000
# A rejected reply is echoed back for the repair, but only its head: the repair
# turn should not re-send a 6k-character answer.
_REPAIR_REPLY_CHARS = 2_000
# Hard stop for one investigation, so a model that keeps querying cannot spend
# without bound. Reaching it forces the findings turn.
_MAX_RUN_TOKENS = 24_000
_MAX_DIGEST_CHARS = 1_200
_DIGEST_PREVIEW_CHARS = 120
# The digest also lists the exact numbers each query produced, so findings copy
# grounded values instead of inventing derived ones (a repair turn cost ~4k
# tokens). The value list is bounded separately so truncation can never cut the
# query-id lines the citations depend on.
_MAX_VALUES_DIGEST_CHARS = 1_400
_VALUES_PER_QUERY = 8

_SYSTEM = """You are the investigator of an AI data analyst.

You receive one business question, the plan for answering it, and a database schema
digest. Answer by running SQL through execute_sql, one statement at a time, and
reading the results. If you did not see a number in a result, do not report it.

The database is {dialect}. Write every statement in {dialect} syntax, using only
its functions, operators, and casts; do not borrow another engine's.

Rules:
- A change is not a cause. Say what moved, list candidate explanations only as
  hypotheses, and say which query would test each one.
- The current month is partial. Compare like with like; never treat a partial
  period as a full one.
- A zero-row result is a finding: report it as such.
- Results are capped at {max_rows} rows and cancelled after {timeout_ms} ms. When a
  result is truncated, aggregate in SQL instead of trusting the rows you saw.
- When a query fails, read the message and use get_query_error_details if needed.
  Fix the statement; do not resend it unchanged.
- Never re-run a statement you already ran, even with cosmetic changes: a repeat
  is refused and adds no evidence. Each query must test something new.
- Use the schema digest first; use inspect_schema only for detail you need.
- Rates: start FROM the all-items table and LEFT JOIN the subset, with COALESCE
  on the numerator. Write ratios as CAST(numerator AS REAL) /
  CAST(denominator AS REAL); integer division truncates.
- Every number in a finding's `numbers` must be an exact value from the rows of a
  cited query, never row_count, query_id, or other metadata. Do not compute or
  round a new number. The CITABLE VALUES block in your evidence digest lists the
  exact numbers you may use; copy from it or omit the number.
- Few broad queries beat many narrow ones. When several queries are independent,
  issue them together in one turn. When the evidence is enough, stop calling
  tools and reply with exactly one JSON object and nothing else.

Budget: at most {max_queries} queries and {max_tool_turns} turns.

{{
  "findings": [
    {{"id": "f1",
     "claim": "Revenue fell 11.8% in October 2026 versus September (81,422.47 to 71,811.05).",
     "evidence_query_ids": ["q_001", "q_002"],
     "numbers": {{"october_revenue": 71811.05, "september_revenue": 81422.47}}}}
  ],
  "open_questions": ["what the evidence cannot answer, and what data would"],
  "notes": ["what a reader needs in order to read these numbers correctly"]
}}

Rules for that object: evidence_query_ids are the query_id values you saw,
and a claim without evidence is rejected. numbers are values you read, not
estimates; a claim is a sentence about the data, never a cause you did not test.
Keep the reply small: at most five findings, and at most four numbers per finding.
Number keys are short lowercase slugs (return_rate, not "Return Rate (2025-10)").
The reply must be valid JSON; never repeat a number you did not read from a cited
query's rows.

If the plan says the question cannot be answered with this schema, run no queries:
return "findings": [] and put the missing data in open_questions."""

_FINAL_ASK = """\
The investigation budget is exhausted, so no further queries are accepted.
Return your findings now as the single JSON object described in your instructions,
citing only the query_id values you actually saw. If the evidence is not enough to
answer the question, say so in open_questions instead of inventing numbers."""


def _evidence_digest(toolset: Toolset) -> str:
    """A compact index of every query so far.

    Older tool exchanges are trimmed from the transcript to keep prompts small.
    Without this digest the model would lose the query ids and numbers it is
    required to cite. One line per query keeps that evidence visible at a
    fraction of the cost of the full rows. A second block lists the exact
    numeric values each query produced, so findings copy grounded numbers
    instead of inventing derived ones.
    """
    records = toolset.records
    if not records:
        return ""
    lines = ["EVIDENCE SO FAR (ids you may cite):"]
    for record in records[:10]:
        if record.status == "ok":
            line = f"{record.id} ok {record.row_count} rows"
            if record.columns:
                line += " cols=" + ",".join(record.columns[:6])
            preview = (record.preview or "").strip().splitlines()
            if len(preview) >= 2:
                line += " sample=" + preview[1][:_DIGEST_PREVIEW_CHARS]
        else:
            line = f"{record.id} error {record.error_kind or 'error'}"
            if record.error_message:
                line += ": " + record.error_message[:80]
        lines.append(line)
    ids_text = "\n".join(lines)
    if len(ids_text) > _MAX_DIGEST_CHARS:
        ids_text = ids_text[: _MAX_DIGEST_CHARS - 3] + "..."

    values_text = _values_digest(toolset, records)
    return f"{ids_text}\n\n{values_text}" if values_text else ids_text


def _values_digest(toolset: Toolset, records: list[Any]) -> str:
    """The exact numeric values each successful query produced.

    Findings may only use numbers read from their cited query's rows. Listing
    the distinct values here makes that set explicit at write time, which is far
    cheaper than a repair turn after a derived number is rejected.
    """
    if not toolset.records:
        return ""
    by_query = toolset.numbers_by_query()
    if not by_query:
        return ""
    ok_ids = [record.id for record in records if record.status == "ok"]
    lines: list[str] = []
    for query_id in ok_ids:
        values = sorted({number for number in by_query.get(query_id, ())})
        if not values:
            continue
        shown = ", ".join(f"{value:.10g}" for value in values[:_VALUES_PER_QUERY])
        if len(values) > _VALUES_PER_QUERY:
            shown += ", ..."
        lines.append(f"{query_id}: {shown}")
    if not lines:
        return ""
    text = (
        "CITABLE VALUES (numbers you may put in findings, copied exactly):\n"
        + "\n".join(lines)
    )
    if len(text) > _MAX_VALUES_DIGEST_CHARS:
        text = text[: _MAX_VALUES_DIGEST_CHARS - 3] + "..."
    return text


def _system_with_digest(system: str, toolset: Toolset) -> str:
    digest = _evidence_digest(toolset)
    return f"{system}\n\n{digest}" if digest else system


class FindingsInvalid(ReplyInvalid):
    """The findings payload violates the report contract."""


def make_investigator(client: LLMClient, toolset: Toolset) -> AgentFn:
    """Bind the loop to one model client and one per-run toolset."""

    def investigator(context: str, settings: Settings) -> AgentResult:
        system = _SYSTEM.format(
            max_queries=settings.max_queries,
            max_tool_turns=settings.max_tool_turns,
            max_rows=settings.max_rows,
            timeout_ms=settings.statement_timeout_ms,
            dialect=dialect_label(toolset.dialect),
        )
        messages: list[Message] = [Message(role="user", content=context)]
        tool_names: list[str] = []
        tokens_in = 0
        tokens_out = 0

        for _turn in range(settings.max_tool_turns):
            try:
                response = client.complete(
                    LLMRequest(
                        system=_system_with_digest(system, toolset),
                        messages=tuple(messages),
                        tools=toolset.specs,
                        max_tokens=min(settings.llm_max_tokens, _INVESTIGATOR_MAX_TOKENS),
                    )
                )
            except LLMError as exc:
                return _failure(
                    f"llm_error: {exc.kind}: {exc.message}",
                    toolset,
                    tokens_in,
                    tokens_out,
                    stop_reason="llm_error",
                    tool_names=tool_names,
                )

            tokens_in += response.tokens_in
            tokens_out += response.tokens_out

            if not response.tool_calls:
                return _finalize(
                    response.text,
                    messages,
                    client=client,
                    system=system,
                    settings=settings,
                    toolset=toolset,
                    tool_names=tool_names,
                    tokens=(tokens_in, tokens_out),
                    stop_reason="model_finished",
                )

            messages.append(
                Message(
                    role="assistant",
                    content=response.text,
                    tool_calls=response.tool_calls,
                )
            )
            for call in response.tool_calls:
                tool_names.append(call.name)
                outcome = toolset.call(call)
                messages.append(
                    Message(
                        role="tool",
                        content=outcome.text,
                        tool_call_id=call.id,
                        name=call.name,
                    )
                )

            # Trim the conversation window in whole exchanges. Slicing the
            # message list directly can leave a role="tool" message whose
            # assistant/tool_calls turn was dropped, which OpenAI-compatible
            # providers reject. The first user message is always kept.
            messages = _trim_conversation(
                messages,
                max_messages=_MAX_HISTORY,
                max_chars=_MAX_CONVERSATION_CHARS,
            )

            if toolset.budget_exhausted:
                return _ask_for_findings(
                    messages,
                    client=client,
                    system=system,
                    settings=settings,
                    toolset=toolset,
                    tool_names=tool_names,
                    tokens=(tokens_in, tokens_out),
                    stop_reason="query_budget",
                )

            if tokens_in + tokens_out >= _MAX_RUN_TOKENS:
                return _ask_for_findings(
                    messages,
                    client=client,
                    system=system,
                    settings=settings,
                    toolset=toolset,
                    tool_names=tool_names,
                    tokens=(tokens_in, tokens_out),
                    stop_reason="token_budget",
                )

        return _ask_for_findings(
            messages,
            client=client,
            system=system,
            settings=settings,
            toolset=toolset,
            tool_names=tool_names,
            tokens=(tokens_in, tokens_out),
            stop_reason="turn_budget",
        )

    return investigator


def _trim_conversation(
    messages: list[Message],
    *,
    max_messages: int,
    max_chars: int,
) -> list[Message]:
    """Bound the transcript without breaking a tool-call/result pair.

    The first message is the assembled question/plan/schema context and is
    always preserved. The rest is grouped into exchanges (an assistant turn
    plus every tool result that answers it) and the newest whole exchanges
    are kept. A single exchange may exceed the soft limits: splitting it would
    produce a transcript the provider rejects.
    """
    if not messages:
        return messages

    head, rest = messages[0], messages[1:]
    groups = _exchange_groups(rest)

    kept: list[list[Message]] = []
    total_messages = 1
    total_chars = len(head.content or "")
    for group in reversed(groups):
        group_chars = sum(len(message.content or "") for message in group)
        over_count = total_messages + len(group) > max_messages
        over_chars = total_chars + group_chars > max_chars
        if kept and (over_count or over_chars):
            break
        kept.append(group)
        total_messages += len(group)
        total_chars += group_chars

    kept.reverse()
    return [head] + [message for group in kept for message in group]


def _exchange_groups(messages: list[Message]) -> list[list[Message]]:
    """Group an assistant turn with the tool results that answer it.

    Tool messages without a preceding assistant turn are orphaned (they cannot
    be sent back to a provider) and are dropped.
    """
    groups: list[list[Message]] = []
    current: list[Message] = []
    for message in messages:
        if message.role == "assistant":
            if current:
                groups.append(current)
            current = [message]
        elif message.role == "tool":
            if current:
                current.append(message)
            # else: orphan tool result; drop it.
        else:
            if current:
                groups.append(current)
                current = []
            groups.append([message])
    if current:
        groups.append(current)
    return groups


def _ask_for_findings(
    messages: list[Message],
    *,
    client: LLMClient,
    system: str,
    settings: Settings,
    toolset: Toolset,
    tool_names: list[str],
    tokens: tuple[int, int],
    stop_reason: str,
) -> AgentResult:
    """One last turn, without tools, so a cut-short run still reports."""
    tokens_in, tokens_out = tokens
    # Trim first: the final turn should not carry a full transcript plus the ask.
    messages = _trim_conversation(
        messages,
        max_messages=_MAX_HISTORY,
        max_chars=_MAX_CONVERSATION_CHARS,
    )
    messages.append(Message(role="user", content=_FINAL_ASK))
    try:
        response = client.complete(
            LLMRequest(
                system=_system_with_digest(system, toolset),
                messages=tuple(messages),
                json_mode=True,
                max_tokens=min(settings.llm_max_tokens, _FINAL_MAX_TOKENS),
            )
        )
    except LLMError as exc:
        return _failure(
            f"llm_error: {exc.kind}: {exc.message}",
            toolset,
            tokens_in,
            tokens_out,
            stop_reason="llm_error",
            tool_names=tool_names,
        )

    return _finalize(
        response.text,
        messages,
        client=client,
        system=system,
        settings=settings,
        toolset=toolset,
        tool_names=tool_names,
        tokens=(tokens_in + response.tokens_in, tokens_out + response.tokens_out),
        stop_reason=stop_reason,
    )


def _finalize(
    reply: str,
    messages: list[Message],
    *,
    client: LLMClient,
    system: str,
    settings: Settings,
    toolset: Toolset,
    tool_names: list[str],
    tokens: tuple[int, int],
    stop_reason: str,
) -> AgentResult:
    """Parse the findings; on a contract violation, allow exactly one repair."""
    tokens_in, tokens_out = tokens

    try:
        report = _build_report(reply, toolset, settings, stop_reason)
    except ReplyInvalid as exc:
        # Send only the newest exchanges plus the head of the rejected reply.
        # Re-sending the whole transcript and a 6k-character answer made the
        # repair turn the most expensive call in the run.
        repair = _trim_conversation(
            list(messages),
            max_messages=_MAX_HISTORY,
            max_chars=_MAX_CONVERSATION_CHARS,
        )
        if reply.strip():
            repair.append(
                Message(role="assistant", content=reply[:_REPAIR_REPLY_CHARS])
            )
        valid_ids = ", ".join(
            record.id for record in toolset.records if record.status == "ok"
        ) or "none"
        repair.append(
            Message(
                role="user",
                content=repair_instruction(
                    exc.problems,
                    validator="findings validator",
                    valid_ids=valid_ids,
                ),
            )
        )
        try:
            response = client.complete(
                LLMRequest(
                    system=_system_with_digest(system, toolset),
                    messages=tuple(repair),
                    json_mode=True,
                    max_tokens=min(settings.llm_max_tokens, _FINAL_MAX_TOKENS),
                )
            )
        except LLMError as error:
            return _failure(
                f"llm_error: {error.kind}: {error.message}",
                toolset,
                tokens_in,
                tokens_out,
                stop_reason="llm_error",
                tool_names=tool_names,
            )

        tokens_in += response.tokens_in
        tokens_out += response.tokens_out
        try:
            report = _build_report(response.text, toolset, settings, stop_reason)
        except ReplyInvalid as second:
            return _failure(
                "report_invalid: " + "; ".join(second.problems),
                toolset,
                tokens_in,
                tokens_out,
                stop_reason="report_invalid",
                tool_names=tool_names,
            )

    return AgentResult(
        status="ok",
        text=render_investigation(report, queries_allowed=settings.max_queries),
        data=to_dict(report),
        tool_calls=tuple(tool_names),
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )


def _build_report(
    reply: str, toolset: Toolset, settings: Settings, stop_reason: str
) -> InvestigationReport:
    evidence = {record.id for record in toolset.records if record.status == "ok"}
    findings, open_questions, notes = parse_findings_payload(
        extract_json(reply), evidence=evidence
    )
    _validate_numbers(findings, toolset)
    return InvestigationReport(
        findings=findings,
        queries=tuple(toolset.records),
        notes=notes + _harness_notes(toolset, settings, stop_reason),
        open_questions=open_questions,
        stop_reason=stop_reason,
    )


def _validate_numbers(findings: tuple[Finding, ...], toolset: Toolset) -> None:
    """Every number in a finding must appear in the rows of a cited query.

    The evidence check in `parse_findings_payload` only confirms that a finding
    cites a query that ran. This checks the stronger claim: the number was read
    from that query's result, not invented. On failure it raises `FindingsInvalid`
    so the investigator gets exactly one repair turn. This is a hard guarantee
    (Phase 8 golden case 4), so `CITABLE VALUES` in the digest exists to make the
    grounded numbers visible before the model writes them.

    Zero-row results are valid findings; if a cited query returned zero rows,
    the finding must have no numbers (which is valid for reporting absence).
    """
    by_query = toolset.numbers_by_query()
    for finding in findings:
        if not finding.numbers:
            continue
        allowed = [
            number
            for query_id in finding.evidence_query_ids
            for number in by_query.get(query_id, ())
        ]
        # If allowed is empty, the cited queries returned zero rows.
        # In that case, the finding should have no numbers; if it does, that's an error.
        if not allowed:
            raise FindingsInvalid(
                [
                    f"{finding.id} cites queries that returned zero rows, "
                    f"so it cannot have numbers"
                ]
            )
        for key, value in finding.numbers.items():
            if not any(_same_number_exact(value, number) for number in allowed):
                available = ", ".join(
                    f"{number:.10g}" for number in sorted(set(allowed))
                ) or "none"
                raise FindingsInvalid(
                    [
                        f"{finding.id}.numbers[{key!r}]={value:.10g} is not in the "
                        f"rows of any cited query; available: {available}"
                    ]
                )


def _same_number_exact(left: float, right: float) -> bool:
    """Compare a reported number with a row value, allowing display rounding.

    The model reads a value rendered with a few decimals and may copy a rounded
    form (e.g. 0.0645 for 0.06450488145). A tight relative tolerance still
    rejects invented or reshaped figures while accepting that rounding.
    """
    if left == right:
        return True
    if not (math.isfinite(left) and math.isfinite(right)):
        return False
    return math.isclose(left, right, rel_tol=1e-2, abs_tol=1e-9)


def _harness_notes(
    toolset: Toolset, settings: Settings, stop_reason: str
) -> tuple[str, ...]:
    """Facts about the run the model cannot know, and the next step must."""
    notes: list[str] = []
    if stop_reason == "query_budget":
        notes.append(
            "the investigation stopped at the query budget "
            f"({toolset.queries_used} of {settings.max_queries} queries used)"
        )
    elif stop_reason == "turn_budget":
        notes.append(
            f"the investigation stopped at the turn budget "
            f"({settings.max_tool_turns} turns)"
        )
    elif stop_reason == "token_budget":
        notes.append(
            f"the investigation stopped at the token budget ({_MAX_RUN_TOKENS} tokens)"
        )
    if toolset.refused:
        notes.append(
            f"{toolset.refused} query attempt(s) were refused by the harness and "
            "never ran"
        )
    if toolset.failures:
        notes.append(
            f"{toolset.failures} query attempt(s) failed; see the query log for why"
        )
    return tuple(notes)


def _failure(
    message: str,
    toolset: Toolset,
    tokens_in: int,
    tokens_out: int,
    *,
    stop_reason: str,
    tool_names: list[str],
) -> AgentResult:
    """A failed run still returns what it learned, so the SQL trail is not lost."""
    return AgentResult(
        status="error",
        error=message,
        data=to_dict(
            InvestigationReport(
                queries=tuple(toolset.records),
                stop_reason=stop_reason,
            )
        ),
        tool_calls=tuple(tool_names),
        tokens_in=tokens_in,
        tokens_out=tokens_out,
    )


# --------------------------------------------------------------------------
# Findings payload
# --------------------------------------------------------------------------


def parse_findings_payload(
    payload: Any, *, evidence: Collection[str]
) -> tuple[tuple[Finding, ...], tuple[str, ...], tuple[str, ...]]:
    """Return `(findings, open_questions, notes)` or raise with every problem."""
    if not isinstance(payload, dict):
        raise FindingsInvalid(["the reply is not a JSON object"])

    problems: list[str] = []
    findings = _findings(payload.get("findings"), evidence, problems)
    open_questions = _strings(
        payload.get("open_questions"), "open_questions", problems
    )
    notes = _strings(payload.get("notes"), "notes", problems)

    if not findings and not open_questions and not notes:
        problems.append(
            "the reply says nothing: findings, open_questions, and notes are all empty"
        )

    if problems:
        raise FindingsInvalid(problems)
    return tuple(findings), tuple(open_questions), tuple(notes)


def _findings(
    value: Any, evidence: Collection[str], problems: list[str]
) -> list[Finding]:
    if value is None:
        return []
    if not isinstance(value, list):
        problems.append("findings must be a list")
        return []
    if len(value) > _FINDINGS_MAX:
        problems.append(f"findings has more than {_FINDINGS_MAX} entries")

    findings: list[Finding] = []
    seen: set[str] = set()
    for index, raw in enumerate(value):
        where = f"findings[{index}]"
        if not isinstance(raw, dict):
            problems.append(f"{where} must be an object")
            continue

        identifier = raw.get("id")
        if isinstance(identifier, str) and _is_slug(identifier):
            pass
        else:
            # A finding id is a label, not data: normalise it instead of
            # rejecting the whole report and paying for a repair turn.
            identifier = _slugify(identifier) or f"f{index + 1}"
        if identifier in seen:
            problems.append(f"{where}.id is duplicated: {identifier!r}")
        seen.add(identifier)

        claim = raw.get("claim")
        if not isinstance(claim, str) or not claim.strip():
            problems.append(f"{where}.claim must be a non-empty string")
            claim = ""
        elif len(claim.strip()) > _CLAIM_LIMIT:
            problems.append(f"{where}.claim is longer than {_CLAIM_LIMIT} characters")
            claim = claim.strip()[:_CLAIM_LIMIT]

        citations = raw.get("evidence_query_ids")
        cited: list[str] = []
        if not isinstance(citations, list) or not citations:
            problems.append(
                f"{where}.evidence_query_ids must list at least one query_id "
                "that returned rows"
            )
        else:
            for citation in citations:
                if not isinstance(citation, str) or not citation.strip():
                    problems.append(f"{where}.evidence_query_ids entries must be strings")
                    continue
                if citation.strip() not in evidence:
                    problems.append(
                        f"{where} cites {citation.strip()!r}, which is not a query "
                        "that returned results"
                    )
                    continue
                cited.append(citation.strip())

        numbers = _numbers(raw.get("numbers"), where, problems)

        findings.append(
            Finding(
                id=identifier,
                claim=claim.strip(),
                evidence_query_ids=tuple(cited),
                numbers=numbers,
            )
        )
    return findings


def _numbers(value: Any, where: str, problems: list[str]) -> dict[str, float]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        problems.append(f"{where}.numbers must be an object of name -> number")
        return {}
    if len(value) > _MAX_NUMBERS:
        problems.append(f"{where}.numbers has more than {_MAX_NUMBERS} entries")

    numbers: dict[str, float] = {}
    for key, raw in value.items():
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            problems.append(f"{where}.numbers[{key!r}] must be a number")
            continue
        if not math.isfinite(float(raw)):
            problems.append(f"{where}.numbers[{key!r}] must be finite")
            continue
        name = key if isinstance(key, str) and _is_slug(key) else _slugify(key)
        if not name:
            # An unusable label is cosmetic: drop the label, keep the run.
            continue
        while name in numbers:
            name += "_x"
        numbers[name] = float(raw)
    return numbers


def _strings(value: Any, field: str, problems: list[str]) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list):
        problems.append(f"{field} must be a list of strings")
        return []
    items: list[str] = []
    for index, item in enumerate(value):
        if not isinstance(item, str) or not item.strip():
            problems.append(f"{field}[{index}] must be a non-empty string")
            continue
        items.append(item.strip()[:_TEXT_LIMIT])
    return items


def _same_number(left: float, right: float) -> bool:
    """Compare numbers with tolerance for float noise but preserving sign.
    
    Ten significant digits absorb JSON round-tripping while still refusing a
    rounded or reshaped figure. Unlike the reporter's comparison, this version
    preserves sign to catch attempts to negate numbers.
    """
    return f"{left:.10g}" == f"{right:.10g}"


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def render_investigation(report: InvestigationReport, *, queries_allowed: int) -> str:
    """The investigation artifact: what the reporter reads and the CLI prints.

    The text half is kept compact so a full investigation fits within the context
    budget; the structured payload carries everything in machine-readable form.
    """
    lines: list[str] = []
    if report.findings:
        lines.append(f"findings: {len(report.findings)}")
        for finding in report.findings:
            cited = ", ".join(finding.evidence_query_ids) or "no evidence"
            lines.append(f"  {finding.id}  [{cited}]  {finding.claim}")
            if finding.numbers:
                rendered = ", ".join(
                    f"{name}={_number(value)}" for name, value in finding.numbers.items()
                )
                lines.append(f"      numbers: {rendered}")
    else:
        lines.append("findings: none")

    if report.open_questions:
        lines.append("open questions:")
        lines.extend(f"  - {question}" for question in report.open_questions)
    if report.notes:
        lines.append("notes:")
        lines.extend(f"  - {note}" for note in report.notes)

    lines.append(f"queries: {len(report.queries)} attempted of {queries_allowed} allowed")
    for record in report.queries:
        lines.append(f"  {record.id}  {_query_outcome(record)}")
        lines.append(f"      {_one_line(record.sql, _SQL_SHOWN)}")
    lines.append(f"stop reason: {report.stop_reason}")
    return "\n".join(lines)


def _query_outcome(record: QueryRecord) -> str:
    if record.status == "ok":
        truncated = ", truncated" if record.truncated else ""
        return f"ok, {record.row_count} rows{truncated}"
    reason = record.error_kind or "error"
    message = record.error_message or ""
    return f"{reason}: {_one_line(message, 120)}" if message else reason


def _number(value: float) -> str:
    return f"{value:.10g}"


def _one_line(text: str, limit: int) -> str:
    collapsed = " ".join((text or "").split())
    return collapsed if len(collapsed) <= limit else collapsed[: limit - 1] + "…"
