"""Tests for encoding, decoding and checking of single RSCP items."""

from __future__ import annotations

import struct

import pytest
from e3dc._rscpLib import rscpDecode, rscpEncode, rscpFrame, rscpFrameDecode
from e3dc._rscpTags import RscpTag, RscpType

from custom_components.e3dc_rscp.rscp_item import (
    RscpItem,
    answer_tag,
    build_request,
    frame_size,
    is_base_namespace,
    is_plain_query,
    parse_tag,
)

BATTERY = (
    RscpTag.BAT_DATA,
    RscpType.Container,
    [
        (RscpTag.BAT_INDEX, RscpType.Uint16, 0),
        (RscpTag.BAT_RSOC, RscpType.Float32, 54.3),
        (RscpTag.BAT_DEVICE_NAME, RscpType.CString, "Batterie"),
        (
            RscpTag.BAT_DEVICE_STATE,
            RscpType.Container,
            [(RscpTag.BAT_DEVICE_CONNECTED, RscpType.Bool, True)],
        ),
    ],
)


def test_same_result_as_pye3dc():
    """Known tags are decoded like pye3dc does and encoded to the same bytes."""
    data = rscpEncode(BATTERY)

    item = RscpItem.decode(data)

    assert item.encode() == data
    assert item.size == len(data)
    name, rscp_type, children = rscpDecode(data)[0]
    assert (item.as_dict()["tag"], item.as_dict()["type"]) == (name, rscp_type)
    for child, (child_name, child_type, value) in zip(
        item.as_dict()["value"][:3], children[:3], strict=True
    ):
        assert (child["tag"], child["type"]) == (child_name, child_type)
        if isinstance(value, float):
            value = pytest.approx(value, rel=1e-6)
        assert child["value"] == value


def test_several_items_in_a_telegram():
    """The answers to several requests are sent together."""
    battery = RscpItem.decode(rscpEncode(BATTERY))
    items = (battery, RscpItem(RscpTag.EMS_REQ_POWER_PV.value), battery)

    assert RscpItem.decode_all(b"".join(item.encode() for item in items)) == items
    assert RscpItem.decode_all(b"") == ()
    with pytest.raises(ValueError, match="truncated"):
        RscpItem.decode_all(battery.encode() + b"\1")


def test_answer_tag():
    """An answer has the same number as its request except for a single bit."""
    assert answer_tag(RscpTag.EMS_REQ_POWER_PV.value) == RscpTag.EMS_POWER_PV.value
    assert answer_tag(RscpTag.BAT_REQ_DATA.value) == RscpTag.BAT_DATA.value


def test_unknown_tag_does_not_break_the_answer():
    """A tag that pye3dc does not know is kept as it is."""
    unknown = struct.pack("<IBH", 0x03000ABC, RscpType.CString.value, 3) + b"new"
    known = RscpItem.decode(rscpEncode(BATTERY))
    data = RscpItem.container(
        known.tag, [RscpItem.decode(unknown), *known.children]
    ).encode()
    with pytest.raises(ValueError):
        rscpDecode(data)

    item = RscpItem.decode(data)

    assert item.encode() == data
    assert item.find(RscpTag.BAT_RSOC.value).value == 54.3
    assert item.as_dict()["value"][0] == {
        "tag": "0x03000ABC",
        "type": "CString",
        "value": "new",
    }


@pytest.mark.parametrize("length", [0, 1, 10, 25, 300, 5000])
def test_frame_size(length):
    """The size of a frame excludes the padding behind it."""
    content = RscpItem.plain(
        RscpTag.INFO_SW_RELEASE.value, RscpType.CString.value, "x" * length
    ).encode()
    frame = rscpFrame(content)
    padded = frame + b"\0" * (-len(frame) % 32)

    assert frame_size(padded) == frame_size(padded[:32]) == len(frame)
    assert frame_size(padded[:17]) is None
    assert rscpFrameDecode(padded[: frame_size(padded)])[0] == content
    with pytest.raises(ValueError):
        frame_size(b"\0" * 32)


@pytest.mark.parametrize(
    ("rscp_type", "raw", "value"),
    [
        (RscpType.Error.value, b"\x02\0\0\0", "RSCP_ERR_ACCESS_DENIED"),
        (RscpType.Error.value, b"\x63\0\0\0", "RSCP_ERR_0x63"),
        (RscpType.Float32.value, struct.pack("<f", float("nan")), None),
        (
            RscpType.Timestamp.value,
            struct.pack("<qi", 1767225600, 0),
            "2026-01-01T00:00:00+00:00",
        ),
        (RscpType.Timestamp.value, struct.pack("<qi", -9223372036854, 0), None),
        (0x77, b"\x01\x02", "0102"),
    ],
)
def test_special_values(rscp_type, raw, value):
    """Errors, invalid numbers, timestamps and unknown types can be serialized."""
    item = RscpItem(RscpTag.EMS_POWER_PV.value, rscp_type, raw)

    assert item.value == value
    assert item.error == (value if rscp_type == RscpType.Error.value else None)


@pytest.mark.parametrize("data", [b"", b"\0" * 5, struct.pack("<IBH", 1, 1, 50)])
def test_truncated_data_is_rejected(data):
    """Incomplete data raises a ValueError."""
    with pytest.raises(ValueError):
        RscpItem.decode(data)


def test_tags_can_be_given_by_name_or_number():
    """All notations lead to the same tag."""
    for tag in ("TAG_MYPV_REQ_LIST_DEVICES", "mypv_req_list_devices", "0x18200004"):
        assert parse_tag(tag) == RscpTag.MYPV_REQ_LIST_DEVICES.value
    assert parse_tag(0x18200004) == RscpTag.MYPV_REQ_LIST_DEVICES.value


@pytest.mark.parametrize(
    ("tag", "value", "expected"),
    [
        (
            "ems_req_power_pv",
            None,
            (RscpTag.EMS_REQ_POWER_PV, RscpType.NoneType, None),
        ),
        (
            "EMS_REQ_SET_BATTERY_TO_CAR_MODE",
            1,
            (RscpTag.EMS_REQ_SET_BATTERY_TO_CAR_MODE, RscpType.UChar8, 1),
        ),
        (
            "BAT_REQ_DATA",
            [{"tag": "BAT_INDEX", "value": 0}, {"tag": "BAT_REQ_RSOC"}],
            (
                RscpTag.BAT_REQ_DATA,
                RscpType.Container,
                [
                    (RscpTag.BAT_INDEX, RscpType.Uint16, 0),
                    (RscpTag.BAT_REQ_RSOC, RscpType.NoneType, None),
                ],
            ),
        ),
    ],
)
def test_build_request(tag, value, expected):
    """The data type is looked up, so that it does not have to be specified."""
    assert build_request(tag, None, value).encode() == rscpEncode(expected)


@pytest.mark.parametrize(
    ("tag", "rscp_type", "value"),
    [
        ("NO_SUCH_TAG", None, None),
        (True, None, None),
        (0x01FFFFF0, None, 5),
        ("EMS_REQ_POWER_PV", "Foo", 1),
        ("EMS_REQ_SET_BATTERY_TO_CAR_MODE", None, 256),
        ("EMS_REQ_SET_BATTERY_TO_CAR_MODE", None, 1.5),
        ("MYPV_DEVICE_ENABLED", None, "yes"),
        ("MYPV_DEVICE_BOOST_TEMPERATURE", None, float("inf")),
        ("BAT_REQ_DATA", None, 5),
        ("BAT_REQ_DATA", None, [{"value": 5}]),
        ("BAT_REQ_DATA", None, [{"tag": "BAT_INDEX", "x": 1}]),
    ],
)
def test_invalid_request_is_rejected(tag, rscp_type, value):
    """Unknown tags or types and unsuitable values are not sent."""
    with pytest.raises(ValueError):
        build_request(tag, rscp_type, value)


def test_base_namespace_is_detected():
    """Tags that could lock the user out are found at any level."""
    assert is_base_namespace(build_request("0x00000014", None, None))
    assert is_base_namespace(
        build_request("BAT_REQ_DATA", None, [{"tag": 5, "type": "Bool", "value": 1}])
    )
    assert not is_base_namespace(build_request("MYPV_REQ_LIST_DEVICES", None, None))


@pytest.mark.parametrize(
    ("tag", "value", "expected"),
    [
        ("MYPV_REQ_LIST_DEVICES", None, True),
        ("BAT_REQ_DATA", [{"tag": "BAT_INDEX", "value": 0}], True),
        ("SYS_REQ_SYSTEM_REBOOT", None, False),
        ("MYPV_REQ_FIND_DEVICES", None, False),
        ("EMS_REQ_START_MANUAL_CHARGE", 1000, False),
        ("EMS_REQ_SET_POWER", [{"tag": "EMS_REQ_SET_POWER_MODE", "value": 1}], False),
        ("WB_REQ_DATA", [{"tag": "WB_REQ_SET_EXTERN", "value": []}], False),
        ("0x01ABCDEF", None, False),
    ],
)
def test_commands_are_no_plain_queries(tag, value, expected):
    """Only requests that obviously read data are considered to be harmless."""
    assert is_plain_query(build_request(tag, None, value)) is expected
