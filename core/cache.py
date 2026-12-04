"""Answer cache: reuse a finished run for an identical question and data state.

A cached answer is only valid while the question, the schema, the model, and the
data anchor are unchanged. The key hashes all of those, and entries expire after
a TTL. Prompts are code, so bump ``_CACHE_VERSION`` when they change; that
invalidates every old entry at once.

The cache stores the step artifacts (the same shape the trace persists) and the
step events, so a hit can replay progress to the UI without calling the model.
Entries are redacted and written atomically.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from typing import Any

from core.config import Settings
from core.orchestrator import RunOutcome
from core.trace import Redactor
from core.types import AgentResult, TaskState

# Bump when prompts, the workflow, or the artifact shape change.
_CACHE_VERSION = 2
_CACHED_ARTIFACTS = ("plan", "investigate", "answer")


@dataclass(frozen=True)
class CachedAnswer:
    """One stored run, rebuilt into the objects a transport expects."""

    task_id: str
    question: str
    created_at: str
    expires_at: str
    artifacts: dict[str, AgentResult]
    events: tuple[dict[str, Any], ...]

    def to_outcome(self) -> RunOutcome:
        return RunOutcome(
            state=TaskState(
                task_id=self.task_id,
                status="done",
                steps_completed=len(self.artifacts),
            ),
            artifacts=dict(self.artifacts),
            cached=True,
        )


def cache_key(
    settings: Settings,
    question: str,
    step_ids: tuple[str, ...],
    schema_text: str,
    metrics_text: str = "",
    history_text: str = "",
) -> str:
    """A stable identity for "this question against this database and model"."""
    normalized = " ".join(question.split()).lower()
    material = "\n".join(
        (
            f"v{_CACHE_VERSION}",
            f"model={settings.llm_model}",
            f"backend={settings.database_backend}",
            f"data={_data_anchor(settings)}",
            f"steps={','.join(step_ids)}",
            f"schema={sha256(schema_text.encode('utf-8')).hexdigest()}",
            f"metrics={sha256(metrics_text.encode('utf-8')).hexdigest()}",
            f"history={sha256(history_text.encode('utf-8')).hexdigest()}",
            f"question={normalized}",
        )
    )
    return sha256(material.encode("utf-8")).hexdigest()


def _data_anchor(settings: Settings) -> str:
    if settings.database_backend == "mock":
        return (
            f"mock:{settings.mock_seed}:{settings.mock_months}:"
            f"{settings.reference_date.isoformat()}"
        )
    # A DSN identifies the database but not its contents; the TTL bounds drift.
    dsn = settings.database_url or ""
    return "pg:" + sha256(dsn.encode("utf-8")).hexdigest()[:16]


class AnswerCache:
    """One JSON file per key under ``<trace_dir>/cache``."""

    def __init__(
        self, directory: Path, *, ttl_s: int, redactor: Redactor | None = None
    ) -> None:
        self._directory = directory
        self._ttl_s = ttl_s
        self._redactor = redactor or Redactor()

    @classmethod
    def from_settings(cls, settings: Settings) -> AnswerCache:
        return cls(
            settings.trace_dir / "cache",
            ttl_s=settings.answer_cache_ttl_s,
            redactor=Redactor(settings.secrets()),
        )

    @property
    def directory(self) -> Path:
        return self._directory

    def path(self, key: str) -> Path:
        return self._directory / f"{key}.json"

    def load(self, key: str) -> CachedAnswer | None:
        target = self.path(key)
        if not target.exists():
            return None
        try:
            entry = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(entry, dict) or entry.get("version") != _CACHE_VERSION:
            return None
        try:
            expires = datetime.fromisoformat(str(entry.get("expires_at")))
            expired = _now() >= expires
        except (TypeError, ValueError):
            return None
        if expired:
            _unlink(target)
            return None
        artifacts = _artifacts_from(entry.get("artifacts"))
        if not artifacts:
            return None
        return CachedAnswer(
            task_id=str(entry.get("task_id") or "unknown"),
            question=str(entry.get("question") or ""),
            created_at=str(entry.get("created_at") or ""),
            expires_at=expires.isoformat(),
            artifacts=artifacts,
            events=tuple(
                event for event in (entry.get("events") or []) if isinstance(event, dict)
            ),
        )

    def store(
        self,
        key: str,
        question: str,
        outcome: RunOutcome,
        events: list[dict[str, Any]],
    ) -> None:
        created = _now()
        entry = {
            "version": _CACHE_VERSION,
            "task_id": outcome.state.task_id,
            "question": question,
            "created_at": created.isoformat(),
            "expires_at": (created + timedelta(seconds=self._ttl_s)).isoformat(),
            "artifacts": {
                name: _artifact_to(result)
                for name, result in outcome.artifacts.items()
                if name in _CACHED_ARTIFACTS
            },
            "events": list(events),
        }
        line = self._redactor.redact(
            json.dumps(entry, ensure_ascii=False, sort_keys=True)
        )
        self._directory.mkdir(parents=True, exist_ok=True)
        target = self.path(key)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(line, encoding="utf-8")
        tmp.replace(target)

    def clear(self) -> None:
        """Remove every entry. Used by tests and manual cache busting."""
        if not self._directory.exists():
            return
        for file in self._directory.glob("*.json"):
            _unlink(file)


def _now() -> datetime:
    return datetime.now(UTC)


def _unlink(path: Path) -> None:
    try:
        path.unlink()
    except OSError:
        pass


def _artifact_to(result: AgentResult) -> dict[str, Any]:
    return {
        "status": result.status,
        "text": result.text,
        "data": result.data,
        "error": result.error,
        "tool_calls": list(result.tool_calls),
        "tokens_in": result.tokens_in,
        "tokens_out": result.tokens_out,
    }


def _artifacts_from(value: Any) -> dict[str, AgentResult]:
    if not isinstance(value, dict):
        return {}
    artifacts: dict[str, AgentResult] = {}
    for name, payload in value.items():
        if not isinstance(payload, dict):
            continue
        data = payload.get("data")
        artifacts[str(name)] = AgentResult(
            status="ok",
            text=str(payload.get("text") or ""),
            data=data if isinstance(data, dict) else None,
            error=None,
            tool_calls=tuple(payload.get("tool_calls") or ()),
            tokens_in=int(payload.get("tokens_in") or 0),
            tokens_out=int(payload.get("tokens_out") or 0),
        )
    return artifacts