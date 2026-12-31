"""Tests for periods in which the battery is not charged or not discharged."""

from __future__ import annotations

from dataclasses import replace
from datetime import time

import pytest
from e3dc._rscpTags import RscpType

from custom_components.e3dc_rscp.idle_periods import (
    READ_REQUESTS,
    IdlePeriod,
    IdlePeriodReader,
    IdlePeriods,
    same_periods,
    with_named_period,
    with_period,
    without_period,
    write_request,
)
from custom_components.e3dc_rscp.rscp_item import RscpItem, answer_tag, build_request

NIGHT = IdlePeriod(1, True, 0b0011111, 79200, 21600, "Nacht")
NOON = IdlePeriod(0, False, 0b1100000, 43200, 46800)
UNNAMED = IdlePeriod(1, True, 0b0000001, 0, 3600)


def _version_2(*periods: IdlePeriod) -> RscpItem:
    """Return the list of the E3DC."""
    return build_request(
        "EMS_GET_IDLE_PERIODS_2",
        "Container",
        [
            {
                "tag": "EMS_IDLE_PERIOD_2",
                "type": "Container",
                "value": [
                    {"tag": "EMS_PERIOD_ACTIVE", "type": "Bool", "value": p.active},
                    {"tag": "EMS_PERIOD_NAME", "type": "CString", "value": p.name},
                    {
                        "tag": "EMS_PERIOD_WEEKDAYS",
                        "type": "UChar8",
                        "value": p.weekdays,
                    },
                    {"tag": "EMS_PERIOD_START", "type": "Uint32", "value": p.start},
                    {"tag": "EMS_PERIOD_STOP", "type": "Uint32", "value": p.stop},
                    {"tag": "EMS_IDLE_PERIOD_TYPE", "type": "UChar8", "value": p.type},
                ],
            }
            for p in periods
        ],
    )


def _version_1(entries: dict[tuple[int, int], tuple[bool, int, int]]) -> RscpItem:
    """Return the table of the E3DC, the times are given in hours."""

    def point(tag: str, hour: int) -> dict:
        return {
            "tag": tag,
            "type": "Container",
            "value": [
                {"tag": "EMS_IDLE_PERIOD_HOUR", "type": "UChar8", "value": hour},
                {"tag": "EMS_IDLE_PERIOD_MINUTE", "type": "UChar8", "value": 0},
            ],
        }

    slots = {(kind, day): (False, 0, 0) for kind in (0, 1) for day in range(7)}
    return build_request(
        "EMS_GET_IDLE_PERIODS",
        "Container",
        [
            {
                "tag": "EMS_IDLE_PERIOD",
                "type": "Container",
                "value": [
                    {"tag": "EMS_IDLE_PERIOD_TYPE", "type": "UChar8", "value": kind},
                    {"tag": "EMS_IDLE_PERIOD_DAY", "type": "UChar8", "value": day},
                    {"tag": "EMS_IDLE_PERIOD_ACTIVE", "type": "Bool", "value": active},
                    point("EMS_IDLE_PERIOD_START", start),
                    point("EMS_IDLE_PERIOD_END", stop),
                ],
            }
            for (kind, day), (active, start, stop) in (slots | entries).items()
        ],
    )


def _marker(value: int) -> RscpItem:
    return build_request("EMS_IDLE_PERIOD_CHANGE_MARKER", "UChar8", value)


def _error(tag: str, code: int) -> RscpItem:
    return RscpItem(
        build_request(tag, None, None).tag,
        RscpType.Error.value,
        code.to_bytes(4, "little"),
    )


NOT_HANDLED = _error("EMS_GET_IDLE_PERIODS_2", 1)
ACCESS_DENIED = _error("EMS_GET_IDLE_PERIODS_2", 2)
IN_USE = {(1, day): (True, 22, 6) for day in range(5)}
UNUSED_TABLE = _version_1({})
EMPTY = _version_2()


def _read(*answers: tuple[RscpItem, ...]) -> list[tuple[IdlePeriod, ...] | None]:
    """Return what is known after each of the answers."""
    reader = IdlePeriodReader()
    known = []
    for answer in answers:
        reader.update(answer)
        known.append(reader.current.periods if reader.current else None)
    return known


def test_requests_match_answers():
    """The tags of the test data are the ones of the answers."""
    answers = (EMPTY, UNUSED_TABLE, _marker(1))

    assert [answer_tag(r.tag) for r in READ_REQUESTS] == [a.tag for a in answers]


def test_periods_are_readable():
    """All values are converted, the end may be on the next day."""
    ((night, noon),) = _read((_version_2(NIGHT, NOON),))

    assert (night, noon) == (NIGHT, NOON)
    assert night.as_dict() == {
        "name": "Nacht",
        "type": "discharge",
        "active": True,
        "weekdays": ["mon", "tue", "wed", "thu", "fri"],
        "start": "22:00",
        "stop": "06:00",
    }
    assert (noon.start_time, noon.stop_time) == (time(12), time(13))
    assert noon.lock == "charge"


def test_all_periods_are_written_back():
    """The E3DC deletes everything that is missing in the request."""
    periods = (NIGHT, replace(NOON, active=True), UNNAMED)

    request = write_request(IdlePeriods((NIGHT, NOON, UNNAMED), 2), periods)

    assert request.as_dict()["tag"] == "EMS_REQ_SET_IDLE_PERIODS_2"
    assert _read((RscpItem.container(EMPTY.tag, request.children),)) == [periods]


@pytest.mark.parametrize(
    ("settings", "expected"),
    [
        ({"active": False}, {"active": False}),
        ({"start": time(21, 30, 59)}, {"start": 77400}),
        ({"stop": time(0)}, {"stop": 0}),
        ({"type": "charge", "weekdays": ["sun", "mon"]}, {"type": 0, "weekdays": 65}),
    ],
)
def test_only_given_settings_change(settings, expected):
    """All other values stay as they are."""
    changed = with_period((NOON, NIGHT), 2, settings)

    assert changed == (NOON, replace(NIGHT, **expected))


@pytest.mark.parametrize(
    ("number", "settings", "message"),
    [
        (0, {}, "only has 1"),
        (2, {}, "only has 1"),
        (1, {"weekdays": []}, "weekday"),
        (1, {"start": time(6)}, "different"),
    ],
)
def test_impossible_changes(number, settings, message):
    """Mistakes are reported instead of being sent to the E3DC."""
    with pytest.raises(ValueError, match=message):
        with_period((NIGHT,), number, settings)


def test_period_without_duration_can_be_turned_off():
    """The portal creates new periods from 00:00 to 00:00."""
    period = IdlePeriod(0, True, 127, 0, 0)

    assert not period.with_settings({"active": False}).active


def test_named_period_is_created_once():
    """An automation can set the same period again and again."""
    settings = {"type": "discharge", "start": time(1), "stop": time(5)}
    current = IdlePeriods((UNNAMED,), 2)

    created = with_named_period(current, "Tibber", settings)
    assert created == (UNNAMED, IdlePeriod(1, True, 127, 3600, 18000, "Tibber"))

    current = IdlePeriods(created, 2)
    changed = with_named_period(current, "Tibber", {"stop": time(4)})
    assert changed == (UNNAMED, IdlePeriod(1, True, 127, 3600, 14400, "Tibber"))


def test_new_period_needs_times():
    """There are no useful defaults for the times."""
    with pytest.raises(ValueError, match="'Tibber' yet.*type and start and stop"):
        with_named_period(IdlePeriods((), 2), "Tibber", {"active": True})


def test_periods_are_deleted_by_number_or_name():
    """The remaining periods keep their order."""
    periods = (NIGHT, NOON, UNNAMED)

    assert without_period(periods, number=2) == (NIGHT, UNNAMED)
    assert without_period(periods, name="Nacht") == (NOON, UNNAMED)
    for arguments, message in (
        ({"number": 4}, "only has 3"),
        ({"name": "Tag"}, "no idle period named 'Tag'"),
    ):
        with pytest.raises(ValueError, match=message):
            without_period(periods, **arguments)
    with pytest.raises(ValueError, match="several"):
        without_period((NIGHT, NIGHT), name="Nacht")


def test_order_and_names_do_not_matter():
    """The E3DC may sort the list or shorten names."""
    renamed = replace(NIGHT, name="Na")

    assert same_periods((NIGHT, NOON), (NOON, renamed))
    assert not same_periods((NIGHT, NOON), (NIGHT,))


def test_empty_list_is_proven_by_table():
    """There are no periods if both versions agree."""
    assert _read((EMPTY, UNUSED_TABLE, _marker(1))) == [()]


def test_empty_list_does_not_replace_periods():
    """The list is empty from time to time although nothing has changed."""
    answer = _version_1(IN_USE), _marker(1)

    assert _read((_version_2(NIGHT), *answer), (EMPTY, *answer)) == [(NIGHT,)] * 2


def test_empty_list_after_change_is_inconclusive():
    """If something has changed, the known periods are outdated."""
    known = _read(
        (_version_2(NIGHT), _version_1(IN_USE), _marker(1)),
        *[(EMPTY, _version_1(IN_USE), _marker(2))] * 5,
        (_version_2(NIGHT, NOON), _version_1(IN_USE), _marker(2)),
    )

    assert known == [(NIGHT,), *[None] * 5, (NIGHT, NOON)]


def test_inactive_periods_are_not_forgotten():
    """Once there has been a period, the number of empty lists does not matter."""
    inactive = _version_1({(0, 5): (False, 12, 13)})

    known = _read(
        (_version_2(NOON), inactive, _marker(1)),
        *[(EMPTY, inactive, _marker(2))] * 5,
    )

    assert known == [(NOON,), *[None] * 5]


def test_active_table_contradicts_empty_list():
    """Creating a period would delete the existing ones."""
    assert _read(*[(EMPTY, _version_1(IN_USE), _marker(1))] * 5) == [None] * 5


@pytest.mark.parametrize(
    "answer",
    [
        (EMPTY, _version_1({(1, 0): (False, 21, 6)}), _marker(1)),
        (EMPTY, _error("EMS_GET_IDLE_PERIODS", 1)),
        (EMPTY,),
    ],
)
def test_empty_list_is_trusted_after_a_while(answer):
    """Without any active period, it is unlikely that the list is wrong each time."""
    assert _read(*[answer] * 4) == [None, None, (), ()]


def test_deleting_the_last_period_is_confirmed():
    """After deleting everything, an empty list is what has to be there."""
    reader = IdlePeriodReader()
    reader.update((_version_2(NIGHT), _version_1(IN_USE), _marker(1)))

    reader.update((EMPTY, _version_1(IN_USE), _marker(2)), written=True)
    assert reader.current.periods == ()

    reader.update((EMPTY, _version_1(IN_USE), _marker(2)))
    assert reader.current.periods == ()


def test_incomplete_period_is_inconclusive():
    """A period that is not understood must not be lost."""
    item = _version_2(NIGHT).children[0]
    broken = RscpItem.container(item.tag, item.children[1:])

    assert _read((RscpItem.container(EMPTY.tag, [broken]), UNUSED_TABLE)) == [None]


def test_old_units_use_the_table():
    """Equal entries of several weekdays are a single period."""
    reader = IdlePeriodReader()
    reader.update((NOT_HANDLED, _version_1({**IN_USE, (0, 6): (False, 12, 13)})))

    assert reader.current.version == 1
    assert reader.current.periods == (
        IdlePeriod(0, False, 0b1000000, 43200, 46800),
        IdlePeriod(1, True, 0b0011111, 79200, 21600),
    )


def test_table_is_only_used_if_there_is_no_list():
    """Writing the table would remove periods from the list."""
    table = _version_1(IN_USE)

    assert _read((ACCESS_DENIED, table)) == [None]
    assert _read((table,)) == [None]
    assert _read((_version_2(NIGHT), table), (NOT_HANDLED, table)) == [(NIGHT,), None]


def test_only_changed_entries_of_the_table_are_written():
    """All others stay untouched, deleted ones are reset."""
    reader = IdlePeriodReader()
    reader.update(
        (NOT_HANDLED, _version_1({(1, 0): (True, 22, 6), (1, 1): (True, 1, 2)}))
    )
    settings = {
        "type": "discharge",
        "weekdays": ["mon"],
        "start": time(3),
        "stop": time(4),
    }

    periods = with_named_period(reader.current, "ignored", settings)
    request = write_request(reader.current, periods)
    assert request.as_dict()["tag"] == "EMS_REQ_SET_IDLE_PERIODS"
    assert request.children == (_version_1({(1, 0): (True, 3, 4)}).children[7],)

    request = write_request(reader.current, without_period(reader.current.periods, 1))
    assert request.children == (_version_1({}).children[7],)


def test_table_has_a_single_period_per_weekday():
    """Overlapping periods cannot be stored by old units."""
    current = IdlePeriods((UNNAMED,), 1)

    with pytest.raises(ValueError, match="one idle period per weekday"):
        write_request(current, (UNNAMED, NIGHT))
