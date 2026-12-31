"""Periods in which the E3DC does not charge or does not discharge the battery.

In the portal and on the display they are called "Sperrzeiten" (Ladesperrzeit and
Entladesperrzeit), in RSCP idle periods. There are two versions of them:

- Version 2 is a list of any length. It can only be written as a whole, so everything
  that is missing in a request is deleted.
- Version 1 is a table with one period per weekday and kind. All current units still
  provide it. The E3DC copies changes from one version to the other. Changing version 1
  removes everything from version 2 that does not fit into the table. Therefore, it is
  only written if the unit does not know version 2.

This module must not import Home Assistant, so that it can be used stand-alone.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import time
import logging
from typing import Any, Final

from e3dc._rscpTags import RscpType

from .rscp_item import RscpItem, answer_tag, parse_tag
from .schedule import (
    WEEKDAYS,
    format_time,
    to_seconds,
    to_time,
    weekday_bits,
    weekday_names,
)

_LOGGER = logging.getLogger(__name__)

# What is locked during a period, the index is the number which the E3DC uses
LOCKS: Final = ("charge", "discharge")

_READ_V1: Final = parse_tag("EMS_REQ_GET_IDLE_PERIODS")
_READ_V2: Final = parse_tag("EMS_REQ_GET_IDLE_PERIODS_2")
_READ_MARKER: Final = parse_tag("EMS_REQ_IDLE_PERIOD_CHANGE_MARKER")
_WRITE_V1: Final = parse_tag("EMS_REQ_SET_IDLE_PERIODS")
_WRITE_V2: Final = parse_tag("EMS_REQ_SET_IDLE_PERIODS_2")

_PERIOD_V1: Final = parse_tag("EMS_IDLE_PERIOD")
_TYPE: Final = parse_tag("EMS_IDLE_PERIOD_TYPE")
_DAY_V1: Final = parse_tag("EMS_IDLE_PERIOD_DAY")
_ACTIVE_V1: Final = parse_tag("EMS_IDLE_PERIOD_ACTIVE")
_START_V1: Final = parse_tag("EMS_IDLE_PERIOD_START")
_STOP_V1: Final = parse_tag("EMS_IDLE_PERIOD_END")
_HOUR_V1: Final = parse_tag("EMS_IDLE_PERIOD_HOUR")
_MINUTE_V1: Final = parse_tag("EMS_IDLE_PERIOD_MINUTE")

_PERIOD_V2: Final = parse_tag("EMS_IDLE_PERIOD_2")
_ACTIVE_V2: Final = parse_tag("EMS_PERIOD_ACTIVE")
_NAME_V2: Final = parse_tag("EMS_PERIOD_NAME")
_WEEKDAYS_V2: Final = parse_tag("EMS_PERIOD_WEEKDAYS")
# In seconds since midnight. E3DC documents minutes, but the portal and all known
# implementations use seconds.
_START_V2: Final = parse_tag("EMS_PERIOD_START")
_STOP_V2: Final = parse_tag("EMS_PERIOD_STOP")

READ_REQUESTS: Final = tuple(RscpItem(t) for t in (_READ_V2, _READ_V1, _READ_MARKER))

# Errors which prove that the E3DC does not know version 2. All others may be temporary.
_UNKNOWN_REQUEST: Final = ("RSCP_ERR_NOT_HANDLED", "RSCP_ERR_UNKNOWN_TAG")
# Number of empty lists in a row after which there are probably no periods
_TRUSTED_ANSWERS: Final = 3

# Weekday and kind of a period in version 1, its values are active, start and stop
_Table = dict[tuple[int, int], tuple[bool, int, int]]
_UNUSED: Final = (False, 0, 0)


@dataclass(frozen=True)
class IdlePeriod:
    """A recurring period in which charging or discharging is locked.

    The values are kept as the E3DC reports them, because all periods have to be written
    back if one of them is changed.
    """

    type: int
    active: bool
    weekdays: int
    start: int
    stop: int
    name: str = ""

    @property
    def lock(self) -> str:
        """Return what is locked, the number of the type if it is unknown."""
        return LOCKS[self.type] if self.type < len(LOCKS) else str(self.type)

    @property
    def start_time(self) -> time:
        """Return the time of day at which the period begins."""
        return to_time(self.start)

    @property
    def stop_time(self) -> time:
        """Return the time of day at which it ends, on the next day if before start."""
        return to_time(self.stop)

    def as_dict(self) -> dict[str, Any]:
        """Return a readable description."""
        return {
            "name": self.name,
            "type": self.lock,
            "active": self.active,
            "weekdays": weekday_names(self.weekdays),
            "start": format_time(self.start),
            "stop": format_time(self.stop),
        }

    def with_settings(self, settings: dict[str, Any]) -> IdlePeriod:
        """Return a changed copy, raises ValueError if the settings are not possible.

        Possible settings are type (as in LOCKS), active, weekdays (names), start and
        stop (time of day).
        """
        values = dict(settings)
        if "type" in values:
            values["type"] = LOCKS.index(values["type"])
        if "weekdays" in values:
            values["weekdays"] = weekday_bits(values["weekdays"])
        for name in ("start", "stop"):
            if name in values:
                # The display and the portal only know whole minutes.
                values[name] = to_seconds(values[name]) // 60 * 60
        period = replace(self, **values)
        if "weekdays" in values and not period.weekdays:
            raise ValueError("at least one weekday is necessary")
        if values.keys() & {"start", "stop"} and period.start == period.stop:
            raise ValueError("start and stop must be different")
        return period


@dataclass(frozen=True)
class IdlePeriods:
    """All periods of the E3DC and what is known about their source."""

    periods: tuple[IdlePeriod, ...]
    version: int
    # Everything that changes if somebody changes a period
    evidence: tuple[Any, ...] = ()


class IdlePeriodReader:
    """Reads the periods and makes sure that none of them gets lost.

    The E3DC sometimes answers with an empty list although there are periods, presumably
    if nothing has changed. If this was taken for granted, the next change would delete
    all existing periods. So an empty list is only trusted if version 1 is empty as well
    or if there has never been anything else and nothing contradicts it.
    """

    def __init__(self) -> None:
        """Start without any knowledge."""
        # None if the E3DC does not support them or if the answers are inconclusive
        self.current: IdlePeriods | None = None
        self._known: IdlePeriods | None = None
        self._empty_answers = 0

    def update(self, answers: Iterable[RscpItem], written: bool = False) -> None:
        """Evaluate the answers to READ_REQUESTS.

        An empty list is what is expected after all periods have been deleted, this is
        what written stands for.
        """
        items = {item.tag: item for item in answers}
        marker = items.get(answer_tag(_READ_MARKER))
        try:
            table = _parse_table(items.get(answer_tag(_READ_V1)))
            evidence = (
                None if marker is None or marker.error else marker.value,
                None if table is None else tuple(sorted(table.items())),
            )
            self.current = self._evaluate(
                items.get(answer_tag(_READ_V2)), table, evidence, written
            )
        except ValueError as ex:
            _LOGGER.debug("Cannot evaluate the idle periods: %s", ex)
            self.current = None
        if self.current is not None:
            self._known = self.current

    def _evaluate(
        self,
        answer: RscpItem | None,
        table: _Table | None,
        evidence: tuple[Any, ...],
        written: bool,
    ) -> IdlePeriods | None:
        """Return the periods or None if it is not certain which ones there are."""
        known = self._known
        if answer is None or answer.error:
            if (
                answer is None
                or answer.error not in _UNKNOWN_REQUEST
                or table is None
                or known is not None
                and known.version == 2
            ):
                return None
            return IdlePeriods(_from_table(table), 1, evidence)

        periods = tuple(
            _parse_period(child) for child in answer.children if child.tag == _PERIOD_V2
        )
        if periods:
            return IdlePeriods(periods, 2, evidence)

        if known is not None and known.evidence == evidence:
            return known
        self._empty_answers += 1
        entries = (table or {}).values()
        if (
            written
            or table is not None
            and all(values == _UNUSED for values in entries)
            or known is None
            and self._empty_answers >= _TRUSTED_ANSWERS
            and not any(active for active, _, _ in entries)
        ):
            return IdlePeriods((), 2, evidence)
        return None


def write_request(current: IdlePeriods, periods: Iterable[IdlePeriod]) -> RscpItem:
    """Create the request to replace all periods."""
    if current.version == 2:
        return RscpItem.container(_WRITE_V2, (_period_item(p) for p in periods))

    old, new = _to_table(current.periods), _to_table(periods)
    return RscpItem.container(
        _WRITE_V1,
        (
            _slot_item(slot, new.get(slot, _UNUSED))
            for slot in sorted(old | new)
            if old.get(slot) != new.get(slot)
        ),
    )


def same_periods(first: Iterable[IdlePeriod], second: Iterable[IdlePeriod]) -> bool:
    """Return whether the same times are locked, order and names do not matter."""

    def essence(periods: Iterable[IdlePeriod]) -> list[tuple[Any, ...]]:
        return sorted((p.type, p.active, p.weekdays, p.start, p.stop) for p in periods)

    return essence(first) == essence(second)


def with_period(
    periods: tuple[IdlePeriod, ...], number: int, settings: dict[str, Any]
) -> tuple[IdlePeriod, ...]:
    """Change one of the periods, they are counted from 1."""
    if not 1 <= number <= len(periods):
        raise ValueError(f"the E3DC only has {len(periods)} idle period(s)")
    changed = periods[number - 1].with_settings(settings)
    return (*periods[: number - 1], changed, *periods[number:])


def with_named_period(
    current: IdlePeriods, name: str, settings: dict[str, Any]
) -> tuple[IdlePeriod, ...]:
    """Change the period with the given name or create it if there is none."""
    periods = current.periods
    if number := _find(periods, name):
        return with_period(periods, number, settings)
    if missing := [key for key in ("type", "start", "stop") if key not in settings]:
        raise ValueError(
            f"there is no idle period named {name!r} yet, creating it requires "
            f"{' and '.join(missing)}"
        )
    new = IdlePeriod(type=0, active=True, weekdays=0, start=0, stop=0, name=name)
    new = new.with_settings({"weekdays": WEEKDAYS, **settings})
    if current.version == 2:
        return (*periods, new)
    # Version 1 has no names, the new period replaces the ones of the same weekdays.
    remaining = (
        replace(p, weekdays=p.weekdays & ~new.weekdays) if p.type == new.type else p
        for p in periods
    )
    return (*(p for p in remaining if p.weekdays), new)


def without_period(
    periods: tuple[IdlePeriod, ...], number: int | None = None, name: str = ""
) -> tuple[IdlePeriod, ...]:
    """Delete the period with the given number or name."""
    if number is None:
        number = _find(periods, name)
        if number is None:
            raise ValueError(f"there is no idle period named {name!r}")
    if not 1 <= number <= len(periods):
        raise ValueError(f"the E3DC only has {len(periods)} idle period(s)")
    return (*periods[: number - 1], *periods[number:])


def _find(periods: tuple[IdlePeriod, ...], name: str) -> int | None:
    """Return the number of the period with the given name."""
    numbers = [number for number, p in enumerate(periods, 1) if p.name == name]
    if len(numbers) > 1:
        raise ValueError(f"there are several idle periods named {name!r}")
    return numbers[0] if numbers else None


def _child(item: RscpItem, tag: int) -> Any:
    """Return the value of a child, raises ValueError if it is missing."""
    child = item.find(tag)
    if child is None or child.error:
        raise ValueError("the E3DC reports an incomplete idle period")
    return child.value


def _parse_period(item: RscpItem) -> IdlePeriod:
    """Convert a period of version 2."""
    name = item.find(_NAME_V2)
    return IdlePeriod(
        type=_child(item, _TYPE),
        active=bool(_child(item, _ACTIVE_V2)),
        weekdays=_child(item, _WEEKDAYS_V2),
        start=_child(item, _START_V2),
        stop=_child(item, _STOP_V2),
        name=name.value if name is not None and not name.error else "",
    )


def _period_item(period: IdlePeriod) -> RscpItem:
    """Convert a period to version 2, the portal writes the same values."""
    return RscpItem.container(
        _PERIOD_V2,
        (
            RscpItem.plain(_NAME_V2, RscpType.CString.value, period.name),
            RscpItem.plain(_TYPE, RscpType.UChar8.value, period.type),
            RscpItem.plain(_WEEKDAYS_V2, RscpType.UChar8.value, period.weekdays),
            RscpItem.plain(_ACTIVE_V2, RscpType.Bool.value, period.active),
            RscpItem.plain(_START_V2, RscpType.Uint32.value, period.start),
            RscpItem.plain(_STOP_V2, RscpType.Uint32.value, period.stop),
        ),
    )


def _parse_table(answer: RscpItem | None) -> _Table | None:
    """Convert the table of version 1, None if the E3DC does not provide it."""
    if answer is None or answer.error or not answer.children:
        return None

    def seconds(item: RscpItem, tag: int) -> int:
        point = item.find(tag)
        if point is None:
            raise ValueError("the E3DC reports an incomplete idle period")
        return _child(point, _HOUR_V1) * 3600 + _child(point, _MINUTE_V1) * 60

    return {
        (_child(item, _TYPE), _child(item, _DAY_V1)): (
            bool(_child(item, _ACTIVE_V1)),
            seconds(item, _START_V1),
            seconds(item, _STOP_V1),
        )
        for item in answer.children
        if item.tag == _PERIOD_V1
    }


def _slot_item(slot: tuple[int, int], values: tuple[bool, int, int]) -> RscpItem:
    """Convert an entry of the table to version 1."""

    def point(tag: int, seconds: int) -> RscpItem:
        hour, minute = to_time(seconds).hour, to_time(seconds).minute
        return RscpItem.container(
            tag,
            (
                RscpItem.plain(_HOUR_V1, RscpType.UChar8.value, hour),
                RscpItem.plain(_MINUTE_V1, RscpType.UChar8.value, minute),
            ),
        )

    active, start, stop = values
    return RscpItem.container(
        _PERIOD_V1,
        (
            RscpItem.plain(_TYPE, RscpType.UChar8.value, slot[0]),
            RscpItem.plain(_DAY_V1, RscpType.UChar8.value, slot[1]),
            RscpItem.plain(_ACTIVE_V1, RscpType.Bool.value, active),
            point(_START_V1, start),
            point(_STOP_V1, stop),
        ),
    )


def _from_table(table: _Table) -> tuple[IdlePeriod, ...]:
    """Join equal entries of several weekdays to a single period."""
    days: dict[tuple[int, bool, int, int], int] = {}
    for (kind, day), values in sorted(table.items()):
        if values != _UNUSED:
            key = (kind, *values)
            days[key] = days.get(key, 0) | 1 << day
    return tuple(
        IdlePeriod(kind, active, weekdays, start, stop)
        for (kind, active, start, stop), weekdays in days.items()
    )


def _to_table(periods: Iterable[IdlePeriod]) -> _Table:
    """Distribute periods to weekdays, raises ValueError if this is not possible."""
    table: _Table = {}
    for period in periods:
        for day in range(len(WEEKDAYS)):
            if not period.weekdays & 1 << day:
                continue
            if (period.type, day) in table:
                raise ValueError(
                    "this E3DC only supports one idle period per weekday and type"
                )
            table[(period.type, day)] = (period.active, period.start, period.stop)
    return table
