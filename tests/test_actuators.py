"""Tests for smart home actuators which are paired with the E3DC."""

from __future__ import annotations

from e3dc._rscpTags import RscpTag, RscpType

from custom_components.e3dc_rscp.actuators import (
    READ_REQUESTS,
    Actuator,
    parse_actuators,
    switch_request,
)
from custom_components.e3dc_rscp.rscp_item import RscpItem, answer_tag


def _datapoint(index: int, *values: tuple[RscpTag, RscpType, object]) -> RscpItem:
    return RscpItem.container(
        RscpTag.HA_DATAPOINT.value,
        [
            RscpItem.plain(tag.value, rscp_type.value, value)
            for tag, rscp_type, value in (
                (RscpTag.HA_DATAPOINT_INDEX, RscpType.Uint16, index),
                *values,
            )
        ],
    )


def _names(names: dict[int, str]) -> RscpItem:
    return RscpItem.container(
        RscpTag.HA_DATAPOINT_LIST.value,
        [
            _datapoint(index, (RscpTag.HA_DATAPOINT_NAME, RscpType.CString, name))
            for index, name in names.items()
        ],
    )


def _states(states: dict[int, str]) -> RscpItem:
    return RscpItem.container(
        RscpTag.HA_ACTUATOR_STATES.value,
        [
            _datapoint(
                index,
                (RscpTag.HA_DATAPOINT_STATE, RscpType.Char8, ord(state)),
                (RscpTag.HA_DATAPOINT_MODE, RscpType.Char8, ord(mode)),
            )
            for index, (state, mode) in states.items()
        ],
    )


def test_actuators_are_joined_by_index():
    """Names and states are part of different answers in any order."""
    answers = (
        _names({7: "Pumpe", 3: "Licht", 5: "Gruppe"}),
        _states({3: "1A", 5: "GM", 7: "2M", 9: "?M"}),
    )

    assert [answer_tag(r.tag) for r in READ_REQUESTS] == [a.tag for a in answers]
    assert parse_actuators(answers) == {
        3: Actuator(3, "Licht", True, True),
        5: Actuator(5, "Gruppe", None, False),
        7: Actuator(7, "Pumpe", False, False),
        9: Actuator(9, "9", None, False),
    }


def test_units_without_actuators():
    """Errors and empty lists are the same."""
    error = RscpItem(
        RscpTag.HA_ACTUATOR_STATES.value, RscpType.Error.value, b"\1\0\0\0"
    )

    assert parse_actuators([]) == {}
    assert parse_actuators([error]) == {}
    assert parse_actuators([_names({}), _states({})]) == {}


def test_command():
    """The command is the same as the one of pye3dc."""
    assert switch_request(3, True).as_dict() == {
        "tag": "HA_REQ_COMMAND_ACTUATOR",
        "type": "Container",
        "value": [
            {"tag": "HA_DATAPOINT_INDEX", "type": "Uint16", "value": 3},
            {"tag": "HA_REQ_COMMAND", "type": "CString", "value": "on"},
        ],
    }
    assert switch_request(3, False).children[1].value == "off"
