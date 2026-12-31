"""Entities for the settings of the E3DC and its wallboxes, see settings.py."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Final

from homeassistant.components.number import (
    NumberDeviceClass,
    NumberEntity,
    NumberEntityDescription,
    NumberMode,
)
from homeassistant.components.select import SelectEntity, SelectEntityDescription
from homeassistant.components.switch import SwitchEntity, SwitchEntityDescription
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfEnergy,
    UnitOfPower,
    UnitOfRatio,
    UnitOfTime,
)
from homeassistant.core import callback
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import E3DCCoordinator, E3DCWallbox

# Phases which the portal offers for the different types of wallboxes
_PHASES: Final[dict[int, tuple[str, ...]]] = {
    1: ("1", "3"),
    2: ("1", "2", "3"),
    5: ("3",),
    6: ("1", "3"),
    8: ("1", "3"),
}

# These settings only make sense if there is a wallbox.
_WALLBOX_REQUIRED: Final = (
    "battery-before-car-soc",
    "emergency-wallbox-allowed",
    "emergency-wallbox-energy",
    "emergency-wallbox-max-power",
    "emergency-wallbox-min-power",
)


@dataclass(frozen=True, kw_only=True)
class SettingNumberEntityDescription(NumberEntityDescription):
    """Describes a number, its limits may depend on the E3DC or the wallbox."""

    limits_fn: (
        Callable[[E3DCCoordinator, E3DCWallbox | None], tuple[float, float]] | None
    ) = None


@dataclass(frozen=True, kw_only=True)
class SettingSelectEntityDescription(SelectEntityDescription):
    """Describes a selection, each option stands for a number."""

    numbers: dict[str, int]


def _reserve_limits(
    coordinator: E3DCCoordinator, _wallbox: E3DCWallbox | None
) -> tuple[float, float]:
    """Return the limits of an energy that is part of the emergency power reserve."""
    return 0, coordinator.data.get("emergency-power-reserve-max") or 100_000


def _current_limits(
    _coordinator: E3DCCoordinator, wallbox: E3DCWallbox | None
) -> tuple[float, float]:
    """Return the limits of the charge current of a wallbox."""
    if wallbox is None:
        return 6, 32
    return wallbox["lowerCurrentLimit"], wallbox["upperCurrentLimit"]


SWITCHES: Final[tuple[SwitchEntityDescription, ...]] = (
    SwitchEntityDescription(
        key="idle-periods-enabled",
        translation_key="idle-periods-enabled",
        icon="mdi:calendar-lock",
        entity_category=EntityCategory.CONFIG,
    ),
    SwitchEntityDescription(
        key="price-charging-enabled",
        translation_key="price-charging-enabled",
        icon="mdi:cash-clock",
        entity_category=EntityCategory.CONFIG,
    ),
    *(
        SwitchEntityDescription(
            key=f"price-charging-month-{month}",
            translation_key="price-charging-month",
            translation_placeholders={"month": str(month)},
            icon="mdi:calendar-month",
            entity_category=EntityCategory.CONFIG,
            entity_registry_enabled_default=False,
        )
        for month in range(1, 13)
    ),
    SwitchEntityDescription(
        key="emergency-single-phase",
        translation_key="emergency-single-phase",
        icon="mdi:transmission-tower-off",
        entity_category=EntityCategory.CONFIG,
    ),
    SwitchEntityDescription(
        key="emergency-wallbox-allowed",
        translation_key="emergency-wallbox-allowed",
        icon="mdi:ev-station",
        entity_category=EntityCategory.CONFIG,
    ),
    SwitchEntityDescription(
        key="error-buzzer",
        translation_key="error-buzzer",
        icon="mdi:volume-high",
        entity_category=EntityCategory.CONFIG,
    ),
)

NUMBERS: Final[tuple[SettingNumberEntityDescription, ...]] = (
    SettingNumberEntityDescription(
        key="price-charging-limit",
        translation_key="price-charging-limit",
        icon="mdi:cash",
        native_unit_of_measurement="ct/kWh",
        native_min_value=-100,
        native_max_value=100,
        native_step=0.001,
        mode=NumberMode.BOX,
        entity_category=EntityCategory.CONFIG,
    ),
    SettingNumberEntityDescription(
        key="price-charging-soc",
        translation_key="price-charging-soc",
        native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        device_class=NumberDeviceClass.BATTERY,
        entity_category=EntityCategory.CONFIG,
    ),
    SettingNumberEntityDescription(
        key="emergency-delay",
        translation_key="emergency-delay",
        icon="mdi:timer-outline",
        native_unit_of_measurement=UnitOfTime.SECONDS,
        native_min_value=5,
        native_max_value=60,
        native_step=1,
        mode=NumberMode.BOX,
        device_class=NumberDeviceClass.DURATION,
        entity_category=EntityCategory.CONFIG,
    ),
    SettingNumberEntityDescription(
        key="emergency-wallbox-min-power",
        translation_key="emergency-wallbox-min-power",
        native_unit_of_measurement=UnitOfPower.WATT,
        native_min_value=0,
        native_max_value=22000,
        native_step=10,
        mode=NumberMode.BOX,
        device_class=NumberDeviceClass.POWER,
        entity_category=EntityCategory.CONFIG,
    ),
    SettingNumberEntityDescription(
        key="emergency-wallbox-max-power",
        translation_key="emergency-wallbox-max-power",
        native_unit_of_measurement=UnitOfPower.WATT,
        native_min_value=0,
        native_max_value=22000,
        native_step=10,
        mode=NumberMode.BOX,
        device_class=NumberDeviceClass.POWER,
        entity_category=EntityCategory.CONFIG,
    ),
    SettingNumberEntityDescription(
        key="emergency-wallbox-energy",
        translation_key="emergency-wallbox-energy",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        native_step=1,
        mode=NumberMode.BOX,
        device_class=NumberDeviceClass.ENERGY_STORAGE,
        entity_category=EntityCategory.CONFIG,
        limits_fn=_reserve_limits,
    ),
    SettingNumberEntityDescription(
        key="battery-before-car-soc",
        translation_key="battery-before-car-soc",
        native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        device_class=NumberDeviceClass.BATTERY,
        entity_category=EntityCategory.CONFIG,
    ),
)

WALLBOX_SWITCHES: Final[tuple[SwitchEntityDescription, ...]] = (
    SwitchEntityDescription(
        key="abort-charging",
        translation_key="wallbox-abort-charging",
        icon="mdi:car-off",
    ),
    SwitchEntityDescription(
        key="charge-full",
        translation_key="wallbox-charge-full",
        icon="mdi:lightning-bolt",
    ),
    SwitchEntityDescription(
        key="auto-phase-switch",
        translation_key="wallbox-auto-phase-switch",
        icon="mdi:sine-wave",
        entity_category=EntityCategory.CONFIG,
    ),
    SwitchEntityDescription(
        key="auth-required",
        translation_key="wallbox-auth-required",
        icon="mdi:card-account-details-outline",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
    SwitchEntityDescription(
        key="rfid-reader",
        translation_key="wallbox-rfid-reader",
        icon="mdi:contactless-payment",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
    SwitchEntityDescription(
        key="bidi-mode",
        translation_key="wallbox-bidi-mode",
        icon="mdi:swap-horizontal",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
    SwitchEntityDescription(
        key="fallback-charging",
        translation_key="wallbox-fallback-charging",
        icon="mdi:lan-disconnect",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
    SwitchEntityDescription(
        key="station-enabled",
        translation_key="wallbox-station-enabled",
        icon="mdi:ev-station",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
    ),
)

WALLBOX_NUMBERS: Final[tuple[SettingNumberEntityDescription, ...]] = (
    SettingNumberEntityDescription(
        key="min-charge-current",
        translation_key="wallbox-min-charge-current",
        icon="mdi:current-ac",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        native_step=1,
        device_class=NumberDeviceClass.CURRENT,
        entity_category=EntityCategory.CONFIG,
        limits_fn=_current_limits,
    ),
    SettingNumberEntityDescription(
        key="charge-stop-hysteresis",
        translation_key="wallbox-charge-stop-hysteresis",
        icon="mdi:timer-sand",
        native_unit_of_measurement=UnitOfTime.MINUTES,
        native_min_value=1,
        native_max_value=1440,
        native_step=1,
        mode=NumberMode.BOX,
        device_class=NumberDeviceClass.DURATION,
        entity_category=EntityCategory.CONFIG,
    ),
    SettingNumberEntityDescription(
        key="fallback-current",
        translation_key="wallbox-fallback-current",
        icon="mdi:current-ac",
        native_unit_of_measurement=UnitOfElectricCurrent.AMPERE,
        native_step=1,
        device_class=NumberDeviceClass.CURRENT,
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        limits_fn=_current_limits,
    ),
    SettingNumberEntityDescription(
        key="car-soc",
        translation_key="wallbox-car-soc",
        native_unit_of_measurement=UnitOfRatio.PERCENTAGE,
        native_min_value=0,
        native_max_value=100,
        native_step=1,
        device_class=NumberDeviceClass.BATTERY,
        entity_registry_enabled_default=False,
    ),
)

WALLBOX_SELECTS: Final[tuple[SettingSelectEntityDescription, ...]] = (
    SettingSelectEntityDescription(
        key="charge-strategy",
        translation_key="wallbox-charge-strategy",
        icon="mdi:calendar-clock",
        numbers={"immediate": 0, "delayed": 1, "disabled": 2},
    ),
    SettingSelectEntityDescription(
        key="number-phases",
        translation_key="wallbox-number-phases",
        icon="mdi:sine-wave",
        entity_category=EntityCategory.CONFIG,
        numbers={"1": 1, "2": 2, "3": 3},
    ),
    SettingSelectEntityDescription(
        key="key-lock-mode",
        translation_key="wallbox-key-lock-mode",
        icon="mdi:key",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        numbers={"locked": 0, "sun": 1, "deactivated": 2},
    ),
    SettingSelectEntityDescription(
        key="bidi-strategy",
        translation_key="wallbox-bidi-strategy",
        icon="mdi:swap-horizontal",
        entity_category=EntityCategory.CONFIG,
        entity_registry_enabled_default=False,
        numbers={"car": 0, "cost": 1, "solar": 2},
    ),
)


class SettingEntity(CoordinatorEntity):
    """Common base of all settings."""

    coordinator: E3DCCoordinator
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: E3DCCoordinator,
        description: EntityDescription,
        wallbox: E3DCWallbox | None = None,
    ) -> None:
        """Initialize the entity, wallbox is None for settings of the E3DC itself."""
        super().__init__(coordinator)
        self.entity_description = description
        self._wallbox = wallbox
        self._attr_unique_id = (
            f"{wallbox['key'] if wallbox else coordinator.uid}_{description.key}"
        )
        self._attr_device_info = (
            wallbox["deviceInfo"] if wallbox else coordinator.device_info()
        )
        if description.key in _WALLBOX_REQUIRED:
            self._attr_entity_registry_enabled_default = bool(coordinator.wallboxes)

    @property
    def setting_value(self) -> Any:
        """Return the current value or None if the E3DC does not report it."""
        return self.coordinator.settings.get(_target(self._wallbox), {}).get(
            self.entity_description.key
        )

    @property
    def available(self) -> bool:
        """Return whether the E3DC currently reports the setting."""
        return super().available and self.setting_value is not None

    async def _async_change(self, value: Any) -> None:
        """Change the setting."""
        await self.coordinator.async_change_setting(
            self.entity_description.key, value, self._wallbox
        )


class SettingSwitch(SettingEntity, SwitchEntity):
    """Setting that is either on or off."""

    @property
    def is_on(self) -> bool | None:
        """Return whether the setting is on."""
        value = self.setting_value
        return None if value is None else bool(value)

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn the setting on."""
        await self._async_change(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn the setting off."""
        await self._async_change(False)


class SettingNumber(SettingEntity, NumberEntity):
    """Setting that is a number."""

    entity_description: SettingNumberEntityDescription

    def __init__(
        self,
        coordinator: E3DCCoordinator,
        description: SettingNumberEntityDescription,
        wallbox: E3DCWallbox | None = None,
    ) -> None:
        """Initialize the number and its limits."""
        super().__init__(coordinator, description, wallbox)
        if description.limits_fn is not None:
            self._attr_native_min_value, self._attr_native_max_value = (
                description.limits_fn(coordinator, wallbox)
            )

    @property
    def native_value(self) -> float | None:
        """Return the current value."""
        return self.setting_value

    async def async_set_native_value(self, value: float) -> None:
        """Change the value."""
        await self._async_change(value)


class SettingSelect(SettingEntity, SelectEntity):
    """Setting with a fixed number of options."""

    entity_description: SettingSelectEntityDescription

    def __init__(
        self,
        coordinator: E3DCCoordinator,
        description: SettingSelectEntityDescription,
        wallbox: E3DCWallbox | None = None,
    ) -> None:
        """Initialize the selection and its options."""
        super().__init__(coordinator, description, wallbox)
        options = tuple(description.numbers)
        if description.key == "number-phases" and wallbox:
            options = _PHASES.get(wallbox["type"], options)
        self._attr_options = list(options)

    @property
    def current_option(self) -> str | None:
        """Return the selected option."""
        for option, number in self.entity_description.numbers.items():
            if number == self.setting_value:
                return option
        return None

    async def async_select_option(self, option: str) -> None:
        """Change the option."""
        await self._async_change(self.entity_description.numbers[option])


def _target(wallbox: E3DCWallbox | None) -> str:
    """Return the key below which the coordinator stores the settings."""
    return wallbox["key"] if wallbox else ""


@callback
def async_add_setting_entities(
    entry: ConfigEntry,
    coordinator: E3DCCoordinator,
    async_add_entities: AddEntitiesCallback,
    entity_class: Callable[..., SettingEntity],
    descriptions: tuple[EntityDescription, ...],
    wallbox_descriptions: tuple[EntityDescription, ...],
) -> None:
    """Add an entity for each setting as soon as the E3DC has reported it once."""
    known: set[tuple[str, str]] = set()

    @callback
    def add_new_settings() -> None:
        entities: list[SettingEntity] = []
        for wallbox in (None, *coordinator.wallboxes):
            target = _target(wallbox)
            for description in wallbox_descriptions if wallbox else descriptions:
                setting = (target, description.key)
                if setting in known or description.key not in (
                    coordinator.settings.get(target, {})
                ):
                    continue
                known.add(setting)
                entities.append(entity_class(coordinator, description, wallbox))
        if entities:
            async_add_entities(entities)

    add_new_settings()
    entry.async_on_unload(coordinator.async_add_listener(add_new_settings))
