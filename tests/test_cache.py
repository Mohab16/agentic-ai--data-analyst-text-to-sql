"""The answer cache: keying, round-trip, expiry, redaction, and run reuse."""

from __future__ import annotations

import json
from dataclasses import replace

from core.cache import _CACHE_VERSION, AnswerCache, cache_key
from core.config import Settings
from core.orchestrator import RunOutcome
from core.trace import Redactor
from core.types import AgentResult, TaskState, TraceEvent


def outcome(task_id: str = "tsk_1") -> RunOutcome:
    return RunOutcome(
        state=TaskState(task_id=task_id, status="done", steps_completed=3),
        artifacts={
            "question": AgentResult(status="ok", text="q"),
            "schema": AgentResult(status="ok", text="s"),
            "plan": AgentResult(
                status="ok",
                text="plan-text",
                data={"metric_definition": "revenue"},
                tokens_in=10,
                tokens_out=5,
            ),
            "investigate": AgentResult(
                status="ok",
                text="inv-text",
                data={"findings": []},
                tokens_in=20,
                tokens_out=10,
            ),
            "answer": AgentResult(
                status="ok",
                text="ans-text",
                data={"headline": "h"},
                tokens_in=30,
                tokens_out=15,
            ),
        },
    )


# ---------------------------------------------------------------------------
# Key
# ---------------------------------------------------------------------------


def test_the_key_ignores_whitespace_but_not_the_question(
    settings: Settings,
) -> None:
    base = cache_key(settings, "Why did it fall?", ("plan",), "schema")
    assert base == cache_key(settings, "  why   did it fall? ", ("plan",), "schema")
    assert base != cache_key(settings, "Why did it rise?", ("plan",), "schema")


def test_the_key_covers_schema_model_and_step_set(settings: Settings) -> None:
    base = cache_key(settings, "q", ("plan",), "schema")
    assert base != cache_key(settings, "q", ("plan",), "other-schema")
    assert base != cache_key(settings, "q", ("plan", "investigate"), "schema")
    assert base != cache_key(replace(settings, llm_model="other"), "q", ("plan",), "schema")


def test_the_key_covers_the_metrics_catalog(settings: Settings) -> None:
    base = cache_key(settings, "q", ("plan",), "schema", "metrics-a")
    assert base != cache_key(settings, "q", ("plan",), "schema", "metrics-b")


def test_the_key_covers_the_conversation_history(settings: Settings) -> None:
    base = cache_key(settings, "q", ("plan",), "schema", "metrics", "history-a")
    assert base != cache_key(settings, "q", ("plan",), "schema", "metrics", "history-b")


# ---------------------------------------------------------------------------
# Round-trip and expiry
# ---------------------------------------------------------------------------


def test_store_and_load_roundtrip(tmp_path) -> None:
    cache = AnswerCache(tmp_path / "cache", ttl_s=60)
    events = [{"step_id": "plan", "agent": "planner"}]
    cache.store("k1", "why?", outcome(), events)

    hit = cache.load("k1")
    assert hit is not None
    assert hit.task_id == "tsk_1"
    assert set(hit.artifacts) == {"plan", "investigate", "answer"}
    assert hit.artifacts["answer"].data == {"headline": "h"}
    assert hit.artifacts["answer"].tokens_in == 30
    assert hit.events == tuple(events)

    rebuilt = hit.to_outcome()
    assert rebuilt.cached is True
    assert rebuilt.state.status == "done"
    assert rebuilt.artifacts["plan"].text == "plan-text"


def test_an_expired_entry_is_a_miss_and_is_removed(tmp_path) -> None:
    cache = AnswerCache(tmp_path / "cache", ttl_s=0)
    cache.store("k", "q", outcome(), [])
    assert cache.load("k") is None
    assert not cache.path("k").exists()


def test_a_version_mismatch_is_a_miss(tmp_path) -> None:
    cache = AnswerCache(tmp_path / "cache", ttl_s=60)
    cache.store("k", "q", outcome(), [])
    path = cache.path("k")
    entry = json.loads(path.read_text(encoding="utf-8"))
    entry["version"] = _CACHE_VERSION + 1
    path.write_text(json.dumps(entry), encoding="utf-8")
    assert cache.load("k") is None


def test_secrets_are_redacted_on_disk(tmp_path) -> None:
    secret = "sk-test-000000000000"
    cache = AnswerCache(
        tmp_path / "cache", ttl_s=60, redactor=Redactor([secret])
    )
    data = outcome()
    data.artifacts["investigate"] = replace(
        data.artifacts["investigate"], text=f"failed with {secret}"
    )
    cache.store("k", "q", data, [])
    assert secret not in cache.path("k").read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# Reuse through wire._run
# ---------------------------------------------------------------------------


def _agent_results() -> dict[str, AgentResult]:
    return {
        "plan": AgentResult(status="ok", text="p", data={"metric_definition": "r"}),
        "investigate": AgentResult(status="ok", text="i", data={"findings": []}),
        "answer": AgentResult(status="ok", text="a", data={"headline": "h"}),
    }


def test_a_second_run_reuses_the_cache(settings: Settings, monkeypatch) -> None:
    import wire

    enabled = replace(settings, answer_cache=True)
    calls = {"execute": 0}

    def fake_execute(plan, agents, run_settings, sink, roots, control=None):  # noqa: ANN001
        calls["execute"] += 1
        for step_id, agent in (
            ("plan", "planner"),
            ("investigate", "investigator"),
            ("answer", "reporter"),
        ):
            sink.emit(
                TraceEvent(
                    task_id=plan.task_id,
                    step_id=step_id,
                    agent=agent,
                    model=run_settings.llm_model,
                    started_at="2026-01-01T00:00:00+00:00",
                    duration_ms=1,
                )
            )
        return RunOutcome(
            state=TaskState(task_id=plan.task_id, status="done", steps_completed=3),
            artifacts={**roots, **_agent_results()},
        )

    monkeypatch.setattr(wire, "execute", fake_execute)
    monkeypatch.setattr(wire, "build_agents", lambda _settings, _database, _control=None: {})

    first = wire._run(enabled, "Why?", ("plan", "investigate", "answer"))
    replayed: list[dict] = []
    second = wire._run(
        enabled,
        "Why?",
        ("plan", "investigate", "answer"),
        on_event=replayed.append,
    )

    assert calls["execute"] == 1
    assert first.cached is False
    assert second.cached is True
    assert [event["step_id"] for event in replayed] == [
        "plan",
        "investigate",
        "answer",
    ]
    assert all(event["cached"] is True for event in replayed)


def test_a_failed_run_is_not_cached(settings: Settings, monkeypatch) -> None:
    import wire

    enabled = replace(settings, answer_cache=True)
    calls = {"execute": 0}

    def failing_execute(plan, agents, run_settings, sink, roots, control=None):  # noqa: ANN001
        calls["execute"] += 1
        return RunOutcome(
            state=TaskState(
                task_id=plan.task_id, status="error", error="boom"
            ),
            artifacts={**roots},
        )

    monkeypatch.setattr(wire, "execute", failing_execute)
    monkeypatch.setattr(wire, "build_agents", lambda _settings, _database, _control=None: {})

    wire._run(enabled, "Why?", ("plan",))
    wire._run(enabled, "Why?", ("plan",))

    assert calls["execute"] == 2  # a failure is retried, never served from cache