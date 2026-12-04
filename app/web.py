"""FastAPI web server: HTTP transport for the agentic workflow.

Rules: L-01 (transport layer knows nothing about agents), P-01 (rendering at
the edge), 13.8 (LLM calls run in a thread, never blocking the event loop).

The API is deliberately thin: it hands the question to `wire.*`, which owns the
composition root, and returns JSON. No HTML, no UI affordances, no prompts.
"""

from __future__ import annotations

import asyncio
import json
import time
from datetime import UTC, datetime
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# Load .env automatically for the FastAPI process (same as the CLI)
from dotenv import load_dotenv

load_dotenv()

import wire
import app.trace_utils as trace_utils
from core.config import Settings
from core.control import RunControl
from core.conversation import (
    ConversationStore,
    is_valid_conversation_id,
    new_conversation_id,
)
from core.trace import TraceStore
from core.types import ConfigError, PlanInvalid, TraceEvent, new_task_id, to_dict

app = FastAPI(
    title="AI Data Analyst",
    description="Agentic text-to-SQL analyst: the LLM investigates a database through validated SQL.",
    version="0.1.0",
)

# Mount the static files directory for the viewer
# Assuming a 'ui' directory exists or we will create it
import os
ui_dir = os.path.join(os.path.dirname(__file__), "ui")
os.makedirs(ui_dir, exist_ok=True)
app.mount("/ui", StaticFiles(directory=ui_dir, html=True), name="ui")


@app.middleware("http")
async def revalidate_ui_assets(request, call_next):
    """Force browsers to revalidate the UI bundle instead of serving stale JS.

    The frontend is versioned with ``?v=`` query strings, but those were not
    bumped for every module across the refactor. ``no-cache`` keeps caching
    correct: unchanged files still answer 304, changed files are re-fetched.
    """
    response = await call_next(request)
    if request.url.path.startswith("/ui/"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/ui/")


class QuestionRequest(BaseModel):
    """A business question to investigate."""

    question: str = Field(..., min_length=1, max_length=2000)
    # Optional client-chosen id, so an in-flight run can be cancelled.
    run_id: str | None = Field(default=None, max_length=64)
    # The user's answer to a previous clarifying question. When present the
    # planner sees it appended to the question, so the reading is unambiguous.
    clarification: str | None = Field(default=None, max_length=500)
    # Continue a multi-turn conversation. Omitted starts a new one.
    conversation_id: str | None = Field(default=None, max_length=64)


class PlanRequest(BaseModel):
    """A business question; returns the investigation plan only."""

    question: str = Field(..., min_length=1, max_length=2000)
    clarification: str | None = Field(default=None, max_length=500)
    conversation_id: str | None = Field(default=None, max_length=64)


class InvestigateRequest(BaseModel):
    """A business question; returns plan + evidence, no answer."""

    question: str = Field(..., min_length=1, max_length=2000)
    clarification: str | None = Field(default=None, max_length=500)
    conversation_id: str | None = Field(default=None, max_length=64)


class HealthResponse(BaseModel):
    """Health check response."""

    status: str
    version: str


class ConversationSummaryResponse(BaseModel):
    """One stored conversation, without its turn bodies."""

    conversation_id: str
    updated_at: str
    turns: int
    last_question: str
    last_headline: str


class ConversationTurnResponse(BaseModel):
    """One stored turn: enough to re-display an earlier answer."""

    question: str
    metric: str
    timeframe: str
    headline: str
    answer: str
    confidence: str
    findings: list[str]
    task_id: str
    at: str


class ConversationResponse(BaseModel):
    """A stored conversation and its turns, oldest first."""

    conversation_id: str
    turns: list[ConversationTurnResponse]


class AnswerResponse(BaseModel):
    """Full answer response: plan, investigation, answer, and run facts."""

    task_id: str
    question: str
    status: str = "done"
    # The thread this answer belongs to; send it back to make a follow-up.
    conversation_id: str | None = None
    plan: dict[str, Any] | None = None
    investigation: dict[str, Any] | None = None
    answer: dict[str, Any] | None = None
    # Set when status is "needs_clarification": one question for the user.
    clarification: str | None = None
    tokens_in: int
    tokens_out: int
    settings: dict[str, Any]
    cached: bool = False


class PlanResponse(BaseModel):
    """Plan-only response."""

    task_id: str
    question: str
    status: str = "done"
    conversation_id: str | None = None
    plan: dict[str, Any]
    summary: str
    clarification: str | None = None
    tokens_in: int
    tokens_out: int
    settings: dict[str, Any]


class InvestigateResponse(BaseModel):
    """Investigation-only response: plan + evidence."""

    task_id: str
    question: str
    status: str = "done"
    conversation_id: str | None = None
    plan: dict[str, Any] | None
    investigation: dict[str, Any] | None
    clarification: str | None = None
    tokens_in: int
    tokens_out: int
    settings: dict[str, Any]


def _conversation_id(value: str | None) -> str:
    """A client id when it is path-safe, otherwise a fresh server one."""
    return value if is_valid_conversation_id(value) else new_conversation_id()


def _get_settings() -> Settings:
    """Build settings for this request. Raises HTTPException on config error."""
    try:
        return Settings.from_env(require_llm=True)
    except ConfigError as exc:
        raise HTTPException(
            status_code=500,
            detail={
                "error": "configuration_error",
                "problems": list(exc.problems),
            },
        ) from None


# In-flight runs by client-chosen id: (control, task_id). Only touched from the
# event loop: routes register and cancel, and the worker's completion removes it.
_RUNS: dict[str, tuple[RunControl, str]] = {}


def _register_run(
    run_id: str | None, settings: Settings
) -> tuple[RunControl, str] | None:
    if not run_id:
        return None
    control = RunControl(deadline=time.monotonic() + settings.wall_clock_s)
    task_id = new_task_id()
    _RUNS[run_id] = (control, task_id)
    return control, task_id


def _unregister_run(run_id: str | None) -> None:
    if run_id:
        _RUNS.pop(run_id, None)


def _record_cancel(task_id: str, settings: Settings) -> None:
    """Append a cancellation marker so the trace shows the stop immediately.

    A cooperative cancel cannot interrupt an in-flight model call, so the step's
    own event lands only when that call returns. The marker closes that window:
    opening the trace right after pressing Stop already shows why it stopped.
    """
    if not task_id:
        return
    try:
        store = TraceStore.from_settings(settings)
        for event in store.read(task_id):
            if event.get("step_id") == "cancel":
                return
        store.emit(
            TraceEvent(
                task_id=task_id,
                step_id="cancel",
                agent="system",
                model=settings.llm_model,
                started_at=datetime.now(UTC).isoformat(timespec="seconds"),
                duration_ms=0,
                outcome="error",
                error="cancelled: stopped by the user",
            )
        )
    except Exception:  # noqa: BLE001 - a trace failure must not block a cancel
        pass


@app.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """Health check: returns status and version."""
    return HealthResponse(status="ok", version="0.1.0")


@app.get("/traces")
async def list_traces():
    """List all available traces."""
    settings = _get_settings()
    return trace_utils.get_all_traces(settings.trace_dir)


@app.get("/traces/{task_id}")
async def get_trace(task_id: str):
    """Get content of a specific trace."""
    settings = _get_settings()
    content = trace_utils.get_trace_content(settings.trace_dir, task_id)
    if not content:
        raise HTTPException(status_code=404, detail="Trace not found")
    return content


@app.get("/conversations", response_model=list[ConversationSummaryResponse])
async def list_conversations() -> list[ConversationSummaryResponse]:
    """List stored multi-turn conversations, most recently updated first."""
    settings = _get_settings()
    store = ConversationStore.from_settings(settings)
    return [
        ConversationSummaryResponse(
            conversation_id=item.id,
            updated_at=item.updated_at,
            turns=item.turns,
            last_question=item.last_question,
            last_headline=item.last_headline,
        )
        for item in store.list()
    ]


@app.get("/conversations/{conversation_id}", response_model=ConversationResponse)
async def get_conversation(conversation_id: str) -> ConversationResponse:
    """One stored conversation: the turns a history view can restore."""
    settings = _get_settings()
    if not is_valid_conversation_id(conversation_id):
        raise HTTPException(status_code=400, detail="invalid conversation id")
    store = ConversationStore.from_settings(settings)
    if not store.exists(conversation_id):
        raise HTTPException(status_code=404, detail="Conversation not found")
    conversation = store.load(conversation_id)
    return ConversationResponse(
        conversation_id=conversation.id,
        turns=[
            ConversationTurnResponse(
                question=turn.question,
                metric=turn.metric,
                timeframe=turn.timeframe,
                headline=turn.headline,
                answer=turn.answer,
                confidence=turn.confidence,
                findings=list(turn.findings),
                task_id=turn.task_id,
                at=turn.at,
            )
            for turn in conversation.turns
        ],
    )


def _answer_payload(outcome: Any, question: str, settings: Settings) -> dict[str, Any]:
    """Shape a run outcome into the AnswerResponse body (shared by both routes)."""
    plan = outcome.artifacts.get("plan")
    investigation = outcome.artifacts.get("investigate")
    answer = outcome.artifacts.get("answer")

    def _tokens(field: str) -> int:
        return sum(
            getattr(result, field, 0)
            for result in [plan, investigation, answer]
            if result is not None
        )

    status = outcome.state.status
    return {
        "task_id": outcome.state.task_id,
        "question": question,
        "status": status,
        "conversation_id": getattr(outcome, "conversation_id", None),
        "plan": to_dict(plan.data) if plan and plan.data else None,
        "investigation": (
            to_dict(investigation.data) if investigation and investigation.data else None
        ),
        "answer": to_dict(answer.data) if answer and answer.data else None,
        "clarification": getattr(outcome, "clarification", None),
        "tokens_in": _tokens("tokens_in"),
        "tokens_out": _tokens("tokens_out"),
        "settings": settings.public_config(),
        "cached": bool(getattr(outcome, "cached", False)),
    }


@app.post("/answer", response_model=AnswerResponse)
async def answer_question(request: QuestionRequest) -> AnswerResponse:
    """Full workflow: plan, investigate, and answer.

    The LLM generates an investigation plan, executes SQL through the guard,
    and writes a business answer. All evidence is cited.
    """
    settings = _get_settings()
    entry = _register_run(request.run_id, settings)
    control, task_id = entry if entry is not None else (None, None)
    conversation_id = _conversation_id(request.conversation_id)

    try:
        # Run the blocking call in a thread (13.8): never block the event loop
        outcome = await asyncio.to_thread(
            wire.answer_question,
            settings,
            request.question,
            None,
            control=control,
            task_id=task_id,
            clarification=request.clarification,
            conversation_id=conversation_id,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": "execution_failed", "message": str(exc)},
        ) from exc
    finally:
        _unregister_run(request.run_id)

    state = outcome.state
    # A clarification request is a successful plan step, not a failure: the
    # client gets the question back and re-submits with an answer.
    if state.status not in ("done", "needs_clarification"):
        raise HTTPException(
            status_code=500,
            detail={
                "error": "run_failed",
                "status": state.status,
                "error_message": state.error,
            },
        )

    return AnswerResponse(**_answer_payload(outcome, request.question, settings))


def _sse(item: dict[str, Any]) -> str:
    """One Server-Sent Events frame carrying a JSON object."""
    return f"data: {json.dumps(item, ensure_ascii=False)}\n\n"


@app.post("/answer/stream")
async def answer_question_stream(request: QuestionRequest) -> StreamingResponse:
    """Same workflow as `/answer`, but streamed.

    Emits one ``progress`` frame per completed step (the fields the trace
    records: step id, agent, duration, tokens, outcome), then a final ``result``
    frame with the full answer, or an ``error`` frame. The UI uses these to make
    the stepper track the run instead of guessing.
    """
    settings = _get_settings()
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    entry = _register_run(request.run_id, settings)
    control, task_id = entry if entry is not None else (None, None)
    conversation_id = _conversation_id(request.conversation_id)

    def on_event(event: dict[str, Any]) -> None:
        # Called from the worker thread, so hop back onto the event loop.
        loop.call_soon_threadsafe(queue.put_nowait, {"type": "progress", **event})

    async def produce() -> None:
        try:
            outcome = await asyncio.to_thread(
                wire.answer_question,
                settings,
                request.question,
                on_event,
                control=control,
                task_id=task_id,
                clarification=request.clarification,
                conversation_id=conversation_id,
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the client
            await queue.put({"type": "error", "message": str(exc)})
            return
        finally:
            _unregister_run(request.run_id)
        if outcome.state.status not in ("done", "needs_clarification"):
            await queue.put(
                {"type": "error", "message": outcome.state.error or outcome.state.status}
            )
            return
        await queue.put(
            {"type": "result", "data": _answer_payload(outcome, request.question, settings)}
        )

    producer = asyncio.create_task(produce())

    async def stream():
        try:
            while True:
                item = await queue.get()
                yield _sse(item)
                if item["type"] in ("result", "error"):
                    break
        finally:
            # Client disconnected or we finished: stop waiting on the producer.
            # A disconnect also cancels the run so the worker stops at its next
            # safe boundary instead of burning tokens for nobody.
            if not producer.done():
                if control is not None:
                    control.cancel()
                    _record_cancel(task_id, settings)
                producer.cancel()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str) -> dict[str, str]:
    """Ask an in-flight run to stop at its next safe boundary.

    Cancellation is cooperative: the worker checks the token before and after
    each model call, so it stops without leaving a blocking thread orphaned. A
    client disconnect cancels the same token automatically.
    """
    control_entry = _RUNS.get(run_id)
    if control_entry is None:
        return {"status": "not_running"}
    control, task_id = control_entry
    control.cancel()
    _record_cancel(task_id, _get_settings())
    return {"status": "cancelling"}


@app.post("/plan", response_model=PlanResponse)
async def plan_question(request: PlanRequest) -> PlanResponse:
    """One model call: question + schema in, validated plan out.

    Returns the investigation plan without executing any SQL.
    """
    settings = _get_settings()
    loop = asyncio.get_running_loop()

    try:
        outcome = await asyncio.to_thread(
            wire.plan_question,
            settings,
            request.question,
            clarification=request.clarification,
            conversation_id=request.conversation_id,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": "execution_failed", "message": str(exc)},
        ) from exc

    state = outcome.state
    if state.status not in ("done", "needs_clarification"):
        raise HTTPException(
            status_code=500,
            detail={
                "error": "run_failed",
                "status": state.status,
                "error_message": state.error,
            },
        )

    result = outcome.artifacts["plan"]
    return PlanResponse(
        task_id=state.task_id,
        question=request.question,
        status=state.status,
        conversation_id=getattr(outcome, "conversation_id", None),
        plan=to_dict(result.data) if result.data else {},
        summary=result.text,
        clarification=getattr(outcome, "clarification", None),
        tokens_in=result.tokens_in,
        tokens_out=result.tokens_out,
        settings=settings.public_config(),
    )


@app.post("/investigate", response_model=InvestigateResponse)
async def investigate_question(request: InvestigateRequest) -> InvestigateResponse:
    """Plan, then investigate. Returns evidence without the answer.

    Executes SQL through the guard and returns the evidence trail.
    """
    settings = _get_settings()
    loop = asyncio.get_running_loop()

    try:
        outcome = await asyncio.to_thread(
            wire.investigate_question,
            settings,
            request.question,
            clarification=request.clarification,
            conversation_id=request.conversation_id,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": "execution_failed", "message": str(exc)},
        ) from exc

    state = outcome.state
    if state.status not in ("done", "needs_clarification"):
        raise HTTPException(
            status_code=500,
            detail={
                "error": "run_failed",
                "status": state.status,
                "error_message": state.error,
            },
        )

    plan = outcome.artifacts.get("plan")
    investigation = outcome.artifacts.get("investigate")

    def _tokens(field: str) -> int:
        return sum(
            getattr(result, field, 0)
            for result in [plan, investigation]
            if result is not None
        )

    return InvestigateResponse(
        task_id=state.task_id,
        question=request.question,
        status=state.status,
        conversation_id=getattr(outcome, "conversation_id", None),
        plan=to_dict(plan.data) if plan and plan.data else None,
        investigation=to_dict(investigation.data) if investigation and investigation.data else None,
        clarification=getattr(outcome, "clarification", None),
        tokens_in=_tokens("tokens_in"),
        tokens_out=_tokens("tokens_out"),
        settings=settings.public_config(),
    )
