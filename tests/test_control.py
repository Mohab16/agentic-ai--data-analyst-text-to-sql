"""Run control: cooperative cancellation, deadlines, and the gated client."""

from __future__ import annotations

import time

import pytest

from core.control import RunControl, RunStopped
from llm.base import LLMRequest, LLMResponse, Message
from llm.gated import GatedClient


def request() -> LLMRequest:
    return LLMRequest(system="s", messages=(Message(role="user", content="q"),))


class Delegate:
    """A stand-in model client with an optional side effect during the call."""

    def __init__(self, on_call=None) -> None:
        self.calls = 0
        self._on_call = on_call

    def complete(self, _request: LLMRequest) -> LLMResponse:
        self.calls += 1
        if self._on_call is not None:
            self._on_call()
        return LLMResponse(text="ok")


def test_a_fresh_control_does_not_stop() -> None:
    control = RunControl()
    assert control.is_set() is False
    control.check()


def test_cancel_stops_with_a_reason() -> None:
    control = RunControl()
    control.cancel()
    assert control.is_set() is True
    with pytest.raises(RunStopped) as caught:
        control.check()
    assert caught.value.reason == "cancelled"


def test_the_first_reason_wins() -> None:
    control = RunControl()
    control.cancel("wall_clock")
    control.cancel("cancelled")
    assert control.reason == "wall_clock"


def test_a_past_deadline_stops_as_wall_clock() -> None:
    control = RunControl(deadline=time.monotonic() - 1)
    assert control.is_set() is True
    with pytest.raises(RunStopped) as caught:
        control.check()
    assert caught.value.reason == "wall_clock"


def test_the_gated_client_checks_before_the_call() -> None:
    control = RunControl()
    control.cancel()
    delegate = Delegate()
    with pytest.raises(RunStopped):
        GatedClient(delegate, control).complete(request())
    assert delegate.calls == 0


def test_the_gated_client_checks_after_the_call() -> None:
    control = RunControl()
    delegate = Delegate(on_call=control.cancel)
    with pytest.raises(RunStopped):
        GatedClient(delegate, control).complete(request())
    assert delegate.calls == 1


def test_the_gated_client_passes_a_normal_response_through() -> None:
    response = GatedClient(Delegate(), RunControl()).complete(request())
    assert response.text == "ok"