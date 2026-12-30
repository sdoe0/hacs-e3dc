"""Tests for reading and controlling my-PV heating elements through the E3DC."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest
from e3dc._rscpTags import RscpTag, RscpType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.e3dc_rscp import coordinator as coordinator_module
from custom_components.e3dc_rscp.const import (
    DOMAIN,
    SERVICE_MYPV_BOOST,
    SERVICE_MYPV_SET_WINDOW,
)
from custom_components.e3dc_rscp.diagnostics import _redact_mypv
from custom_components.e3dc_rscp.e3dc_proxy import (
    E3DCFeatureUnsupportedError,
    E3DCProxy,
)
from custom_components.e3dc_rscp.mypv import parse_devices
from custom_components.e3dc_rscp.mypv_entity import (
    BUTTONS,
    CONTROL_MODE,
    SENSORS,
    SWITCH,
    MyPvBoostButton,
    MyPvControlModeSelect,
    MyPvSensor,
    MyPvSwitch,
    async_add_mypv_entities,
)
from custom_components.e3dc_rscp.rscp_item import RscpItem, RscpRequestError
from custom_components.e3dc_rscp.services import async_setup_services
from custom_components.e3dc_rscp.utils import async_register_device

SERIAL = "1601502004210019"


def _item(tag: RscpTag, rscp_type: RscpType, value) -> RscpItem:
    if rscp_type == RscpType.Container:
        return RscpItem.container(tag.value, value)
    return RscpItem.plain(tag.value, rscp_type.value, value)


WINDOW = _item(
    RscpTag.MYPV_DEVICE_BOOST_ITEM,
    RscpType.Container,
    [
        _item(RscpTag.MYPV_DEVICE_BOOST_START, RscpType.Uint32, 21600),
        _item(RscpTag.MYPV_DEVICE_BOOST_STOP, RscpType.Uint32, 34200),
        _item(RscpTag.MYPV_DEVICE_BOOST_TEMPERATURE, RscpType.Float32, 45),
        _item(RscpTag.MYPV_DEVICE_BOOST_ACTIVE, RscpType.Bool, True),
        _item(RscpTag.MYPV_DEVICE_BOOST_WEEKDAYS, RscpType.Uint16, 0b0011111),
        _item(RscpTag.MYPV_DEVICE_BOOST_NAME, RscpType.CString, "Früh"),
    ],
)
ANSWER = _item(
    RscpTag.MYPV_RSP_LIST_DEVICES,
    RscpType.Container,
    [
        _item(
            RscpTag.MYPV_DEVICE,
            RscpType.Container,
            [
                _item(RscpTag.MYPV_DEVICE_SERIAL, RscpType.CString, SERIAL),
                _item(RscpTag.MYPV_DEVICE_ENABLED, RscpType.Bool, True),
                _item(RscpTag.MYPV_DEVICE_IP, RscpType.CString, "192.168.1.50"),
                _item(RscpTag.MYPV_DEVICE_TEMPERATURE_CURRENT, RscpType.Float32, 54.3),
                _item(RscpTag.MYPV_DEVICE_TEMPERATURE_MAXIMUM, RscpType.Float32, 60),
                _item(RscpTag.MYPV_DEVICE_POWER, RscpType.Float32, 1234.5),
                _item(RscpTag.MYPV_DEVICE_STATUS, RscpType.Uint16, 2),
                _item(RscpTag.MYPV_DEVICE_CONTROL_MODE, RscpType.UChar8, 64),
                _item(RscpTag.MYPV_DEVICE_BOOST_LIST, RscpType.Container, [WINDOW]),
            ],
        )
    ],
)
DEVICES = parse_devices(ANSWER)
WRITTEN = RscpItem(RscpTag.MYPV_RSP_WRITE_DEVICES.value)


def _turn_off(device):
    """Change a setting of a device."""
    return device.with_enabled(False)


async def _noop(*args, **kwargs) -> None:
    """Replace everything that is not under test."""


def _proxy(*answers) -> E3DCProxy:
    """Return a proxy whose requests have the given answers."""
    proxy = object.__new__(E3DCProxy)
    proxy.e3dc = MagicMock()
    proxy.e3dc.send_item.side_effect = answers
    return proxy


def test_proxy_reads_devices():
    """Devices are indexed by their serial number."""
    assert _proxy(ANSWER).get_mypv_devices() == DEVICES


def test_proxy_writes_changed_devices():
    """All devices are read right before and written as a whole."""
    proxy = _proxy(ANSWER, WRITTEN)

    proxy.change_mypv_device(SERIAL, _turn_off)

    request = proxy.e3dc.send_item.call_args.args[0]
    assert request.tag == RscpTag.MYPV_REQ_WRITE_DEVICES.value
    assert request.children == (_turn_off(DEVICES[SERIAL]).item,)


def test_proxy_writes_settings_only_if_necessary():
    """If the E3DC rejects the complete device, only its settings are written."""
    error = RscpRequestError(WRITTEN.tag, "RSCP_ERR_FORMAT")
    proxy = _proxy(ANSWER, error, WRITTEN)

    proxy.change_mypv_device(SERIAL, _turn_off)

    device = proxy.e3dc.send_item.call_args.args[0].children[0]
    assert device.find(RscpTag.MYPV_DEVICE_ENABLED.value).value is False
    assert device.find(RscpTag.MYPV_DEVICE_POWER.value) is None


@pytest.mark.parametrize(
    ("serial", "change", "message"),
    [
        ("0", _turn_off, "does not report"),
        (SERIAL, lambda device: device.with_window(2, {}), "1 time window"),
    ],
)
def test_proxy_rejects_impossible_changes(serial, change, message):
    """Nothing is written if a change cannot be made."""
    proxy = _proxy(ANSWER, WRITTEN)

    with pytest.raises(HomeAssistantError, match=message):
        proxy.change_mypv_device(serial, change)

    assert proxy.e3dc.send_item.call_count == 1


@pytest.mark.parametrize("devices", [DEVICES, {}])
async def test_probe_keeps_devices(coordinator, devices):
    """The devices are known right after setup, having none counts as supported."""
    coordinator.proxy.get_mypv_devices.return_value = devices

    await coordinator._async_detect_capabilities()

    coordinator.proxy.get_mypv_devices.assert_called_once_with(retries=0)
    assert coordinator.has_capability("mypv") is True
    assert coordinator.mypv_devices == devices


@pytest.fixture
def poll(coordinator, monkeypatch):
    """Return a coordinator that only polls the my-PV devices."""
    for name in dir(coordinator):
        if name.startswith("_load_and_process_") and not name.endswith("_mypv"):
            monkeypatch.setattr(coordinator, name, _noop)
    coordinator._capabilities["mypv"] = True
    return coordinator


async def test_unsupported_unit_is_not_polled(poll):
    """Units that do not know my-PV devices are not asked again."""
    poll.proxy.get_mypv_devices.side_effect = E3DCFeatureUnsupportedError("no")
    await poll._async_detect_capabilities()

    await poll._async_update_data()

    assert poll.capabilities["mypv"] is False
    assert poll.proxy.get_mypv_devices.call_count == 1


async def test_units_without_devices_are_rarely_polled(poll, monkeypatch):
    """Devices are searched every five minutes and polled each time from then on."""
    now = 1000.0
    monkeypatch.setattr("custom_components.e3dc_rscp.coordinator.time", lambda: now)
    read = poll.proxy.get_mypv_devices
    read.return_value = {}

    await poll._async_update_data()
    now += 290
    await poll._async_update_data()
    assert read.call_count == 1

    read.return_value = DEVICES
    now += 10
    await poll._async_update_data()
    now += 10
    await poll._async_update_data()
    assert read.call_count == 3
    assert poll.mypv_devices == DEVICES


async def test_devices_of_the_probe_are_polled_each_time(poll):
    """A failure of the very first poll does not delay the next one."""
    read = poll.proxy.get_mypv_devices
    read.side_effect = [DEVICES, HomeAssistantError("lost"), DEVICES]
    await poll._async_detect_capabilities()

    await poll._async_update_data()
    assert poll.mypv_devices == {}

    await poll._async_update_data()
    assert poll.mypv_devices == DEVICES


async def test_failed_poll_makes_devices_unavailable(poll):
    """No outdated values are shown and polling goes on."""
    poll.proxy.get_mypv_devices.side_effect = [
        DEVICES,
        HomeAssistantError("lost"),
        DEVICES,
    ]
    states = []
    for _ in range(3):
        await poll._async_update_data()
        states.append(poll.mypv_devices)

    assert states == [DEVICES, {}, DEVICES]


async def test_change_is_checked(coordinator, monkeypatch):
    """The settings are read until the change is in effect."""
    monkeypatch.setattr(coordinator_module.asyncio, "sleep", _noop)
    changed = {SERIAL: _turn_off(DEVICES[SERIAL])}
    coordinator.proxy.get_mypv_devices.side_effect = [DEVICES, changed]

    await coordinator.async_change_mypv_device(SERIAL, _turn_off)

    coordinator.proxy.change_mypv_device.assert_called_once_with(SERIAL, _turn_off)
    assert coordinator.mypv_devices == changed


async def test_change_without_effect_raises(coordinator, monkeypatch):
    """The user gets an error if the E3DC ignores a change."""
    monkeypatch.setattr(coordinator_module.asyncio, "sleep", _noop)
    coordinator.proxy.get_mypv_devices.return_value = DEVICES

    with pytest.raises(HomeAssistantError, match="did not take over"):
        await coordinator.async_change_mypv_device(SERIAL, _turn_off)

    assert coordinator._mypv_lock.locked() is False


@pytest.fixture
def mypv(coordinator):
    """Return a coordinator that knows a my-PV device."""
    coordinator._hub_device_id = "hub"
    coordinator.mypv_devices = dict(DEVICES)
    coordinator.async_change_mypv_device = AsyncMock()
    coordinator.async_boost_mypv_device = AsyncMock()
    return coordinator


def test_sensors(mypv):
    """Each sensor shows the corresponding value."""
    sensors = {
        description.key: MyPvSensor(mypv, SERIAL, description)
        for description in SENSORS
    }

    assert {key: sensor.native_value for key, sensor in sensors.items()} == {
        "temperature": 54.3,
        "temperature-max": 60.0,
        "power": 1234.5,
        "status": 2,
        "windows": 1,
    }
    assert sensors["windows"].extra_state_attributes == {
        "windows": DEVICES[SERIAL].windows
    }
    assert sensors["power"].unique_id == f"{mypv.uid}_mypv_{SERIAL}_power"
    assert sensors["power"].available is True

    mypv.mypv_devices = {}

    assert sensors["power"].available is False
    assert sensors["power"].native_value is None


async def test_controls(mypv):
    """Switch, selection and buttons change the corresponding setting."""
    device = DEVICES[SERIAL]
    switch = MyPvSwitch(mypv, SERIAL, SWITCH)
    select = MyPvControlModeSelect(mypv, SERIAL, CONTROL_MODE)
    assert switch.is_on is True
    assert select.current_option == "feed_in"
    assert select.options == ["feed_in", "curtailed", "no_surplus"]

    await switch.async_turn_off()
    assert mypv.async_change_mypv_device.call_args.args[1](device).enabled is False
    await select.async_select_option("no_surplus")
    changed = mypv.async_change_mypv_device.call_args.args[1](device)
    assert changed.control_mode == "no_surplus"

    for description in BUTTONS:
        await MyPvBoostButton(mypv, SERIAL, description).async_press()
    assert [call.args for call in mypv.async_boost_mypv_device.call_args_list] == [
        (SERIAL, 900),
        (SERIAL, 0),
    ]


def test_entities_of_new_devices_are_added():
    """Devices that show up later on get their entities without a restart."""
    coordinator = MagicMock(mypv_devices={})
    entry = MagicMock()
    added: list[str] = []

    async_add_mypv_entities(
        entry, coordinator, added.extend, lambda coordinator, serial: [serial]
    )
    assert added == []

    coordinator.mypv_devices[SERIAL] = DEVICES[SERIAL]
    update = coordinator.async_add_listener.call_args.args[0]
    update()
    update()
    assert added == [SERIAL]
    entry.async_on_unload.assert_called_once_with(
        coordinator.async_add_listener.return_value
    )


@pytest.fixture
async def device_ids(hass, config_entry, mypv) -> tuple[str, str]:
    """Register the actions and return the device IDs of the E3DC and the heater."""
    hub = dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={(DOMAIN, mypv.uid)}
    )
    mypv._hub_device_id = hub.id
    heater = async_register_device(
        hass, config_entry.entry_id, mypv.mypv_device_info(SERIAL)
    )
    hass.data[DOMAIN] = {mypv.uid: mypv}
    await async_setup_services(hass)
    return hub.id, heater


async def test_boost_action(hass, mypv, device_ids):
    """The duration is given in minutes and has a default."""
    for data in ({}, {"duration": 60}, {"duration": 0}):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_MYPV_BOOST,
            {"device_id": device_ids[1], **data},
            blocking=True,
        )

    assert [call.args for call in mypv.async_boost_mypv_device.call_args_list] == [
        (SERIAL, 900),
        (SERIAL, 3600),
        (SERIAL, 0),
    ]


async def test_time_window_action(hass, mypv, device_ids):
    """Only the given settings are changed."""
    await hass.services.async_call(
        DOMAIN,
        SERVICE_MYPV_SET_WINDOW,
        {
            "device_id": device_ids[1],
            "window": 1,
            "weekdays": ["sat", "sun"],
            "start": "07:30:00",
            "temperature": 50,
        },
        blocking=True,
    )

    serial, change = mypv.async_change_mypv_device.call_args.args
    assert serial == SERIAL
    assert change(DEVICES[SERIAL]).windows == [
        {
            **DEVICES[SERIAL].windows[0],
            "weekdays": ["sat", "sun"],
            "start": "07:30",
            "temperature": 50.0,
        }
    ]


async def test_actions_reject_unsuitable_input(hass, mypv, device_ids):
    """The user gets an error if the device or the settings are missing."""
    hub, heater = device_ids

    with pytest.raises(HomeAssistantError, match="no my-PV device"):
        await hass.services.async_call(
            DOMAIN, SERVICE_MYPV_BOOST, {"device_id": hub}, blocking=True
        )
    with pytest.raises(ServiceValidationError, match="at least one setting"):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_MYPV_SET_WINDOW,
            {"device_id": heater, "window": 1},
            blocking=True,
        )

    mypv.async_boost_mypv_device.assert_not_called()
    mypv.async_change_mypv_device.assert_not_called()


def test_diagnostics_do_not_contain_serial_number_and_ip():
    """Private data is redacted at any level, all other values are kept."""
    redacted = _redact_mypv(ANSWER.as_dict())

    text = str(redacted)
    assert SERIAL not in text
    assert "192.168.1.50" not in text
    assert text.count("<redacted>") == 2
    assert "1234.5" in text
