"""Tests for the model of my-PV heating elements."""

from __future__ import annotations

from datetime import time
import struct

import pytest
from e3dc._rscpLib import rscpEncode
from e3dc._rscpTags import RscpTag, RscpType

from custom_components.e3dc_rscp.mypv import (
    MyPvDevice,
    boost_request,
    parse_devices,
    write_request,
)
from custom_components.e3dc_rscp.rscp_item import RscpItem

SERIAL = "1601502004210019"


def _window(name, active, weekdays, start, stop, temperature):
    """Build a time window as reported by the E3DC."""
    return (
        RscpTag.MYPV_DEVICE_BOOST_ITEM,
        RscpType.Container,
        [
            (RscpTag.MYPV_DEVICE_BOOST_START, RscpType.Uint32, start),
            (RscpTag.MYPV_DEVICE_BOOST_STOP, RscpType.Uint32, stop),
            (RscpTag.MYPV_DEVICE_BOOST_TEMPERATURE, RscpType.Float32, temperature),
            (RscpTag.MYPV_DEVICE_BOOST_ACTIVE, RscpType.Bool, active),
            (RscpTag.MYPV_DEVICE_BOOST_WEEKDAYS, RscpType.Uint16, weekdays),
            (RscpTag.MYPV_DEVICE_BOOST_NAME, RscpType.CString, name),
        ],
    )


def _device(serial, mode=64):
    """Build a device as reported by the E3DC."""
    windows = [
        _window("Früh", True, 0b0011111, 21600, 34200, 45.0),
        _window("", False, 0b1100000, 0, 0, 50.0),
    ]
    return (
        RscpTag.MYPV_DEVICE,
        RscpType.Container,
        [
            (RscpTag.MYPV_DEVICE_SERIAL, RscpType.CString, serial),
            (RscpTag.MYPV_DEVICE_ENABLED, RscpType.Bool, True),
            (RscpTag.MYPV_DEVICE_IP, RscpType.CString, "192.168.1.50"),
            (RscpTag.MYPV_DEVICE_TEMPERATURE_CURRENT, RscpType.Float32, 54.3),
            (RscpTag.MYPV_DEVICE_TEMPERATURE_MAXIMUM, RscpType.Float32, 60.0),
            (RscpTag.MYPV_DEVICE_POWER, RscpType.Float32, 1234.5),
            (RscpTag.MYPV_DEVICE_STATUS, RscpType.Uint16, 2),
            (RscpTag.MYPV_DEVICE_CONTROL_MODE, RscpType.UChar8, mode),
            (RscpTag.MYPV_DEVICE_TYPE, RscpType.UChar8, 1),
            (RscpTag.MYPV_DEVICE_BOOST_LIST, RscpType.Container, windows),
        ],
    )


def _answer(*devices):
    """Encode the answer to MYPV_REQ_LIST_DEVICES using pye3dc."""
    return rscpEncode(
        (RscpTag.MYPV_RSP_LIST_DEVICES, RscpType.Container, list(devices))
    )


def _parse(*devices):
    """Return the devices of an answer."""
    return parse_devices(RscpItem.decode(_answer(*devices)))


def test_reported_values():
    """All values of a device are available."""
    device = _parse(_device(SERIAL, mode=80))[SERIAL]

    assert device.url == "http://192.168.1.50"
    assert device.enabled is True
    assert device.control_mode == "curtailed"
    assert device.temperature == 54.3
    assert device.temperature_max == 60.0
    assert device.power == 1234.5
    assert device.status == 2
    assert device.windows == [
        {
            "window": 1,
            "name": "Früh",
            "active": True,
            "weekdays": ["mon", "tue", "wed", "thu", "fri"],
            "start": "06:00",
            "stop": "09:30",
            "temperature": 45.0,
        },
        {
            "window": 2,
            "name": "",
            "active": False,
            "weekdays": ["sat", "sun"],
            "start": "00:00",
            "stop": "00:00",
            "temperature": 50.0,
        },
    ]


def test_missing_values():
    """Values that are not reported are unknown."""
    device = MyPvDevice(RscpItem.container(RscpTag.MYPV_DEVICE.value, []))

    assert parse_devices(RscpItem.container(0x18A00004, [device.item])) == {}
    assert (device.serial, device.url, device.power) == ("", None, None)
    assert (device.control_mode, device.control_modes) == (None, {})
    assert device.windows == []


@pytest.mark.parametrize(
    ("number", "name"),
    [
        (64, "feed_in"),
        (80, "curtailed"),
        (96, "no_surplus"),
        (2, "feed_in"),
        (1, "curtailed"),
        (0, "no_surplus"),
    ],
)
def test_control_modes(number, name):
    """The reported number decides which set of numbers is used for writing."""
    device = _parse(_device(SERIAL, mode=number))[SERIAL]

    assert device.control_mode == name
    assert device.control_modes[name] == number
    for other, value in device.control_modes.items():
        changed = device.with_control_mode(other)
        assert (changed.control_mode, changed.control_modes[other]) == (other, value)
        assert (value >= 64) is (number >= 64)


@pytest.mark.parametrize("number", [3, 65, 255])
def test_unknown_control_mode(number):
    """A number without known meaning is shown but no other mode is offered."""
    device = _parse(_device(SERIAL, mode=number))[SERIAL]

    assert device.control_mode == str(number)
    assert device.control_modes == {str(number): number}
    with pytest.raises(ValueError, match="feed_in"):
        device.with_control_mode("feed_in")


def test_only_the_changed_setting_is_written_differently():
    """All other bytes are sent back exactly as they have been read."""
    devices = _parse(_device("1", mode=0), _device("2", mode=1))
    devices["2"] = devices["2"].with_control_mode("feed_in")

    request = write_request(devices.values())

    assert request.tag == RscpTag.MYPV_REQ_WRITE_DEVICES.value
    assert RscpItem.container(0x18A00004, request.children).encode() == _answer(
        _device("1", mode=0), _device("2", mode=2)
    )


def test_unknown_tags_are_written_back():
    """Settings introduced by a new firmware are not lost."""
    unknown = struct.pack("<IBH", 0x18000ABC, RscpType.CString.value, 3) + b"new"
    known = _parse(_device(SERIAL))[SERIAL].item
    device = MyPvDevice(
        RscpItem.container(known.tag, [*known.children, RscpItem.decode(unknown)])
    )

    assert unknown in write_request([device.with_enabled(False)]).encode()


def test_measurements_can_be_left_out():
    """The second attempt of writing contains settings only."""
    device = _parse(_device(SERIAL))[SERIAL]

    request = write_request([device], with_measurements=False)

    assert [child["tag"] for child in request.children[0].as_dict()["value"]] == [
        "MYPV_DEVICE_SERIAL",
        "MYPV_DEVICE_ENABLED",
        "MYPV_DEVICE_IP",
        "MYPV_DEVICE_CONTROL_MODE",
        "MYPV_DEVICE_TYPE",
        "MYPV_DEVICE_BOOST_LIST",
    ]


def test_change_time_window():
    """Only the given settings of the given window are changed."""
    device = _parse(_device(SERIAL))[SERIAL]
    settings = {
        "active": True,
        "weekdays": ["mon", "sun", "mon"],
        "start": time(20, 0),
        "temperature": 47.5,
    }

    changed = device.with_window(2, settings)

    assert changed.windows == [
        device.windows[0],
        {
            **device.windows[1],
            "active": True,
            "weekdays": ["mon", "sun"],
            "start": "20:00",
            "temperature": 47.5,
        },
    ]


@pytest.mark.parametrize("number", [0, 3])
def test_missing_time_window(number):
    """Windows can neither be added nor addressed by a wrong number."""
    device = _parse(_device(SERIAL))[SERIAL]

    with pytest.raises(ValueError, match="2 time window"):
        device.with_window(number, {"active": True})


def test_effect_of_a_change_can_be_checked():
    """A change is in effect if applying it again alters nothing."""
    device = _parse(_device(SERIAL))[SERIAL]

    for change in (
        lambda device: device.with_enabled(False),
        lambda device: device.with_control_mode("no_surplus"),
        lambda device: device.with_window(1, {"stop": time(10, 15)}),
    ):
        assert not device.has_change(change)
        assert change(device).has_change(change)
    assert not device.has_change(lambda device: device.with_window(3, {}))


def test_boost_request():
    """The request consists of serial number and duration."""
    expected = (
        RscpTag.MYPV_REQ_INSTANT_BOOST,
        RscpType.Container,
        [
            (
                RscpTag.MYPV_DEVICE,
                RscpType.Container,
                [
                    (RscpTag.MYPV_DEVICE_SERIAL, RscpType.CString, SERIAL),
                    (RscpTag.MYPV_DEVICE_TIMESPAN_IBOOST, RscpType.Uint32, 900),
                ],
            )
        ],
    )

    assert boost_request(SERIAL, 900).encode() == rscpEncode(expected)
