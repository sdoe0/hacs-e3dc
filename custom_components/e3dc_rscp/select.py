"""E3DC Select platform."""

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, SetPowerMode
from .coordinator import E3DCCoordinator
from .idle_period_entity import IdlePeriodTypeSelect, async_add_idle_period_entities
from .mypv_entity import CONTROL_MODE, MyPvControlModeSelect, async_add_mypv_entities
from .setting_entity import (
    WALLBOX_SELECTS,
    SettingSelect,
    async_add_setting_entities,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    """Initialize Select Platform."""
    assert isinstance(entry.unique_id, str)
    coordinator: E3DCCoordinator = hass.data[DOMAIN][entry.unique_id]
    async_add_entities([E3DCPowerModeSelect(coordinator)])
    async_add_mypv_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda coordinator, serial: [
            MyPvControlModeSelect(coordinator, serial, CONTROL_MODE)
        ],
    )
    async_add_idle_period_entities(
        entry,
        coordinator,
        async_add_entities,
        lambda coordinator, number: [IdlePeriodTypeSelect(coordinator, number)],
    )
    async_add_setting_entities(
        entry, coordinator, async_add_entities, SettingSelect, (), WALLBOX_SELECTS
    )


class E3DCPowerModeSelect(CoordinatorEntity, SelectEntity):
    """Selection of the power mode, the E3DC leaves it as soon as it is not repeated."""

    coordinator: E3DCCoordinator
    _attr_has_entity_name = True
    _attr_translation_key = "power-mode"
    _attr_icon = "mdi:home-battery"
    _attr_options = [mode.name.lower() for mode in SetPowerMode]

    def __init__(self, coordinator: E3DCCoordinator) -> None:
        """Initialize the selection."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{coordinator.uid}_power-mode"
        self._attr_device_info = coordinator.device_info()

    @property
    def current_option(self) -> str | None:
        """Return the mode which has been set by Home Assistant."""
        mode = SetPowerMode.get_enum(self.coordinator.data["set-power-mode"])
        return mode.name.lower() if mode else None

    async def async_select_option(self, option: str) -> None:
        """Change the mode."""
        await self.coordinator.async_select_power_mode(SetPowerMode[option.upper()])
