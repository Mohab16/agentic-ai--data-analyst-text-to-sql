"""Composition root.

The one module that knows concrete implementations: it builds the database, the
model client, and the agent dispatch map, so `app/main.py` and `core/` never
import `db/`, `tools/`, `agents/`, or `llm/` directly (L-01). It contains no
logic of its own: every function here is a decision about which concrete object
to construct, in one place.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from agents.investigator import make_investigator
from agents.planner import make_planner
from agents.reporter import make_reporter
from core.cache import AnswerCache, cache_key
from core.config import Settings
from core.control import RunControl
from core.orchestrator import AgentFn, RunOutcome, build_plan, execute, select_steps
from core.trace import TraceSink, TraceStore
from core.types import AgentResult, ToolError, new_task_id, to_dict
from db.base import Database, QueryResult
from db.factory import build_database
from llm.base import LLMClient
from llm.gated import GatedClient
from llm.openai_client import OpenAICompatibleClient
from llm.structured_client import StructuredToolClient
from tools.registry import build_toolset
from tools.schema import make_inspect_schema_tool, render_schema_digest
from tools.sql import (
    make_error_details_tool,
    make_execute_sql_tool,
    render_query_result,
)


def open_database(settings: Settings) -> Database:
    """Build the configured backend. Raises `BackendUnavailable` if it cannot serve."""
    return build_database(settings)


def schema_artifact(database: Database, settings: Settings) -> AgentResult:
    """The `schema` root artifact: a bounded digest of every table."""
    text, _truncated = render_schema_digest(database.schema(), settings.context_budget)
    return AgentResult(status="ok", text=text)


def inspect_table(database: Database, table: str) -> str | ToolError:
    """One table in full detail, through the same code path the model will use."""
    return make_inspect_schema_tool(database)(table)


def execute_sql(
    database: Database, settings: Settings, sql: str
) -> QueryResult | ToolError:
    """Run one query through the guard and the executor, as the model would."""
    return make_execute_sql_tool(database, settings)(sql)


def query_error_details(database: Database, error_id: str) -> str | ToolError:
    """Full details for a failed query, as the model would ask for them."""
    return make_error_details_tool(database)(error_id)


def render_result(result: QueryResult) -> str:
    """Text form of a result, for the CLI."""
    return render_query_result(result)


def build_llm(settings: Settings) -> LLMClient:
    """The model client for one run: it owns attempts, so they can be traced."""
    return OpenAICompatibleClient(settings)


def build_agents(
    settings: Settings,
    database: Database,
    control: RunControl | None = None,
) -> dict[str, AgentFn]:
    """Every agent the workflow declares: planner, investigator, reporter.

    One client and one toolset per run: the toolset holds the query budget and the
    evidence records, so it must not outlive or be shared across runs.

    A model that cannot call tools natively still has to run the investigator's
    loop, so the client is wrapped in `StructuredToolClient` when
    `llm_supports_tool_calling` is false. The planner and reporter never send
    tools, so the adapter is transparent for them.

    When a `control` is given, the client is gated so a cancelled or timed-out
    run stops at the next model call.
    """
    client: LLMClient = build_llm(settings)
    if control is not None:
        client = GatedClient(client, control)
    if not settings.llm_supports_tool_calling:
        client = StructuredToolClient(client)
    toolset = build_toolset(database, settings)
    return {
        "planner": make_planner(client),
        "investigator": make_investigator(client, toolset),
        "reporter": make_reporter(client),
    }


class _ForwardingSink:
    """Wraps a trace store so each step event is also handed to a listener.

    The orchestrator emits one event per step; forwarding them is what lets the
    web layer report real progress instead of guessing. A listener that raises
    must never break a run, so its failures are swallowed.
    """

    def __init__(
        self,
        store: TraceSink,
        on_event: Callable[[dict], None] | None = None,
        recorded: list[dict] | None = None,
    ) -> None:
        self._store = store
        self._on_event = on_event
        self._recorded = recorded

    def emit(self, event) -> None:  # noqa: ANN001 - TraceEvent from core.types
        self._store.emit(event)
        try:
            payload = to_dict(event)
            # Progress frames stay small: the artifact is persisted on disk and
            # the final result frame already carries the answer payload.
            payload.pop("artifact", None)
            if self._recorded is not None:
                self._recorded.append(payload)
            if self._on_event is not None:
                self._on_event(payload)
        except Exception:  # noqa: BLE001 - a listener must never break the run
            pass


def _run(
    settings: Settings,
    question: str,
    step_ids: tuple[str, ...],
    on_event: Callable[[dict], None] | None = None,
    control: RunControl | None = None,
    task_id: str | None = None,
) -> RunOutcome:
    """Run the named steps of the fixed workflow, on one task and one trace.

    A finished run is cached under a key that covers the question, the schema,
    the model, and the data anchor. A hit replays the stored step events (so the
    UI still sees progress) and never calls the model.

    `control` lets a caller cancel the run or enforce a deadline mid-step. When
    omitted (the CLI), one is created from `WALL_CLOCK_S`, so every run is
    bounded even without a UI. `task_id` lets a transport know the id up front,
    so it can record a cancellation before the first step finishes.
    """
    if control is None:
        control = RunControl(deadline=time.monotonic() + settings.wall_clock_s)
    run_id = task_id or new_task_id()
    database = open_database(settings)
    try:
        artifacts = {
            "question": AgentResult(status="ok", text=question),
            "schema": schema_artifact(database, settings),
        }

        cache = AnswerCache.from_settings(settings) if settings.answer_cache else None
        key: str | None = None
        if cache is not None:
            key = cache_key(settings, question, step_ids, artifacts["schema"].text)
            hit = cache.load(key)
            if hit is not None:
                outcome = hit.to_outcome()
                outcome.artifacts["question"] = artifacts["question"]
                outcome.artifacts["schema"] = artifacts["schema"]
                if on_event is not None:
                    for event in hit.events:
                        try:
                            on_event({**event, "cached": True})
                        except Exception:  # noqa: BLE001 - listener boundary
                            break
                return outcome

        plan = select_steps(
            build_plan(run_id, max_steps=settings.max_steps), step_ids
        )
        store = TraceStore.from_settings(settings)
        recorded: list[dict] = []
        sink: TraceSink = _ForwardingSink(store, on_event, recorded)
        outcome = execute(
            plan,
            build_agents(settings, database, control),
            settings,
            sink,
            artifacts,
            control=control,
        )
        if cache is not None and key is not None and outcome.state.status == "done":
            cache.store(key, question, outcome, recorded)
        return outcome
    finally:
        # A postgres connection is opened per run and must not outlive it.
        # The mock adapter has no close() unless it opts in, hence getattr.
        close = getattr(database, "close", None)
        if callable(close):
            close()


def plan_question(settings: Settings, question: str) -> RunOutcome:
    """Run the workflow's first step for real: question + schema in, plan out.

    Going through `execute` rather than calling the agent directly keeps the
    trace, the context budget, and the wall-clock check on the same path a full
    run uses.
    """
    return _run(settings, question, ("plan",))


def investigate_question(settings: Settings, question: str) -> RunOutcome:
    """Plan, then investigate. The evidence, without the answer around it."""
    return _run(settings, question, ("plan", "investigate"))


def answer_question(
    settings: Settings,
    question: str,
    on_event: Callable[[dict], None] | None = None,
    control: RunControl | None = None,
    task_id: str | None = None,
) -> RunOutcome:
    """The whole workflow: plan, investigate, report.

    When ``on_event`` is given it receives one dict per completed step (the same
    fields the trace records), which is how the streaming endpoint reports real
    progress. ``control`` lets the transport cancel the run or enforce a
    deadline; the CLI omits it and gets one derived from `WALL_CLOCK_S`.
    ``task_id`` lets the transport know the id before the run ends.
    """
    return _run(
        settings,
        question,
        ("plan", "investigate", "answer"),
        on_event=on_event,
        control=control,
        task_id=task_id,
    )
