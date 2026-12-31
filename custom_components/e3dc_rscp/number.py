"""E3DC Number platform."""

from collections.abc import Callable, Coroutine
from dataclasses import dataclass, replace
import logging
from typing import Any

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
    RestoreNumber,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.const import (
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfRatio,
)
from homeassistant.exceptions import HomeAssistantError

from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import E3DCCoordinator
from .setting_entity import (
    NUMBERS as SETTING_NUMBERS,
    WALLBOX_NUMBERS,
    SettingNumber,
    async_add_setting_entities,
)

_LOGGER = logging.getLogger(__name__)

# Installed capacities below this are not plausible, some units report 0 or Ah
# instead of Wh (see issue #45).
_MIN_PLAUSIBLE_CAPACITY_WH = 1000
_FALLBACK_MAX_EMERGENCY_POWER_RESERVE_WH = 100_000
# Limits for units that do not report their own ones
_FALLBACK_MAX_POWER_W = 30_000


@dataclass(slots=True, frozen=True)
class E3DCNumberEntityDescription(NumberEntityDescription):
    """Derived helper for advanced configs."""

    enabling_depends_on_wallbox: bool = False
    async_set_native_value_action: (
        Callable[[E3DCCoordinator, float], Coroutine[Any, Any, Any]] | None
    ) = None


def _max_emergency_power_reserve(data: dict[str, Any]) -> int:
    """Return the upper limit for the emergency power reserve in Wh."""
    if max_reserve := int(data.get("emergency-power-reserve-max") or 0):
        return max_reserve
    return _max_energy(data)


def _max_energy(data: dict[str, Any]) -> int:
    """Return the upper limit for energies that are stored in the battery in Wh."""
    capacity = int(data.get("system-battery-installed-capacity") or 0)
    if capacity >= _MIN_PLAUSIBLE_CAPACITY_WH:
        return capacity
    return _FALLBACK_MAX_EMERGENCY_POWER_RESERVE_WH


def _power_limit_descriptions(
    coordinator: E3DCCoordinator,
) -> tuple[E3DCNumberEntityDescription, ...]:
    """Return the limits of the operating range, setting one of them activates it."""
    data, specs = coordinator.data, coordinator.system_specs
    return tuple(
        E3DCNumberEntityDescription(
            key=key,
            translation_key=key,
            icon=icon,
            native_min_value=minimum,
            native_max_value=maximum or _FALLBACK_MAX_POWER_W,
            native_step=1,
            mode=NumberMode.BOX,
            device_class=NumberDeviceClass.POWER,
            entity_category=EntityCategory.CONFIG,
            native_unit_of_measurement=UnitOfPower.WATT,
            async_set_native_value_action=lambda coordinator, value, name=name: (
                coordinator.async_change_power_limits(used=True, **{name: int(value)})
            ),
        )
        for key, name, icon, minimum, maximum in (
            (
                "pset-limit-charge",
                "charge",
                "mdi:battery-arrow-up",
                0,
                data.get("system-battery-charge-max"),
            ),
            (
                "pset-limit-discharge",
                "discharge",
                "mdi:battery-arrow-down",
                0,
                data.get("system-battery-discharge-max"),
            ),
            (
                "pset-limit-discharge-minimum",
                "start",
                "mdi:battery-minus",
                specs.get("minStartDischargePower", 0),
                specs.get("maxStartDischargePower"),
            ),
        )
    )


def _target_descriptions(
    data: dict[str, Any],
) -> tuple[E3DCNumberEntityDescription, ...]:
    """Return the values which are used once a function is turned on."""
    return (
        E3DCNumberEntityDescription(
            key="manual-charge-target",
            translation_key="manual-charge-target",
            icon="mdi:battery-charging-medium",
            native_min_value=0,
            native_max_value=_max_energy(data),
            native_step=100,
            mode=NumberMode.BOX,
            device_class=NumberDeviceClass.ENERGY_STORAGE,
            native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
            async_set_native_value_action=lambda coordinator, value: (
                coordinator.async_set_manual_charge_target(int(value))
            ),
        ),
        E3DCNumberEntityDescription(
            key="power-target",
            translation_key="power-target",
            icon="mdi:flash",
            native_min_value=0,
            native_max_value=max(
                data.get("system-battery-charge-max") or 0,
                data.get("system-battery-discharge-max") or 0,
            )
            or _FALLBACK_MAX_POWER_W,
            native_step=100,
            mode=NumberMode.BOX,
            device_class=NumberDeviceClass.POWER,
            native_unit_of_measurement=UnitOfPower.WATT,
            async_set_native_value_action=lambda coordinator, value: (
                coordinator.async_set_power_target(int(value))
            ),
        ),
    )


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Initialize Number Platform."""
    assert isinstance(entry.unique_id, str)
    coordinator: E3DCCoordinator = hass.data[DOMAIN][entry.unique_id]
    entities: list[E3DCNumber] = []
    wallboxes_present = len(coordinator.wallboxes) > 0

    # All number entity descriptions (merge all here)
    NUMBER_DESCRIPTIONS: tuple[E3DCNumberEntityDescription, ...] = (
        E3DCNumberEntityDescription(
            key="battery-wallbox-discharge-limit",
            translation_key="battery-wallbox-discharge-limit",
            icon="mdi:battery-lock-open",
            native_min_value=0,
            native_max_value=100,
            native_step=1,
            device_class=NumberDeviceClass.BATTERY,
            entity_category=EntityCategory.CONFIG,
            native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
            enabling_depends_on_wallbox=True,
            async_set_native_value_action=lambda coordinator, value: (
                coordinator.async_set_battery_wallbox_discharge_limit(int(value))
            ),
        ),
        # Wallbox-specific numbers are still added per wallbox below
    )

    for description in NUMBER_DESCRIPTIONS:
        if getattr(description, "enabling_depends_on_wallbox", False):
            desc = replace(
                description, entity_registry_enabled_default=wallboxes_present
            )
            entities.append(E3DCNumber(coordinator, desc, entry.unique_id))
        else:
            entities.append(E3DCNumber(coordinator, description, entry.unique_id))

    entities.extend(
        E3DCNumber(coordinator, description, entry.unique_id)
        for description in _power_limit_descriptions(coordinator)
    )
    entities.extend(
        E3DCTargetNumber(coordinator, description, entry.unique_id)
        for description in _target_descriptions(coordinator.data)
    )

    # Add the emergency power reserve if the E3DC reports one.
    if coordinator.has_capability("emergency_power_reserve"):
        emergency_power_reserve_description = E3DCNumberEntityDescription(
            key="emergency-power-reserve",
            translation_key="emergency-power-reserve",
            icon="mdi:battery-lock",
            native_min_value=0,
            native_max_value=_max_emergency_power_reserve(coordinator.data),
            native_step=1,
            device_class=NumberDeviceClass.ENERGY_STORAGE,
            entity_category=EntityCategory.CONFIG,
            native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
            async_set_native_value_action=lambda coordinator, value: (
                coordinator.async_set_emergency_power_reserve(int(value))
            ),
        )
        entities.append(
            E3DCNumber(
                coordinator, emergency_power_reserve_description, entry.unique_id
            )
        )

    # Add Number descriptions for wallboxes
    for wallbox in coordinator.wallboxes:
        unique_id = wallbox["key"]
        wallbox_key = wallbox["key"]

        wallbox_charge_current_limit_description = E3DCNumberEntityDescription(
            key=f"{wallbox_key}-max-charge-current",
            translation_key="wallbox-max-charge-current",
            name="Wallbox Max Charge Current",
            icon="mdi:current-ac",
            native_min_value=wallbox["lowerCurrentLimit"],
            native_max_value=wallbox["upperCurrentLimit"],
            native_step=1,
            device_class=NumberDeviceClass.CURRENT,
            entity_category=EntityCategory.CONFIG,
            native_unit_of_measurement="A",
            async_set_native_value_action=lambda coordinator, value, index=wallbox["index"]: (
                coordinator.async_set_wallbox_max_charge_current(int(value), index)
            ),
        )
        entities.append(
            E3DCNumber(
                coordinator,
                wallbox_charge_current_limit_description,
                unique_id,
                wallbox["deviceInfo"],
            )
        )

    async_add_entities(entities)
    async_add_setting_entities(
        entry,
        coordinator,
        async_add_entities,
        SettingNumber,
        SETTING_NUMBERS,
        WALLBOX_NUMBERS,
    )


class E3DCNumber(CoordinatorEntity, NumberEntity):
    """Custom E3DC Number Implementation."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: E3DCCoordinator,
        description: E3DCNumberEntityDescription,
        uid: str,
        device_info: DeviceInfo | None = None,
    ) -> None:
        """Initialize the Number."""
        super().__init__(coordinator)
        self.coordinator: E3DCCoordinator = coordinator
        self.entity_description: E3DCNumberEntityDescription = description
        self._attr_value = self.coordinator.data.get(self.entity_description.key)
        self._attr_unique_id = f"{uid}_{description.key}"
        if device_info is not None:
            self._deviceInfo = device_info
        else:
            self._deviceInfo = self.coordinator.device_info()

    @property
    def native_value(self) -> float | None:
        """Return the current value."""
        return self._attr_value

    @callback
    def _handle_coordinator_update(self) -> None:
        """Process coordinator updates."""
        self._attr_value = self.coordinator.data.get(self.entity_description.key)
        self.async_write_ha_state()

    async def async_set_native_value(self, value: float) -> None:
        """Set the number value asynchronously."""
        if self.entity_description.async_set_native_value_action is not None:
            self._attr_value = value
            self.async_write_ha_state()
            try:
                await self.entity_description.async_set_native_value_action(
                    self.coordinator, value
                )
            except HomeAssistantError:
                self._handle_coordinator_update()
                raise

    @property
    def device_info(self) -> DeviceInfo:
        """Return the device information."""
        return self._deviceInfo


class E3DCTargetNumber(E3DCNumber, RestoreNumber):
    """Value that is only known to Home Assistant, so it has to be restored."""

    async def async_added_to_hass(self) -> None:
        """Restore the value which has been set before the last restart."""
        await super().async_added_to_hass()
        data, key = self.coordinator.data, self.entity_description.key
        last = await self.async_get_last_number_data()
        if last is not None and data.get(key) is None:
            data[key] = last.native_value
        self._attr_value = data.get(key)
