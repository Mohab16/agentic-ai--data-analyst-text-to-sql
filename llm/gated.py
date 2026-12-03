"""A model client that stops a run at the next safe boundary.

Cancellation is cooperative because the provider call is blocking. This adapter
checks the run's control token *before* sending a request and *after* it returns,
so a stopped run sends no further request and discards the result of the one in
flight. The delay is bounded by `LLM_TIMEOUT_S`, which already caps every call.
"""

from __future__ import annotations

from core.control import RunControl
from llm.base import LLMClient, LLMRequest, LLMResponse


class GatedClient:
    """Satisfies `LLMClient` by checking the run control around each call."""

    def __init__(self, delegate: LLMClient, control: RunControl) -> None:
        self._delegate = delegate
        self._control = control

    def complete(self, request: LLMRequest) -> LLMResponse:
        self._control.check()
        response = self._delegate.complete(request)
        self._control.check()
        return response