"""Entities for the idle periods of the E3DC, see idle_periods.py."""

from __future__ import annotations

from collections.abc import Callable
from datetime import time
from typing import Any

from homeassistant.components.select import SelectEntity
from homeassistant.components.switch import SwitchEntity
from homeassistant.components.time import TimeEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import callback
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .coordinator import E3DCCoordinator
from .idle_periods import LOCKS, IdlePeriod, IdlePeriods, with_period


@callback
def async_add_idle_period_entities(
    entry: ConfigEntry,
    coordinator: E3DCCoordinator,
    async_add_entities: AddEntitiesCallback,
    create: Callable[[E3DCCoordinator, int], list[Entity]],
) -> None:
    """Add the entities of all idle periods, even if they are created later on."""
    count = 0

    @callback
    def add_new_periods() -> None:
        nonlocal count
        while count < len(coordinator.idle_periods):
            count += 1
            async_add_entities(create(coordinator, count))

    add_new_periods()
    entry.async_on_unload(coordinator.async_add_listener(add_new_periods))


class IdlePeriodEntity(CoordinatorEntity):
    """Common base of all entities of an idle period.

    The E3DC does not identify them in any way. Therefore, the entities belong to the
    position in the list, starting with 1.
    """

    coordinator: E3DCCoordinator
    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, coordinator: E3DCCoordinator, number: int, key: str) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self._number = number
        self._attr_translation_key = key
        self._attr_translation_placeholders = {"number": str(number)}
        self._attr_unique_id = f"{coordinator.uid}_{key}-{number}"
        self._attr_device_info = coordinator.device_info()

    @property
    def period(self) -> IdlePeriod | None:
        """Return the idle period or None if it does not exist any longer."""
        periods = self.coordinator.idle_periods
        return periods[self._number - 1] if self._number <= len(periods) else None

    @property
    def available(self) -> bool:
        """Return whether the E3DC currently reports the idle period."""
        return super().available and self.period is not None

    async def _async_change(self, **settings: Any) -> None:
        """Change settings of the idle period."""
        shown = self.period

        def change(current: IdlePeriods) -> tuple[IdlePeriod, ...]:
            # Somebody may have changed the list since the last update.
            if current.periods[self._number - 1 : self._number] != (shown,):
                raise ValueError("somebody else has just changed them, please check")
            return with_period(current.periods, self._number, settings)

        await self.coordinator.async_change_idle_periods(change)


class IdlePeriodSwitch(IdlePeriodEntity, SwitchEntity):
    """Switch whether an idle period applies."""

    _attr_icon = "mdi:calendar-lock"

    def __init__(self, coordinator: E3DCCoordinator, number: int) -> None:
        """Initialize the switch."""
        super().__init__(coordinator, number, "idle-period")

    @property
    def is_on(self) -> bool | None:
        """Return whether the idle period is active."""
        return self.period.active if self.period else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return all details of the idle period."""
        return self.period.as_dict() if self.period else None

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Activate the idle period."""
        await self._async_change(active=True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Deactivate the idle period."""
        await self._async_change(active=False)


class IdlePeriodTypeSelect(IdlePeriodEntity, SelectEntity):
    """Selection whether charging or discharging is locked."""

    _attr_icon = "mdi:battery-lock"
    _attr_options = list(LOCKS)

    def __init__(self, coordinator: E3DCCoordinator, number: int) -> None:
        """Initialize the selection."""
        super().__init__(coordinator, number, "idle-period-type")

    @property
    def current_option(self) -> str | None:
        """Return what is locked."""
        return self.period.lock if self.period else None

    async def async_select_option(self, option: str) -> None:
        """Change what is locked."""
        await self._async_change(type=option)


class IdlePeriodStart(IdlePeriodEntity, TimeEntity):
    """Time of day at which an idle period begins."""

    _attr_icon = "mdi:clock-start"

    def __init__(self, coordinator: E3DCCoordinator, number: int) -> None:
        """Initialize the time."""
        super().__init__(coordinator, number, "idle-period-start")

    @property
    def native_value(self) -> time | None:
        """Return the begin."""
        return self.period.start_time if self.period else None

    async def async_set_value(self, value: time) -> None:
        """Change the begin."""
        await self._async_change(start=value)


class IdlePeriodStop(IdlePeriodEntity, TimeEntity):
    """Time of day at which an idle period ends."""

    _attr_icon = "mdi:clock-end"

    def __init__(self, coordinator: E3DCCoordinator, number: int) -> None:
        """Initialize the time."""
        super().__init__(coordinator, number, "idle-period-stop")

    @property
    def native_value(self) -> time | None:
        """Return the end."""
        return self.period.stop_time if self.period else None

    async def async_set_value(self, value: time) -> None:
        """Change the end."""
        await self._async_change(stop=value)
