"""Cooperative run control: cancellation and a wall-clock deadline.

A model call blocks a worker thread, so a run cannot be killed safely from
another thread. Instead, the code checks a shared token at the boundaries it
owns — before and after each model call, and between steps. A stopped run raises
`RunStopped`, the agent surfaces it as a typed error, and the orchestrator records
why.

The token is deliberately small: one event, one deadline, one reason. The web
layer holds one per in-flight run (keyed by a client-supplied run id); the CLI
creates one from `WALL_CLOCK_S` so a long run is still bounded.
"""

from __future__ import annotations

import threading
import time


class RunStopped(RuntimeError):
    """Raised at a safe boundary when a run was cancelled or timed out."""

    def __init__(self, reason: str, message: str) -> None:
        self.reason = reason  # "cancelled" | "wall_clock"
        self.message = message
        super().__init__(f"{reason}: {message}")


class RunControl:
    """A cancel flag plus an optional monotonic deadline, shared by one run."""

    def __init__(
        self,
        *,
        deadline: float | None = None,
        event: threading.Event | None = None,
    ) -> None:
        self._event = event or threading.Event()
        self._deadline = deadline
        self._lock = threading.Lock()
        self._reason: str | None = None

    def cancel(self, reason: str = "cancelled") -> None:
        """Stop the run. The first reason wins; later calls are ignored."""
        with self._lock:
            if self._reason is None:
                self._reason = reason
        self._event.set()

    @property
    def reason(self) -> str | None:
        return self._reason

    @property
    def deadline(self) -> float | None:
        return self._deadline

    def is_set(self) -> bool:
        if self._event.is_set():
            return True
        if self._deadline is not None and time.monotonic() >= self._deadline:
            self.cancel("wall_clock")
            return True
        return False

    def check(self) -> None:
        """Raise `RunStopped` if the run must not continue."""
        if not self.is_set():
            return
        reason = self._reason or "cancelled"
        if reason == "wall_clock":
            raise RunStopped(reason, "the run exceeded its wall-clock limit")
        raise RunStopped(reason, "the run was cancelled")