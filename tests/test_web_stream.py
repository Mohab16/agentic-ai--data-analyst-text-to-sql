"""Streaming progress: the SSE endpoint and the trace-forwarding sink."""

from __future__ import annotations

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

import app.web as web
import wire
from core.config import Settings
from core.conversation import ConversationStore, Turn
from core.types import TraceEvent, to_dict
from wire import _ForwardingSink


def _event(step_id: str = "plan", **overrides) -> TraceEvent:
    values = {
        "task_id": "tsk_test",
        "step_id": step_id,
        "agent": "planner",
        "model": "test-model",
        "started_at": "2026-01-01T00:00:00+00:00",
        "duration_ms": 1200,
        "tokens_in": 3,
        "tokens_out": 4,
    }
    values.update(overrides)
    return TraceEvent(**values)


def _client(monkeypatch) -> TestClient:
    monkeypatch.setattr(
        web, "_get_settings", lambda: Settings.from_env({}, require_llm=False)
    )
    return TestClient(web.app)


def _outcome(
    task_id: str = "tsk_test",
    status: str = "done",
    error: str | None = None,
    clarification: str | None = None,
    artifacts: dict | None = None,
    conversation_id: str | None = None,
):
    return SimpleNamespace(
        state=SimpleNamespace(task_id=task_id, status=status, error=error),
        artifacts=artifacts if artifacts is not None else {},
        clarification=clarification,
        conversation_id=conversation_id,
    )


def _frames(response) -> list[dict]:
    frames = []
    for line in response.iter_lines():
        if line.startswith("data:"):
            frames.append(json.loads(line[len("data:") :].strip()))
    return frames


# ---------------------------------------------------------------------------
# _ForwardingSink
# ---------------------------------------------------------------------------


def test_forwarding_sink_writes_and_forwards():
    written = []
    forwarded = []

    class Store:
        def emit(self, event):
            written.append(event)

    sink = _ForwardingSink(Store(), forwarded.append)
    event = _event()

    sink.emit(event)

    assert written == [event]
    assert forwarded[0]["task_id"] == "tsk_test"
    assert forwarded[0]["step_id"] == "plan"
    assert forwarded[0]["duration_ms"] == 1200


def test_forwarding_sink_swallows_listener_errors():
    class Store:
        def emit(self, event):
            pass

    def explode(_event):
        raise RuntimeError("listener failure must not break a run")

    sink = _ForwardingSink(Store(), explode)

    sink.emit(_event())  # no exception


def test_forwarding_sink_keeps_progress_frames_lean():
    written = []
    forwarded = []

    class Store:
        def emit(self, event):
            written.append(event)

    sink = _ForwardingSink(Store(), forwarded.append)
    sink.emit(_event(artifact={"big": "payload"}))

    # The artifact is persisted, but must not bloat the progress stream.
    assert written[0].artifact == {"big": "payload"}
    assert "artifact" not in forwarded[0]


# ---------------------------------------------------------------------------
# POST /answer/stream
# ---------------------------------------------------------------------------


def test_stream_emits_progress_then_result(monkeypatch):
    steps = [
        ("plan", "planner"),
        ("investigate", "investigator"),
        ("answer", "reporter"),
    ]

    def fake_answer(
        settings,
        question,
        on_event=None,
        control=None,
        task_id=None,
        clarification=None,
        conversation_id=None,
    ):
        for step_id, agent in steps:
            on_event(to_dict(_event(step_id=step_id, agent=agent)))
        return _outcome()

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    with client.stream("POST", "/answer/stream", json={"question": "why?"}) as res:
        assert res.status_code == 200
        assert res.headers["content-type"].startswith("text/event-stream")
        frames = _frames(res)

    assert [frame["type"] for frame in frames] == [
        "progress",
        "progress",
        "progress",
        "result",
    ]
    assert [frame["step_id"] for frame in frames[:3]] == [
        "plan",
        "investigate",
        "answer",
    ]
    assert frames[0]["agent"] == "planner"
    assert frames[3]["data"]["task_id"] == "tsk_test"


def test_stream_reports_error_without_result(monkeypatch):
    def fake_answer(
        settings,
        question,
        on_event=None,
        control=None,
        task_id=None,
        clarification=None,
        conversation_id=None,
    ):
        return _outcome(task_id="tsk_x", status="error", error="boom")

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    with client.stream("POST", "/answer/stream", json={"question": "why?"}) as res:
        assert res.status_code == 200
        frames = _frames(res)

    assert frames == [{"type": "error", "message": "boom"}]


def test_stream_reports_exception_as_error(monkeypatch):
    def fake_answer(
        settings,
        question,
        on_event=None,
        control=None,
        task_id=None,
        clarification=None,
        conversation_id=None,
    ):
        raise RuntimeError("upstream exploded")

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    with client.stream("POST", "/answer/stream", json={"question": "why?"}) as res:
        assert res.status_code == 200
        frames = _frames(res)

    assert frames == [{"type": "error", "message": "upstream exploded"}]


def test_answer_payload_reports_a_cache_hit(monkeypatch):
    settings = Settings.from_env({}, require_llm=False)
    outcome = SimpleNamespace(
        state=SimpleNamespace(task_id="tsk_1", status="done", error=None),
        artifacts={},
        cached=True,
    )
    payload = web._answer_payload(outcome, "q", settings)
    assert payload["cached"] is True
    assert payload["task_id"] == "tsk_1"


# ---------------------------------------------------------------------------
# Clarification
# ---------------------------------------------------------------------------


def test_stream_returns_a_clarification_as_a_result(monkeypatch):
    def fake_answer(
        settings,
        question,
        on_event=None,
        control=None,
        task_id=None,
        clarification=None,
        conversation_id=None,
    ):
        return _outcome(
            task_id="tsk_c",
            status="needs_clarification",
            clarification="Gross revenue or net revenue?",
        )

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    with client.stream("POST", "/answer/stream", json={"question": "revenue?"}) as res:
        assert res.status_code == 200
        frames = _frames(res)

    assert frames[-1]["type"] == "result"
    assert frames[-1]["data"]["status"] == "needs_clarification"
    assert frames[-1]["data"]["clarification"] == "Gross revenue or net revenue?"


def test_stream_forwards_the_clarification_to_the_worker(monkeypatch):
    seen: dict = {}

    def fake_answer(
        settings,
        question,
        on_event=None,
        control=None,
        task_id=None,
        clarification=None,
        conversation_id=None,
    ):
        seen["clarification"] = clarification
        return _outcome()

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    with client.stream(
        "POST", "/answer/stream", json={"question": "revenue?", "clarification": "net"}
    ) as res:
        list(_frames(res))

    assert seen["clarification"] == "net"


def test_blocking_answer_returns_a_clarification(monkeypatch):
    def fake_answer(
        settings,
        question,
        on_event=None,
        control=None,
        task_id=None,
        clarification=None,
        conversation_id=None,
    ):
        return _outcome(
            task_id="tsk_c",
            status="needs_clarification",
            clarification="Gross revenue or net revenue?",
        )

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    res = client.post("/answer", json={"question": "revenue?"})
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "needs_clarification"
    assert body["clarification"] == "Gross revenue or net revenue?"


def test_answer_payload_still_reports_a_done_status(monkeypatch):
    settings = Settings.from_env({}, require_llm=False)
    payload = web._answer_payload(_outcome(), "q", settings)
    assert payload["status"] == "done"
    assert payload["clarification"] is None


# ---------------------------------------------------------------------------
# Multi-turn conversation
# ---------------------------------------------------------------------------


def test_stream_returns_a_generated_conversation_id(monkeypatch):
    seen: dict = {}

    def fake_answer(
        settings,
        question,
        on_event=None,
        control=None,
        task_id=None,
        clarification=None,
        conversation_id=None,
    ):
        seen["id"] = conversation_id
        return _outcome(conversation_id=conversation_id)

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    with client.stream("POST", "/answer/stream", json={"question": "orders?"}) as res:
        frames = _frames(res)

    assert seen["id"] and seen["id"].startswith("conv_")
    assert frames[-1]["data"]["conversation_id"] == seen["id"]


def test_stream_continues_a_client_conversation(monkeypatch):
    seen: dict = {}

    def fake_answer(
        settings,
        question,
        on_event=None,
        control=None,
        task_id=None,
        clarification=None,
        conversation_id=None,
    ):
        seen["id"] = conversation_id
        return _outcome(conversation_id=conversation_id)

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    with client.stream(
        "POST", "/answer/stream", json={"question": "and in October?", "conversation_id": "conv_abc"}
    ) as res:
        frames = _frames(res)

    assert seen["id"] == "conv_abc"
    assert frames[-1]["data"]["conversation_id"] == "conv_abc"


def test_an_unsafe_conversation_id_is_replaced(monkeypatch):
    seen: dict = {}

    def fake_answer(
        settings,
        question,
        on_event=None,
        control=None,
        task_id=None,
        clarification=None,
        conversation_id=None,
    ):
        seen["id"] = conversation_id
        return _outcome(conversation_id=conversation_id)

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    with client.stream(
        "POST", "/answer/stream", json={"question": "x", "conversation_id": "../escape"}
    ) as res:
        _frames(res)

    assert seen["id"] != "../escape"
    assert seen["id"].startswith("conv_")


def test_blocking_answer_returns_the_conversation_id(monkeypatch):
    def fake_answer(
        settings,
        question,
        on_event=None,
        control=None,
        task_id=None,
        clarification=None,
        conversation_id=None,
    ):
        return _outcome(conversation_id=conversation_id)

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    body = client.post("/answer", json={"question": "orders?"}).json()
    assert body["conversation_id"].startswith("conv_")


# ---------------------------------------------------------------------------
# Stored conversations
# ---------------------------------------------------------------------------


def _client_with_trace_dir(monkeypatch, tmp_path) -> TestClient:
    settings = Settings.from_env(
        {"TRACE_DIR": str(tmp_path / "traces")}, require_llm=False
    )
    monkeypatch.setattr(web, "_get_settings", lambda: settings)
    return TestClient(web.app), settings


def test_listing_conversations(monkeypatch, tmp_path):
    client, settings = _client_with_trace_dir(monkeypatch, tmp_path)
    store = ConversationStore.from_settings(settings)
    store.append(
        "conv_x",
        Turn(question="How many orders?", headline="274", answer="274 orders."),
    )

    body = client.get("/conversations").json()
    assert [item["conversation_id"] for item in body] == ["conv_x"]
    assert body[0]["turns"] == 1
    assert body[0]["last_question"] == "How many orders?"
    assert body[0]["last_headline"] == "274"


def test_fetching_one_conversation(monkeypatch, tmp_path):
    client, settings = _client_with_trace_dir(monkeypatch, tmp_path)
    store = ConversationStore.from_settings(settings)
    store.append(
        "conv_x",
        Turn(
            question="How many orders?",
            metric="order_count",
            timeframe="2026-11-01 .. 2026-11-30 (none)",
            headline="274 orders",
            answer="274 orders in November.",
            confidence="high",
            findings=("274 orders were placed.",),
            task_id="tsk_v",
        ),
    )

    body = client.get("/conversations/conv_x").json()
    assert body["conversation_id"] == "conv_x"
    turn = body["turns"][0]
    assert turn["question"] == "How many orders?"
    assert turn["answer"] == "274 orders in November."
    assert turn["confidence"] == "high"
    assert turn["findings"] == ["274 orders were placed."]
    assert turn["task_id"] == "tsk_v"


def test_an_unknown_conversation_is_404(monkeypatch, tmp_path):
    client, _settings = _client_with_trace_dir(monkeypatch, tmp_path)
    assert client.get("/conversations/conv_missing").status_code == 404


def test_an_invalid_conversation_id_is_400(monkeypatch, tmp_path):
    client, _settings = _client_with_trace_dir(monkeypatch, tmp_path)
    assert client.get("/conversations/bad.id").status_code == 400


# ---------------------------------------------------------------------------
# Cancellation
# ---------------------------------------------------------------------------


def test_cancelling_an_unknown_run_is_harmless(monkeypatch):
    client = _client(monkeypatch)
    res = client.post("/runs/does-not-exist/cancel")
    assert res.status_code == 200
    assert res.json()["status"] == "not_running"


def test_cancelling_a_registered_run_sets_the_token(monkeypatch):
    from core.control import RunControl

    control = RunControl()
    monkeypatch.setattr(web, "_record_cancel", lambda *_args, **_kwargs: None)
    web._RUNS["run-cancel-test"] = (control, "tsk_test")
    try:
        client = _client(monkeypatch)
        res = client.post("/runs/run-cancel-test/cancel")
        assert res.status_code == 200
        assert res.json()["status"] == "cancelling"
        assert control.is_set() is True
    finally:
        web._RUNS.pop("run-cancel-test", None)


def test_a_cancel_marker_is_written_once(tmp_path):
    from core.trace import TraceStore

    settings = Settings.from_env(
        {"TRACE_DIR": str(tmp_path / "traces"), "ANSWER_CACHE": "0"},
        require_llm=False,
    )
    web._record_cancel("tsk_cancel", settings)
    web._record_cancel("tsk_cancel", settings)

    events = TraceStore(settings.trace_dir).read("tsk_cancel")
    assert len(events) == 1
    assert events[0]["step_id"] == "cancel"
    assert events[0]["error"] == "cancelled: stopped by the user"