"""Weekdays and times of day as the E3DC uses them for recurring periods.

This module must not import Home Assistant, so that it can be used stand-alone.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import time
from typing import Final

# The lowest bit is Monday. E3DC documents this for idle periods only, it is assumed for
# the time windows of my-PV devices.
WEEKDAYS: Final = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def weekday_bits(names: Iterable[str]) -> int:
    """Convert the names of weekdays to a bit field."""
    return sum(1 << WEEKDAYS.index(name) for name in set(names))


def weekday_names(bits: int) -> list[str]:
    """Convert a bit field to the names of its weekdays."""
    return [name for bit, name in enumerate(WEEKDAYS) if bits & 1 << bit]


def to_seconds(value: time) -> int:
    """Convert a time of day to the seconds since midnight."""
    return value.hour * 3600 + value.minute * 60 + value.second


def to_time(seconds: int) -> time:
    """Convert seconds since midnight to a time of day, 24:00 becomes 00:00."""
    minutes, second = divmod(seconds % 86400, 60)
    return time(minutes // 60, minutes % 60, second)


def format_time(seconds: int) -> str:
    """Convert seconds since midnight to a readable time, 24:00 is possible."""
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}"
