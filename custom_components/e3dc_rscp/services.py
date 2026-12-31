"""Main Service interfaces, acts as proxy for actual execution."""

import logging
from typing import Any

import voluptuous as vol

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.device_registry import (
    DeviceEntry,
    DeviceRegistry,
    async_get,
)
from .const import (
    DOMAIN,
    SERVICE_SET_POWER_LIMITS,
    SERVICE_CLEAR_POWER_LIMITS,
    SERVICE_MANUAL_CHARGE,
    SERVICE_SET_WALLBOX_MAX_CHARGE_CURRENT,
    SERVICE_SET_POWER_MODE,
    SERVICE_MYPV_BOOST,
    SERVICE_MYPV_SET_WINDOW,
    SERVICE_SET_IDLE_PERIOD,
    SERVICE_DELETE_IDLE_PERIOD,
    SERVICE_SEND_TELEGRAM,
    SetPowerMode,
)
from .coordinator import E3DCCoordinator
from .idle_periods import LOCKS, with_named_period, without_period
from .rscp_item import build_request, is_base_namespace, is_plain_query

_LOGGER = logging.getLogger(__name__)

ATTR_DEVICEID = "device_id"
ATTR_MAX_CHARGE = "max_charge"
ATTR_MAX_DISCHARGE = "max_discharge"
ATTR_CHARGE_AMOUNT = "charge_amount"
ATTR_MAX_CHARGE_CURRENT = "max_charge_current"
ATTR_POWER_MODE = "power_mode"
ATTR_POWER_VALUE = "power_value"
ATTR_DURATION = "duration"
ATTR_WINDOW = "window"
ATTR_ACTIVE = "active"
ATTR_WEEKDAYS = "weekdays"
ATTR_START = "start"
ATTR_STOP = "stop"
ATTR_TEMPERATURE = "temperature"
ATTR_NAME = "name"
ATTR_NUMBER = "number"
ATTR_TAG = "tag"
ATTR_TYPE = "type"
ATTR_VALUE = "value"
ATTR_ALLOW_WRITE = "allow_write"

SCHEMA_CLEAR_POWER_LIMITS = vol.Schema(
    {
        vol.Required(ATTR_DEVICEID): str,
    }
)

SCHEMA_SET_POWER_LIMITS = vol.Schema(
    {
        vol.Required(ATTR_DEVICEID): str,
        vol.Optional(ATTR_MAX_CHARGE): vol.All(int, vol.Range(min=0)),
        vol.Optional(ATTR_MAX_DISCHARGE): vol.All(int, vol.Range(min=0)),
    }
)

SCHEMA_SET_WALLBOX_MAX_CHARGE_CURRENT = vol.Schema(
    {
        vol.Required(ATTR_DEVICEID): str,
        vol.Optional(ATTR_MAX_CHARGE_CURRENT): vol.All(int, vol.Range(min=0)),
    }
)

SCHEMA_MANUAL_CHARGE = vol.Schema(
    {
        vol.Required(ATTR_DEVICEID): str,
        vol.Optional(ATTR_CHARGE_AMOUNT): vol.All(int, vol.Range(min=0)),
    }
)


SCHEMA_SET_POWER_MODE = vol.Schema(
    {
        vol.Required(ATTR_DEVICEID): str,
        vol.Required(ATTR_POWER_MODE): vol.All(str),
        vol.Optional(ATTR_POWER_VALUE): vol.All(int, vol.Range(min=0)),
    }
)

SCHEMA_MYPV_BOOST = vol.Schema(
    {
        vol.Required(ATTR_DEVICEID): str,
        vol.Optional(ATTR_DURATION, default=15): vol.All(
            int, vol.Range(min=0, max=240)
        ),
    }
)

SCHEMA_MYPV_SET_WINDOW = vol.Schema(
    {
        vol.Required(ATTR_DEVICEID): str,
        vol.Required(ATTR_WINDOW): vol.All(int, vol.Range(min=1)),
        vol.Optional(ATTR_ACTIVE): cv.boolean,
        vol.Optional(ATTR_WEEKDAYS): cv.weekdays,
        vol.Optional(ATTR_START): cv.time,
        vol.Optional(ATTR_STOP): cv.time,
        # The portal of E3DC has the same limits
        vol.Optional(ATTR_TEMPERATURE): vol.All(
            vol.Coerce(float), vol.Range(min=35, max=65)
        ),
    }
)

SCHEMA_SET_IDLE_PERIOD = vol.Schema(
    {
        vol.Required(ATTR_DEVICEID): str,
        vol.Required(ATTR_NAME): vol.All(str, vol.Length(min=1)),
        vol.Optional(ATTR_TYPE): vol.In(LOCKS),
        vol.Optional(ATTR_ACTIVE): cv.boolean,
        vol.Optional(ATTR_WEEKDAYS): cv.weekdays,
        vol.Optional(ATTR_START): cv.time,
        vol.Optional(ATTR_STOP): cv.time,
    }
)

SCHEMA_DELETE_IDLE_PERIOD = vol.Schema(
    {
        vol.Required(ATTR_DEVICEID): str,
        vol.Exclusive(ATTR_NAME, "period"): vol.All(str, vol.Length(min=1)),
        vol.Exclusive(ATTR_NUMBER, "period"): vol.All(int, vol.Range(min=1)),
    }
)

SCHEMA_SEND_TELEGRAM = vol.Schema(
    {
        vol.Required(ATTR_DEVICEID): str,
        vol.Required(ATTR_TAG): vol.Any(int, str),
        vol.Optional(ATTR_TYPE): str,
        vol.Optional(ATTR_VALUE): cv.match_all,
        vol.Optional(ATTR_ALLOW_WRITE, default=False): cv.boolean,
    }
)


async def async_setup_services(hass: HomeAssistant) -> None:
    """Central hook to register all services, called by component setup."""

    # hass.services.register(DOMAIN, "servicename", lambda, schema)
    async def async_call_set_power_limits(call: ServiceCall) -> None:
        await _async_set_power_limits(hass, call)

    hass.services.async_register(
        domain=DOMAIN,
        service=SERVICE_SET_POWER_LIMITS,
        service_func=async_call_set_power_limits,
        schema=SCHEMA_SET_POWER_LIMITS,
    )

    async def async_call_clear_power_limits(call: ServiceCall) -> None:
        await _async_clear_power_limits(hass, call)

    hass.services.async_register(
        domain=DOMAIN,
        service=SERVICE_CLEAR_POWER_LIMITS,
        service_func=async_call_clear_power_limits,
        schema=SCHEMA_CLEAR_POWER_LIMITS,
    )

    async def async_call_manual_charge(call: ServiceCall) -> None:
        await _async_manual_charge(hass, call)

    hass.services.async_register(
        domain=DOMAIN,
        service=SERVICE_MANUAL_CHARGE,
        service_func=async_call_manual_charge,
        schema=SCHEMA_MANUAL_CHARGE,
    )

    async def async_call_set_wallbox_max_charge_current(call: ServiceCall) -> None:
        await _async_set_wallbox_max_charge_current(hass, call)

    hass.services.async_register(
        domain=DOMAIN,
        service=SERVICE_SET_WALLBOX_MAX_CHARGE_CURRENT,
        service_func=async_call_set_wallbox_max_charge_current,
        schema=SCHEMA_SET_WALLBOX_MAX_CHARGE_CURRENT,
    )

    # hass.services.register(DOMAIN, "servicename", lambda, schema)
    async def async_call_set_power_mode(call: ServiceCall) -> None:
        await _async_set_power_mode(hass, call)

    hass.services.async_register(
        domain=DOMAIN,
        service=SERVICE_SET_POWER_MODE,
        service_func=async_call_set_power_mode,
        schema=SCHEMA_SET_POWER_MODE,
    )

    async def async_call_mypv_boost(call: ServiceCall) -> None:
        await _async_mypv_boost(hass, call)

    hass.services.async_register(
        domain=DOMAIN,
        service=SERVICE_MYPV_BOOST,
        service_func=async_call_mypv_boost,
        schema=SCHEMA_MYPV_BOOST,
    )

    async def async_call_mypv_set_window(call: ServiceCall) -> None:
        await _async_mypv_set_window(hass, call)

    hass.services.async_register(
        domain=DOMAIN,
        service=SERVICE_MYPV_SET_WINDOW,
        service_func=async_call_mypv_set_window,
        schema=SCHEMA_MYPV_SET_WINDOW,
    )

    async def async_call_set_idle_period(call: ServiceCall) -> None:
        await _async_set_idle_period(hass, call)

    hass.services.async_register(
        domain=DOMAIN,
        service=SERVICE_SET_IDLE_PERIOD,
        service_func=async_call_set_idle_period,
        schema=SCHEMA_SET_IDLE_PERIOD,
    )

    async def async_call_delete_idle_period(call: ServiceCall) -> None:
        await _async_delete_idle_period(hass, call)

    hass.services.async_register(
        domain=DOMAIN,
        service=SERVICE_DELETE_IDLE_PERIOD,
        service_func=async_call_delete_idle_period,
        schema=SCHEMA_DELETE_IDLE_PERIOD,
    )

    async def async_call_send_telegram(call: ServiceCall) -> ServiceResponse:
        return await _async_send_telegram(hass, call)

    hass.services.async_register(
        domain=DOMAIN,
        service=SERVICE_SEND_TELEGRAM,
        service_func=async_call_send_telegram,
        schema=SCHEMA_SEND_TELEGRAM,
        supports_response=SupportsResponse.OPTIONAL,
    )


def _resolve_device_id(hass: HomeAssistant, devid: str) -> E3DCCoordinator:
    """Resolve a device ID to its coordinator."""
    dev_reg: DeviceRegistry = async_get(hass)
    dev: DeviceEntry | None = dev_reg.async_get(devid)
    if dev is None:
        raise HomeAssistantError(f"Unknown device ID {devid}.")

    identifier: tuple[str, str]
    uid: str | None = None

    # Follow the via device and make it the new device if it is an E3DC
    if dev.via_device_id is not None:
        via_dev = dev_reg.async_get(dev.via_device_id)
        if via_dev is None:
            raise HomeAssistantError(f"Invalid via Device ID {devid}.")
        if any(identifier[0] == DOMAIN for identifier in via_dev.identifiers):
            dev = via_dev

    for identifier in dev.identifiers:
        domain: str = identifier[0]
        if domain == DOMAIN:
            uid = identifier[1]
            break

    # Coordinators must not be cached, they are replaced if the entry is reloaded.
    coordinator: E3DCCoordinator | None = hass.data[DOMAIN].get(uid)
    if coordinator is None:
        raise HomeAssistantError(f"Device {devid} is no E3DC.")
    return coordinator


def _resolve_wallbox_id(hass: HomeAssistant, devid: str) -> int | None:
    """Resolve a device ID to its wallbox ID."""

    # Get the coordinator
    coordinator: E3DCCoordinator = _resolve_device_id(hass, devid)

    # Get the wallbox Index
    dev_reg: DeviceRegistry = async_get(hass)
    dev: DeviceEntry | None = dev_reg.async_get(devid)
    if dev is None:
        raise HomeAssistantError(
            f"{SERVICE_SET_WALLBOX_MAX_CHARGE_CURRENT}: Unkown device ID {devid}."
        )
    for wallbox in coordinator.wallboxes:
        if wallbox["key"] == list(dev.identifiers)[0][1]:
            return wallbox["index"]

    raise HomeAssistantError(
        f"{SERVICE_SET_WALLBOX_MAX_CHARGE_CURRENT}: Could not find a Wallbox Index for device ID {devid}."
    )


def _resolve_mypv_serial(hass: HomeAssistant, devid: str) -> str:
    """Resolve a device ID to the serial number of its my-PV device."""
    coordinator: E3DCCoordinator = _resolve_device_id(hass, devid)
    dev = async_get(hass).async_get(devid)
    if dev is not None:
        for serial in coordinator.mypv_devices:
            if coordinator.mypv_identifier(serial) in dev.identifiers:
                return serial

    raise HomeAssistantError(
        f"Device {devid} is no my-PV device or it is not available at the moment."
    )


async def _async_set_wallbox_max_charge_current(
    hass: HomeAssistant, call: ServiceCall
) -> None:
    """Extract service information and relay to coordinator."""

    coordinator: E3DCCoordinator = _resolve_device_id(
        hass, call.data.get(ATTR_DEVICEID)
    )

    wallbox_index: int | None = _resolve_wallbox_id(hass, call.data.get(ATTR_DEVICEID))

    if wallbox_index is None:
        raise ServiceValidationError(
            f"{SERVICE_SET_WALLBOX_MAX_CHARGE_CURRENT}: Service needs to be executed for a E3DC Wallbox!"
        )
    max_charge_current: int | None = call.data.get(ATTR_MAX_CHARGE_CURRENT)
    if max_charge_current is None:
        raise ServiceValidationError(
            f"{SERVICE_SET_WALLBOX_MAX_CHARGE_CURRENT}: Need to set {ATTR_MAX_CHARGE_CURRENT}"
        )
    await coordinator.async_set_wallbox_max_charge_current(
        current=max_charge_current, wallbox_index=wallbox_index
    )


async def _async_set_power_limits(hass: HomeAssistant, call: ServiceCall) -> None:
    """Extract service information and relay to coordinator."""
    coordinator: E3DCCoordinator = _resolve_device_id(
        hass, call.data.get(ATTR_DEVICEID)
    )
    max_charge: int | None = call.data.get(ATTR_MAX_CHARGE)
    max_discharge: int | None = call.data.get(ATTR_MAX_DISCHARGE)
    if max_charge is None and max_discharge is None:
        raise ServiceValidationError(
            f"{SERVICE_SET_POWER_LIMITS}: Need to set at least one of {ATTR_MAX_CHARGE} or {ATTR_MAX_DISCHARGE}"
        )
    await coordinator.async_set_power_limits(
        max_charge=max_charge, max_discharge=max_discharge
    )


async def _async_clear_power_limits(hass: HomeAssistant, call: ServiceCall) -> None:
    """Extract service information and relay to coordinator."""
    coordinator: E3DCCoordinator = _resolve_device_id(
        hass, call.data.get(ATTR_DEVICEID)
    )
    await coordinator.async_clear_power_limits()


async def _async_manual_charge(hass: HomeAssistant, call: ServiceCall) -> None:
    """Extract service information and relay to coordinator."""
    coordinator: E3DCCoordinator = _resolve_device_id(
        hass, call.data.get(ATTR_DEVICEID)
    )
    charge_amount: int = call.data.get(ATTR_CHARGE_AMOUNT)
    await coordinator.async_manual_charge(charge_amount_wh=charge_amount)


async def _async_set_power_mode(hass: HomeAssistant, call: ServiceCall) -> None:
    """Extract service information and relay to coordinator."""
    coordinator: E3DCCoordinator = _resolve_device_id(
        hass, call.data.get(ATTR_DEVICEID)
    )
    power_mode: str | None = call.data.get(ATTR_POWER_MODE)
    power_value: int | None = call.data.get(ATTR_POWER_VALUE)

    power_mode_enum: SetPowerMode | None = SetPowerMode.get_enum(power_mode)

    if power_mode_enum is None:
        raise ServiceValidationError(
            f"{SERVICE_SET_POWER_MODE}: Need to set at least one mode"
        )
    if (
        power_mode_enum == SetPowerMode.CHARGE
        or power_mode_enum == SetPowerMode.CHARGE_GRID
        or power_mode_enum == SetPowerMode.DISCHARGE
    ) and (power_value is None or power_value <= 0):
        raise ServiceValidationError(
            f"{SERVICE_SET_POWER_MODE}: must be called with a value above zero for {power_mode}."
        )

    if power_mode_enum == SetPowerMode.NORMAL or power_mode_enum == SetPowerMode.IDLE:
        power_value = None

    await coordinator.async_set_power_mode(mode=power_mode_enum, value=power_value)


async def _async_mypv_boost(hass: HomeAssistant, call: ServiceCall) -> None:
    """Extract service information and relay to coordinator."""
    coordinator: E3DCCoordinator = _resolve_device_id(hass, call.data[ATTR_DEVICEID])
    serial: str = _resolve_mypv_serial(hass, call.data[ATTR_DEVICEID])
    await coordinator.async_boost_mypv_device(serial, call.data[ATTR_DURATION] * 60)


async def _async_mypv_set_window(hass: HomeAssistant, call: ServiceCall) -> None:
    """Extract service information and relay to coordinator."""
    coordinator: E3DCCoordinator = _resolve_device_id(hass, call.data[ATTR_DEVICEID])
    serial: str = _resolve_mypv_serial(hass, call.data[ATTR_DEVICEID])

    settings: dict[str, Any] = {
        name: call.data[name]
        for name in (
            ATTR_ACTIVE,
            ATTR_WEEKDAYS,
            ATTR_START,
            ATTR_STOP,
            ATTR_TEMPERATURE,
        )
        if name in call.data
    }
    if not settings:
        raise ServiceValidationError(
            f"{SERVICE_MYPV_SET_WINDOW}: Need to change at least one setting"
        )

    window: int = call.data[ATTR_WINDOW]
    await coordinator.async_change_mypv_device(
        serial, lambda device: device.with_window(window, settings)
    )


async def _async_set_idle_period(hass: HomeAssistant, call: ServiceCall) -> None:
    """Extract service information and relay to coordinator."""
    coordinator: E3DCCoordinator = _resolve_device_id(hass, call.data[ATTR_DEVICEID])
    settings: dict[str, Any] = {
        name: call.data[name]
        for name in (ATTR_TYPE, ATTR_ACTIVE, ATTR_WEEKDAYS, ATTR_START, ATTR_STOP)
        if name in call.data
    }
    await coordinator.async_change_idle_periods(
        lambda current: with_named_period(current, call.data[ATTR_NAME], settings)
    )


async def _async_delete_idle_period(hass: HomeAssistant, call: ServiceCall) -> None:
    """Extract service information and relay to coordinator."""
    coordinator: E3DCCoordinator = _resolve_device_id(hass, call.data[ATTR_DEVICEID])
    name: str = call.data.get(ATTR_NAME, "")
    number: int | None = call.data.get(ATTR_NUMBER)
    if not name and number is None:
        raise ServiceValidationError(
            f"{SERVICE_DELETE_IDLE_PERIOD}: Need to set {ATTR_NAME} or {ATTR_NUMBER}"
        )
    await coordinator.async_change_idle_periods(
        lambda current: without_period(current.periods, number, name)
    )


async def _async_send_telegram(
    hass: HomeAssistant, call: ServiceCall
) -> ServiceResponse:
    """Check the telegram, relay it to the coordinator and return the answer."""
    coordinator: E3DCCoordinator = _resolve_device_id(hass, call.data[ATTR_DEVICEID])
    try:
        request = build_request(
            call.data[ATTR_TAG], call.data.get(ATTR_TYPE), call.data.get(ATTR_VALUE)
        )
    except ValueError as ex:
        raise ServiceValidationError(f"{SERVICE_SEND_TELEGRAM}: {ex}") from ex

    if is_base_namespace(request):
        raise ServiceValidationError(
            f"{SERVICE_SEND_TELEGRAM}: Tags of the namespace RSCP are not allowed, they "
            "could lock you out of your E3DC"
        )
    if not call.data[ATTR_ALLOW_WRITE] and not is_plain_query(request):
        raise ServiceValidationError(
            f"{SERVICE_SEND_TELEGRAM}: This does not look like a mere query, set "
            f"{ATTR_ALLOW_WRITE} if you really want to send it"
        )
    return await coordinator.async_send_telegram(request)
