"""Tests for settings that consist of a single value."""

from __future__ import annotations

import pytest
from e3dc._rscpTags import RscpTag, RscpType

from custom_components.e3dc_rscp.rscp_item import (
    RscpItem,
    answer_tag,
    build_request,
    parse_tag,
)
from custom_components.e3dc_rscp.rscp_tags import VALUE_TYPES
from custom_components.e3dc_rscp.settings import (
    SETTINGS,
    WALLBOX_SETTINGS,
    for_wallbox,
    is_same,
    read_answers,
    read_requests,
    write_request,
)

BY_KEY = {setting.key: setting for setting in SETTINGS + WALLBOX_SETTINGS}
LIMIT = BY_KEY["price-charging-limit"]
DELAY = BY_KEY["emergency-delay"]
MARCH = BY_KEY["price-charging-month-3"]


def _answer(setting, rscp_type: str, value) -> RscpItem:
    tag = answer_tag(parse_tag(setting.read))
    if rscp_type == "Error":
        return RscpItem(tag, RscpType.Error.value, value.to_bytes(4, "little"))
    return build_request(tag, rscp_type, value)


@pytest.mark.parametrize("setting", BY_KEY.values(), ids=BY_KEY)
def test_tags_are_plausible(setting):
    """Reading and writing are not mixed up and the data type is known."""
    read, write = parse_tag(setting.read), parse_tag(setting.write)

    assert "SET" not in setting.read.split("_")
    assert "SET" in setting.write.split("_")
    assert VALUE_TYPES[write] not in ("None", "Container")
    assert read >> 24 == write >> 24


def test_keys_are_unique():
    """The keys become part of the unique IDs."""
    assert len(BY_KEY) == len(SETTINGS) + len(WALLBOX_SETTINGS)
    assert not any("_" in key for key in BY_KEY)


def test_shared_values_are_read_once():
    """The twelve months are a single value."""
    tags = [request.tag for request in read_requests(SETTINGS)]

    assert len(tags) == len(set(tags)) == len(SETTINGS) - 11


def test_answers_are_assigned():
    """Only values without an error are used, unknown tags do not have to be asked."""
    handled = [
        _answer(LIMIT, "Float32", 25.123),
        _answer(MARCH, "Uint16", 0b100),
        _answer(BY_KEY["error-buzzer"], "Error", 1),
        _answer(BY_KEY["idle-periods-enabled"], "Error", 2),
        _answer(DELAY, "Error", 6),
        RscpItem(0x01FFFFFF),
    ]

    values, unsupported = read_answers(SETTINGS, handled)

    months = {f"price-charging-month-{month}": month == 3 for month in range(1, 13)}
    assert values == {"price-charging-limit": 25.123, **months}
    assert unsupported == {"error-buzzer", "idle-periods-enabled"}


def test_single_value_is_written():
    """The data type is the one from the documentation."""
    assert write_request(LIMIT, 25.5, []).as_dict() == {
        "tag": "EMS_REQ_DPP_SET_PRICE_LIMIT_BATTERY",
        "type": "Float32",
        "value": 25.5,
    }
    assert write_request(DELAY, 10.0, []).as_dict()["type"] == "UChar8"
    with pytest.raises(ValueError):
        write_request(DELAY, 300, [])


def test_other_months_stay_the_same():
    """Only the bit of the setting changes."""
    winter = [_answer(MARCH, "Uint16", 0b1100_0000_0111)]

    assert write_request(MARCH, False, winter).value == 0b1100_0000_0011
    assert write_request(MARCH, True, winter).value == 0b1100_0000_0111
    with pytest.raises(ValueError, match="unknown"):
        write_request(MARCH, True, [])


def test_values_are_compared_like_the_e3dc_stores_them():
    """Float32 is less precise, a missing value is never the same."""
    stored = _answer(LIMIT, "Float32", 0.1 + 0.2).value

    assert is_same(0.1 + 0.2, stored)
    assert is_same(True, 1)
    assert not is_same(25.123, 25.124)
    assert not is_same(None, None)


def test_requests_for_a_wallbox():
    """The index comes first."""
    request = for_wallbox(1, read_requests([BY_KEY["abort-charging"]]))

    assert request.as_dict() == {
        "tag": "WB_REQ_DATA",
        "type": "Container",
        "value": [
            {"tag": "WB_INDEX", "type": "UChar8", "value": 1},
            {"tag": "WB_REQ_ABORT_CHARGING", "type": "NoneType", "value": None},
        ],
    }
    assert request.tag == RscpTag.WB_REQ_DATA.value
