"""Contract of the Clock port."""

from datetime import UTC, datetime, timedelta

import pytest

from intellidoc_platform.adapters.outbound.memory.clock import ManualClock
from intellidoc_platform.adapters.outbound.system.clock import SystemClock
from intellidoc_platform.application.ports import Clock


@pytest.fixture(params=["system", "manual"])
def clock(request: pytest.FixtureRequest) -> Clock:
    return SystemClock() if request.param == "system" else ManualClock()


def test_now_is_timezone_aware_utc(clock: Clock) -> None:
    assert clock.now().utcoffset() == timedelta(0)


def test_system_clock_follows_the_wall_clock() -> None:
    assert abs(SystemClock().now() - datetime.now(UTC)) < timedelta(seconds=5)


def test_manual_clock_moves_only_when_advanced() -> None:
    clock = ManualClock()
    start = clock.now()
    clock.advance(timedelta(minutes=5))
    assert clock.now() - start == timedelta(minutes=5)
