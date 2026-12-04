"""Multi-turn conversation: the prior turns a follow-up question depends on.

One question is a run; a conversation is a thread of runs. The planner of turn N
needs turn N-1 only to resolve what "and in October?" or "why?" refers to, so the
history is a compact transcript, not the full evidence: the prior question, the
plan it produced (metric and timeframe), the answer headline, the confidence, and
its top finding claims.

The store is one JSON file per conversation under `traces/conversations/`, written
atomically. A conversation id is validated before it becomes a file name, so a
client cannot walk out of the directory.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

# Enough context to resolve a follow-up without paying for a full transcript.
_MAX_TURNS = 5
_MAX_HISTORY_CHARS = 1_500
_TURN_QUESTION_CHARS = 240
_TURN_TEXT_CHARS = 240
_MAX_FINDINGS = 3
_MAX_STORED_TURNS = 20

_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_VERSION = 1


@dataclass(frozen=True)
class Turn:
    """One answered turn.

    `metric`, `timeframe`, `headline`, and `findings` are what a follow-up
    planner needs. `answer` is the prose, kept so the UI can re-display an
    earlier response after a reload; the planner does not read it.
    """

    question: str
    metric: str = ""
    timeframe: str = ""
    headline: str = ""
    answer: str = ""
    confidence: str = ""
    findings: tuple[str, ...] = ()
    task_id: str = ""
    at: str = ""


@dataclass(frozen=True)
class Conversation:
    """A thread of turns. Immutable; the store appends and rewrites the file."""

    id: str
    turns: tuple[Turn, ...] = ()


@dataclass(frozen=True)
class ConversationSummary:
    """One thread as it appears in a list: no turn bodies, just the shape."""

    id: str
    updated_at: str
    turns: int
    last_question: str
    last_headline: str


def new_conversation_id() -> str:
    """A server-generated id, so the format is predictable and path-safe."""
    return f"conv_{uuid.uuid4().hex[:12]}"


def is_valid_conversation_id(value: str | None) -> bool:
    """True when the id is safe to use as a file name."""
    return bool(value) and bool(_ID_PATTERN.match(value or ""))


def render_history(conversation: Conversation | None) -> str:
    """The bounded transcript the planner reads for a follow-up.

    Returns "" when there is nothing prior, so `build_context` adds no header for
    a first turn.
    """
    if conversation is None or not conversation.turns:
        return ""
    turns = conversation.turns[-_MAX_TURNS:]
    start = len(conversation.turns) - len(turns) + 1
    header = (
        "CONVERSATION SO FAR (oldest first; the current question is separate and "
        "may refer back to these):"
    )
    budget = _MAX_HISTORY_CHARS - len(header) - 1

    # Build newest-first so that if the budget runs out it is the oldest turns
    # that go, not the turns a follow-up is most likely to refer to.
    blocks: list[str] = []
    used = 0
    for offset in range(len(turns) - 1, -1, -1):
        block = _turn_block(start + offset, turns[offset])
        if blocks and used + len(block) + 1 > budget:
            break
        blocks.append(block)
        used += len(block) + 1
    blocks.reverse()
    return header + "\n" + "\n".join(blocks)


def _turn_block(index: int, turn: Turn) -> str:
    lines = [f"{index}. Q: {_clip(turn.question, _TURN_QUESTION_CHARS)}"]
    if turn.metric:
        lines.append(f"   metric: {_clip(turn.metric, _TURN_TEXT_CHARS)}")
    if turn.timeframe:
        lines.append(f"   timeframe: {_clip(turn.timeframe, _TURN_TEXT_CHARS)}")
    if turn.headline:
        line = f"   A: {_clip(turn.headline, _TURN_TEXT_CHARS)}"
        if turn.confidence:
            line += f" (confidence: {turn.confidence})"
        lines.append(line)
    for finding in turn.findings[:_MAX_FINDINGS]:
        lines.append(f"   - {_clip(finding, _TURN_TEXT_CHARS)}")
    return "\n".join(lines)


class ConversationStore:
    """One JSON file per conversation under a directory."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory

    @classmethod
    def from_settings(cls, settings: Any) -> ConversationStore:
        return cls(settings.trace_dir / "conversations")

    @property
    def directory(self) -> Path:
        return self._directory

    def load(self, conversation_id: str) -> Conversation:
        """An unknown or unreadable id is an empty conversation, never an error."""
        if not is_valid_conversation_id(conversation_id):
            return Conversation(id=conversation_id or "")
        target = self._path(conversation_id)
        if not target.exists():
            return Conversation(id=conversation_id)
        try:
            entry = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return Conversation(id=conversation_id)
        if not isinstance(entry, dict) or entry.get("version") != _VERSION:
            return Conversation(id=conversation_id)
        raw_turns = entry.get("turns")
        turns = tuple(
            _turn_from(item) for item in raw_turns if isinstance(item, dict)
        ) if isinstance(raw_turns, list) else ()
        return Conversation(id=conversation_id, turns=turns)

    def append(self, conversation_id: str, turn: Turn) -> Conversation:
        """Add one turn and rewrite the file. Invalid ids are left untouched."""
        if not is_valid_conversation_id(conversation_id):
            return Conversation(id=conversation_id or "")
        now = datetime.now(UTC).isoformat(timespec="seconds")
        if not turn.at:
            turn = replace(turn, at=now)
        conversation = self.load(conversation_id)
        turns = (conversation.turns + (turn,))[-_MAX_STORED_TURNS:]
        entry = {
            "version": _VERSION,
            "conversation_id": conversation_id,
            "updated_at": now,
            "turns": [_turn_to(item) for item in turns],
        }
        self._directory.mkdir(parents=True, exist_ok=True)
        target = self._path(conversation_id)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(
            json.dumps(entry, ensure_ascii=False, sort_keys=True),
            encoding="utf-8",
        )
        tmp.replace(target)
        return Conversation(id=conversation_id, turns=turns)

    def clear(self, conversation_id: str) -> None:
        if not is_valid_conversation_id(conversation_id):
            return
        try:
            self._path(conversation_id).unlink()
        except OSError:
            pass

    def exists(self, conversation_id: str) -> bool:
        return (
            is_valid_conversation_id(conversation_id)
            and self._path(conversation_id).exists()
        )

    def list(self) -> tuple[ConversationSummary, ...]:
        """Summaries of every stored conversation, most recently updated first."""
        if not self._directory.exists():
            return ()
        summaries: list[ConversationSummary] = []
        for path in self._directory.glob("*.json"):
            identifier = path.stem
            if not is_valid_conversation_id(identifier):
                continue
            try:
                entry = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(entry, dict) or entry.get("version") != _VERSION:
                continue
            raw_turns = entry.get("turns")
            turns = (
                [item for item in raw_turns if isinstance(item, dict)]
                if isinstance(raw_turns, list)
                else []
            )
            last = turns[-1] if turns else {}
            summaries.append(
                ConversationSummary(
                    id=identifier,
                    updated_at=str(entry.get("updated_at") or ""),
                    turns=len(turns),
                    last_question=str(last.get("question") or ""),
                    last_headline=str(last.get("headline") or ""),
                )
            )
        summaries.sort(key=lambda item: (item.updated_at, item.id), reverse=True)
        return tuple(summaries)

    def _path(self, conversation_id: str) -> Path:
        return self._directory / f"{conversation_id}.json"


def _turn_to(turn: Turn) -> dict[str, Any]:
    return {
        "question": turn.question,
        "metric": turn.metric,
        "timeframe": turn.timeframe,
        "headline": turn.headline,
        "answer": turn.answer,
        "confidence": turn.confidence,
        "findings": list(turn.findings),
        "task_id": turn.task_id,
        "at": turn.at,
    }


def _turn_from(data: dict[str, Any]) -> Turn:
    findings = data.get("findings")
    return Turn(
        question=str(data.get("question") or ""),
        metric=str(data.get("metric") or ""),
        timeframe=str(data.get("timeframe") or ""),
        headline=str(data.get("headline") or ""),
        answer=str(data.get("answer") or ""),
        confidence=str(data.get("confidence") or ""),
        findings=tuple(str(item) for item in findings) if isinstance(findings, list) else (),
        task_id=str(data.get("task_id") or ""),
        at=str(data.get("at") or ""),
    )


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"