"""Multi-turn conversation: the store, the id rules, and the planner transcript."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from core.config import Settings
from core.conversation import (
    Conversation,
    ConversationStore,
    Turn,
    is_valid_conversation_id,
    new_conversation_id,
    render_history,
)
from core.types import AgentResult
from db.base import ColumnInfo, SchemaSnapshot, TableInfo


class _FakeDatabase:
    """Just enough for `schema_artifact`: one table, one dialect, no execution."""

    dialect = "sqlite"

    def schema(self) -> SchemaSnapshot:
        return SchemaSnapshot(
            backend="mock",
            as_of="2026-12-02",
            tables=(
                TableInfo(
                    name="orders",
                    columns=(ColumnInfo(name="id", type="INTEGER", primary_key=True),),
                    primary_key=("id",),
                    row_count=10,
                ),
            ),
            dialect="sqlite",
        )


def _wire_agents(seen: dict):
    def build(_settings: Settings, _database: object, control: object = None):
        def planner(context: str, _settings: Settings) -> AgentResult:
            seen["context"] = context
            return AgentResult(status="ok", text="planned")

        return {
            "planner": planner,
            "investigator": lambda _c, _s: AgentResult(status="ok", text="investigated"),
            "reporter": lambda _c, _s: AgentResult(
                status="ok",
                text="answered",
                data={"headline": "October orders were 291.", "confidence": "high"},
            ),
        }

    return build


def turn(index: int, **overrides: object) -> Turn:
    values: dict = {
        "question": f"question {index}",
        "metric": f"metric {index}",
        "timeframe": "2026-10-01 .. 2026-10-31 (previous month)",
        "headline": f"headline {index}",
        "confidence": "high",
        "findings": (f"finding {index}a", f"finding {index}b"),
        "task_id": f"tsk_{index}",
    }
    values.update(overrides)
    return Turn(**values)


# --------------------------------------------------------------------------
# Ids
# --------------------------------------------------------------------------


def test_a_generated_id_is_valid_and_prefixed() -> None:
    identifier = new_conversation_id()
    assert identifier.startswith("conv_")
    assert is_valid_conversation_id(identifier)


def test_hostile_ids_are_rejected() -> None:
    for bad in ("../escape", "a/b", "", "x" * 65, "has space", "dots.dots"):
        assert not is_valid_conversation_id(bad)


# --------------------------------------------------------------------------
# Rendering
# --------------------------------------------------------------------------


def test_no_history_renders_nothing() -> None:
    assert render_history(None) == ""
    assert render_history(Conversation(id="conv_x")) == ""


def test_the_transcript_carries_what_a_follow_up_needs() -> None:
    conversation = Conversation(id="conv_x", turns=(turn(1),))
    text = render_history(conversation)
    assert "CONVERSATION SO FAR" in text
    assert "question 1" in text
    assert "metric 1" in text
    assert "2026-10-01 .. 2026-10-31" in text
    assert "headline 1" in text
    assert "confidence: high" in text
    assert "finding 1a" in text


def test_the_transcript_keeps_the_recent_turns_and_is_bounded() -> None:
    conversation = Conversation(
        id="conv_x",
        turns=tuple(
            turn(index, headline="h" * 400, findings=("f" * 400,)) for index in range(10)
        ),
    )
    text = render_history(conversation)
    assert len(text) <= 1_500
    assert "question 9" in text
    assert "question 0" not in text


# --------------------------------------------------------------------------
# Store
# --------------------------------------------------------------------------


def test_append_then_load_round_trips(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conversations")
    store.append("conv_a", turn(1))
    loaded = store.load("conv_a")
    assert [item.question for item in loaded.turns] == ["question 1"]
    assert loaded.turns[0].findings == ("finding 1a", "finding 1b")
    assert loaded.turns[0].at  # the store stamped a timestamp


def test_turns_accumulate_in_order(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conversations")
    store.append("conv_a", turn(1))
    store.append("conv_a", turn(2))
    store.append("conv_a", turn(3))
    loaded = store.load("conv_a")
    assert [item.question for item in loaded.turns] == [
        "question 1",
        "question 2",
        "question 3",
    ]


def test_an_unknown_conversation_is_empty(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conversations")
    assert store.load("conv_missing").turns == ()


def test_an_invalid_id_never_touches_the_disk(tmp_path: Path) -> None:
    directory = tmp_path / "conversations"
    store = ConversationStore(directory)
    assert store.load("../escape").turns == ()
    assert store.append("../escape", turn(1)).turns == ()
    assert not directory.exists()


def test_clear_removes_the_conversation(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conversations")
    store.append("conv_a", turn(1))
    store.clear("conv_a")
    assert store.load("conv_a").turns == ()


def test_exists_reflects_the_file(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conversations")
    assert store.exists("conv_x") is False
    store.append("conv_x", turn(1))
    assert store.exists("conv_x") is True
    assert store.exists("../escape") is False


def test_list_summarizes_each_conversation(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conversations")
    store.append("conv_a", turn(1))
    store.append("conv_a", turn(2))
    store.append("conv_b", turn(3, question="only question"))

    items = {item.id: item for item in store.list()}
    assert set(items) == {"conv_a", "conv_b"}
    assert items["conv_a"].turns == 2
    assert items["conv_a"].last_question == "question 2"
    assert items["conv_a"].last_headline == "headline 2"
    assert items["conv_b"].turns == 1
    assert items["conv_b"].last_question == "only question"


def test_list_of_a_missing_directory_is_empty(tmp_path: Path) -> None:
    assert ConversationStore(tmp_path / "nope").list() == ()


def test_a_stored_answer_survives_the_round_trip(tmp_path: Path) -> None:
    store = ConversationStore(tmp_path / "conversations")
    store.append("conv_a", turn(1, answer="The answer prose."))
    assert store.load("conv_a").turns[0].answer == "The answer prose."


# --------------------------------------------------------------------------
# End to end through wire
# --------------------------------------------------------------------------


def test_a_follow_up_reaches_the_planner_and_is_appended(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import wire

    store = ConversationStore.from_settings(settings)
    store.append(
        "conv_x",
        Turn(question="How many orders in November 2026?", headline="274 orders."),
    )
    seen: dict = {}
    monkeypatch.setattr(wire, "open_database", lambda _s: _FakeDatabase())
    monkeypatch.setattr(wire, "build_agents", _wire_agents(seen))

    outcome = wire.answer_question(settings, "And in October?", conversation_id="conv_x")

    assert outcome.state.status == "done"
    assert outcome.conversation_id == "conv_x"
    assert "CONVERSATION SO FAR" in seen["context"]
    assert "How many orders in November 2026?" in seen["context"]
    turns = store.load("conv_x").turns
    assert [item.question for item in turns] == [
        "How many orders in November 2026?",
        "And in October?",
    ]
    assert turns[-1].headline == "October orders were 291."


def test_a_first_turn_has_no_history_but_starts_a_thread(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import wire

    store = ConversationStore.from_settings(settings)
    seen: dict = {}
    monkeypatch.setattr(wire, "open_database", lambda _s: _FakeDatabase())
    monkeypatch.setattr(wire, "build_agents", _wire_agents(seen))

    outcome = wire.answer_question(settings, "How many orders?", conversation_id="conv_new")

    assert "CONVERSATION SO FAR" not in seen["context"]
    assert outcome.conversation_id == "conv_new"
    assert [item.question for item in store.load("conv_new").turns] == [
        "How many orders?"
    ]


def test_without_a_conversation_nothing_is_stored(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    import wire

    store = ConversationStore.from_settings(settings)
    monkeypatch.setattr(wire, "open_database", lambda _s: _FakeDatabase())
    monkeypatch.setattr(wire, "build_agents", _wire_agents({}))

    outcome = wire.answer_question(settings, "How many orders?")

    assert outcome.conversation_id is None
    assert not store.directory.exists()