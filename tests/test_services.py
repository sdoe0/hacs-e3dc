"""Tests for resolving devices and sending telegrams by actions."""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.e3dc_rscp.const import (
    DOMAIN,
    SERVICE_DELETE_IDLE_PERIOD,
    SERVICE_SEND_TELEGRAM,
    SERVICE_SET_IDLE_PERIOD,
)
from custom_components.e3dc_rscp.idle_periods import IdlePeriod, IdlePeriods
from custom_components.e3dc_rscp.rscp_item import RscpItem, build_request
from custom_components.e3dc_rscp.services import (
    _resolve_device_id,
    async_setup_services,
)


@pytest.fixture
async def device_id(hass, config_entry, coordinator) -> str:
    """Register the actions and return the device ID of the E3DC."""
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id, identifiers={(DOMAIN, coordinator.uid)}
    )
    hass.data[DOMAIN] = {coordinator.uid: coordinator}
    await async_setup_services(hass)
    return device.id


async def test_reloaded_entry_gets_new_coordinator(hass, coordinator, device_id):
    """Actions must not use the coordinator from before a reload."""
    assert _resolve_device_id(hass, device_id) is coordinator

    reloaded = object()
    hass.data[DOMAIN][coordinator.uid] = reloaded

    assert _resolve_device_id(hass, device_id) is reloaded


async def test_other_devices_are_rejected(hass, config_entry, device_id):
    """Devices without a coordinator lead to an understandable error."""
    module = dr.async_get(hass).async_get_or_create(
        config_entry_id=config_entry.entry_id,
        identifiers={(DOMAIN, "test-e3dc-uid-battery-0-1")},
    )

    with pytest.raises(HomeAssistantError, match="is no E3DC"):
        _resolve_device_id(hass, module.id)


async def _send_telegram(hass, device_id, **data):
    """Call the action and return its response."""
    return await hass.services.async_call(
        DOMAIN,
        SERVICE_SEND_TELEGRAM,
        {"device_id": device_id, **data},
        blocking=True,
        return_response=True,
    )


async def test_query_returns_the_answer(hass, coordinator, device_id):
    """Queries are sent without further confirmation."""
    answer = {"tag": "EMS_POWER_PV", "type": "Int32", "value": 4200}
    coordinator.proxy.send_telegram.return_value = answer

    response = await _send_telegram(hass, device_id, tag="EMS_REQ_POWER_PV")

    assert response == answer
    coordinator.proxy.send_telegram.assert_called_once_with(RscpItem(0x01000001))


async def test_commands_need_confirmation(hass, coordinator, device_id):
    """Everything but queries is only sent if the user allows it."""
    command = {"tag": "EMS_REQ_SET_BATTERY_TO_CAR_MODE", "value": 1}
    coordinator.proxy.send_telegram.return_value = {}

    with pytest.raises(ServiceValidationError, match="allow_write"):
        await _send_telegram(hass, device_id, **command)
    coordinator.proxy.send_telegram.assert_not_called()

    await _send_telegram(hass, device_id, allow_write=True, **command)
    coordinator.proxy.send_telegram.assert_called_once_with(
        build_request(command["tag"], None, command["value"])
    )


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"tag": "0x00000014"}, "namespace RSCP"),
        ({"tag": "NO_SUCH_TAG"}, "unknown RSCP tag"),
        ({"tag": "EMS_REQ_POWER_PV", "type": "Foo", "value": 1}, "data type"),
    ],
)
async def test_invalid_telegrams_are_rejected(
    hass, coordinator, device_id, data, message
):
    """Dangerous and invalid telegrams are not sent, even if writing is allowed."""
    with pytest.raises(ServiceValidationError, match=message):
        await _send_telegram(hass, device_id, allow_write=True, **data)

    coordinator.proxy.send_telegram.assert_not_called()


async def test_idle_period_is_created_and_changed(hass, coordinator, device_id):
    """Only the given settings are changed if there is a period with this name."""
    coordinator.async_change_idle_periods = AsyncMock()
    periods: tuple[IdlePeriod, ...] = ()

    for settings in (
        {"type": "discharge", "start": "22:00:00", "stop": "06:00:00"},
        {"weekdays": ["mon"], "active": False},
    ):
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_IDLE_PERIOD,
            {"device_id": device_id, "name": "Nacht", **settings},
            blocking=True,
        )
        change = coordinator.async_change_idle_periods.call_args.args[0]
        periods = change(IdlePeriods(periods, 2))

    assert periods == (IdlePeriod(1, False, 1, 79200, 21600, "Nacht"),)


async def test_idle_period_is_deleted(hass, coordinator, device_id):
    """Either the name or the number is necessary."""
    coordinator.async_change_idle_periods = AsyncMock()
    night = IdlePeriod(1, True, 127, 79200, 21600, "Nacht")
    noon = IdlePeriod(1, True, 127, 43200, 46800)

    async def delete(**data) -> tuple[IdlePeriod, ...]:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_DELETE_IDLE_PERIOD,
            {"device_id": device_id, **data},
            blocking=True,
        )
        change = coordinator.async_change_idle_periods.call_args.args[0]
        return change(IdlePeriods((noon, night), 2))

    assert await delete(name="Nacht") == (noon,)
    assert await delete(number=1) == (night,)
    with pytest.raises(ServiceValidationError, match="name or number"):
        await delete()
