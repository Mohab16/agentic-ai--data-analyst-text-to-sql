"""Streaming progress: the SSE endpoint and the trace-forwarding sink."""

from __future__ import annotations

import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

import app.web as web
import wire
from core.config import Settings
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


def _outcome(task_id: str = "tsk_test", status: str = "done", error: str | None = None):
    return SimpleNamespace(
        state=SimpleNamespace(task_id=task_id, status=status, error=error),
        artifacts={},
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

    def fake_answer(settings, question, on_event=None, control=None, task_id=None):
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
    def fake_answer(settings, question, on_event=None, control=None, task_id=None):
        return _outcome(task_id="tsk_x", status="error", error="boom")

    monkeypatch.setattr(wire, "answer_question", fake_answer)
    client = _client(monkeypatch)

    with client.stream("POST", "/answer/stream", json={"question": "why?"}) as res:
        assert res.status_code == 200
        frames = _frames(res)

    assert frames == [{"type": "error", "message": "boom"}]


def test_stream_reports_exception_as_error(monkeypatch):
    def fake_answer(settings, question, on_event=None, control=None, task_id=None):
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