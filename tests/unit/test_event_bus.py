"""Tests for the publish/subscribe event bus."""

import logging
import threading
from dataclasses import dataclass

import pytest

from app.core.event_bus import EventBus
from app.domain.events.base import Event


@dataclass(frozen=True, kw_only=True)
class Ping(Event):
    value: int = 0


@dataclass(frozen=True, kw_only=True)
class SpecialPing(Ping):
    pass


def test_handler_receives_published_event(event_bus: EventBus) -> None:
    received: list[Ping] = []
    event_bus.subscribe(Ping, received.append)
    event = Ping(source="test", value=7)
    event_bus.publish(event)
    assert received == [event]


def test_subscribing_to_parent_class_receives_subclasses(event_bus: EventBus) -> None:
    received: list[Event] = []
    event_bus.subscribe(Event, received.append)
    event_bus.publish(SpecialPing(source="test"))
    assert len(received) == 1


def test_unrelated_handler_is_not_called(event_bus: EventBus) -> None:
    received: list[SpecialPing] = []
    event_bus.subscribe(SpecialPing, received.append)
    event_bus.publish(Ping(source="test"))
    assert received == []


def test_unsubscribe_stops_delivery(event_bus: EventBus) -> None:
    received: list[Ping] = []
    unsubscribe = event_bus.subscribe(Ping, received.append)
    unsubscribe()
    event_bus.publish(Ping(source="test"))
    assert received == []


def test_failing_handler_is_logged_and_others_still_run(
    event_bus: EventBus, caplog: pytest.LogCaptureFixture
) -> None:
    received: list[Ping] = []

    def broken(_: Ping) -> None:
        raise RuntimeError("boom")

    event_bus.subscribe(Ping, broken)
    event_bus.subscribe(Ping, received.append)
    with caplog.at_level(logging.ERROR):
        failures = event_bus.publish(Ping(source="test"))

    assert failures == 1
    assert len(received) == 1
    assert "boom" in caplog.text  # the error was logged with its traceback, not swallowed


def test_handler_may_publish_without_deadlock(event_bus: EventBus) -> None:
    received: list[Event] = []
    event_bus.subscribe(SpecialPing, received.append)
    event_bus.subscribe(Ping, lambda e: None if isinstance(e, SpecialPing) else event_bus.publish(SpecialPing(source="nested")))
    event_bus.publish(Ping(source="test"))
    assert len(received) == 1


def test_publish_from_many_threads(event_bus: EventBus) -> None:
    received: list[Ping] = []
    lock = threading.Lock()

    def handler(event: Ping) -> None:
        with lock:
            received.append(event)

    event_bus.subscribe(Ping, handler)
    threads = [threading.Thread(target=lambda: [event_bus.publish(Ping(source="t")) for _ in range(100)]) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(received) == 800
