"""FastAPI web server: HTTP transport for the agentic workflow.

Rules: L-01 (transport layer knows nothing about agents), P-01 (rendering at
the edge), 13.8 (LLM calls run in a thread, never blocking the event loop).

The API is deliberately thin: it hands the question to `wire.*`, which owns the
composition root, and returns JSON. No HTML, no UI affordances, no prompts.
"""

from __future__ import annotations

import asyncio
import json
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
from core.types import ConfigError, PlanInvalid, to_dict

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


class PlanRequest(BaseModel):
    """A business question; returns the investigation plan only."""

    question: str = Field(..., min_length=1, max_length=2000)


class InvestigateRequest(BaseModel):
    """A business question; returns plan + evidence, no answer."""

    question: str = Field(..., min_length=1, max_length=2000)


class HealthResponse(BaseModel):
    """Health check response."""

    status: str
    version: str


class AnswerResponse(BaseModel):
    """Full answer response: plan, investigation, answer, and run facts."""

    task_id: str
    question: str
    plan: dict[str, Any] | None = None
    investigation: dict[str, Any] | None = None
    answer: dict[str, Any] | None = None
    tokens_in: int
    tokens_out: int
    settings: dict[str, Any]


class PlanResponse(BaseModel):
    """Plan-only response."""

    task_id: str
    question: str
    plan: dict[str, Any]
    summary: str
    tokens_in: int
    tokens_out: int
    settings: dict[str, Any]


class InvestigateResponse(BaseModel):
    """Investigation-only response: plan + evidence."""

    task_id: str
    question: str
    plan: dict[str, Any] | None
    investigation: dict[str, Any] | None
    tokens_in: int
    tokens_out: int
    settings: dict[str, Any]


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

    return {
        "task_id": outcome.state.task_id,
        "question": question,
        "plan": to_dict(plan.data) if plan and plan.data else None,
        "investigation": (
            to_dict(investigation.data) if investigation and investigation.data else None
        ),
        "answer": to_dict(answer.data) if answer and answer.data else None,
        "tokens_in": _tokens("tokens_in"),
        "tokens_out": _tokens("tokens_out"),
        "settings": settings.public_config(),
    }


@app.post("/answer", response_model=AnswerResponse)
async def answer_question(request: QuestionRequest) -> AnswerResponse:
    """Full workflow: plan, investigate, and answer.

    The LLM generates an investigation plan, executes SQL through the guard,
    and writes a business answer. All evidence is cited.
    """
    settings = _get_settings()

    try:
        # Run the blocking call in a thread (13.8): never block the event loop
        outcome = await asyncio.to_thread(wire.answer_question, settings, request.question)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": "execution_failed", "message": str(exc)},
        ) from exc

    state = outcome.state
    if state.status != "done":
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

    def on_event(event: dict[str, Any]) -> None:
        # Called from the worker thread, so hop back onto the event loop.
        loop.call_soon_threadsafe(queue.put_nowait, {"type": "progress", **event})

    async def produce() -> None:
        try:
            outcome = await asyncio.to_thread(
                wire.answer_question, settings, request.question, on_event
            )
        except Exception as exc:  # noqa: BLE001 - surfaced to the client
            await queue.put({"type": "error", "message": str(exc)})
            return
        if outcome.state.status != "done":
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
            if not producer.done():
                producer.cancel()

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/plan", response_model=PlanResponse)
async def plan_question(request: PlanRequest) -> PlanResponse:
    """One model call: question + schema in, validated plan out.

    Returns the investigation plan without executing any SQL.
    """
    settings = _get_settings()
    loop = asyncio.get_running_loop()

    try:
        outcome = await asyncio.to_thread(wire.plan_question, settings, request.question)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": "execution_failed", "message": str(exc)},
        ) from exc

    state = outcome.state
    if state.status != "done":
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
        plan=to_dict(result.data) if result.data else {},
        summary=result.text,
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
        outcome = await asyncio.to_thread(wire.investigate_question, settings, request.question)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail={"error": "execution_failed", "message": str(exc)},
        ) from exc

    state = outcome.state
    if state.status != "done":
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
        plan=to_dict(plan.data) if plan and plan.data else None,
        investigation=to_dict(investigation.data) if investigation and investigation.data else None,
        tokens_in=_tokens("tokens_in"),
        tokens_out=_tokens("tokens_out"),
        settings=settings.public_config(),
    )
