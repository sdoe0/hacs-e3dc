"""Tests for locks, idle periods and settings using a simulated E3DC."""

from __future__ import annotations

from datetime import time
from importlib import import_module
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.e3dc_rscp import (
    button,
    coordinator as coordinator_module,
    setting_entity,
    switch,
)
from custom_components.e3dc_rscp.const import DOMAIN
from custom_components.e3dc_rscp.e3dc_proxy import E3DCProxy
from custom_components.e3dc_rscp.idle_periods import with_named_period, without_period
from simulated_e3dc import ALL_SETTINGS, SimulatedE3DC, period

WALLBOX = {
    "index": 1,
    "key": "aa:bb",
    "type": 6,
    "deviceInfo": {"name": "Wallbox"},
    "lowerCurrentLimit": 6,
    "upperCurrentLimit": 16,
}
NIGHT = period(1, True, 0b0011111, 22, 6, "Nacht")
NOON = period(0, False, 0b1100000, 12, 13)


async def _noop(*args, **kwargs) -> None:
    """Replace everything that is not under test."""


@pytest.fixture
def e3dc(coordinator, monkeypatch) -> SimulatedE3DC:
    """Connect the coordinator with a simulated E3DC, only the controls are polled."""
    polled = ("power_settings", "settings", "idle_periods", "actuators")
    for name in dir(coordinator):
        if name.startswith("_load_and_process_") and not name.endswith(polled):
            monkeypatch.setattr(coordinator, name, _noop)
    monkeypatch.setattr(coordinator, "_async_retry_unknown_capabilities", _noop)
    monkeypatch.setattr(coordinator_module.asyncio, "sleep", _noop)
    coordinator.proxy = object.__new__(E3DCProxy)
    coordinator.proxy.e3dc = SimulatedE3DC()
    return coordinator.proxy.e3dc


class _Units:
    """Home Assistant with the entities of the simulated E3DC."""

    def __init__(self, hass, coordinator) -> None:
        self.hass, self.coordinator = hass, coordinator
        self.entities: dict[str, object] = {}
        hass.data[DOMAIN] = {coordinator.config_entry.unique_id: coordinator}

    async def start(self) -> None:
        """Load everything and set up all platforms with controls."""
        await self.poll()
        for name in ("switch", "number", "select", "button", "time"):
            platform = import_module(f"custom_components.e3dc_rscp.{name}")
            await platform.async_setup_entry(
                self.hass, self.coordinator.config_entry, self._add(name)
            )

    def _add(self, platform: str):
        """Remember the entities instead of adding them to Home Assistant."""

        def add(entities) -> None:
            for entity in entities:
                entity.async_write_ha_state = MagicMock()
                key = entity.unique_id.rpartition("_")[2]
                assert f"{platform}.{key}" not in self.entities
                self.entities[f"{platform}.{key}"] = entity

        return add

    async def poll(self) -> None:
        """Load everything again."""
        self.coordinator._next_medium_update = 0
        await self.coordinator._async_update_data()
        self.coordinator.async_update_listeners()

    def __getitem__(self, key: str):
        return self.entities[key]


@pytest.fixture
def ha(hass, coordinator, e3dc) -> _Units:
    """Return Home Assistant, a test has to start it."""
    return _Units(hass, coordinator)


def _limits(e3dc) -> tuple:
    """Return whether the limits are used and all of them."""
    names = ("maxChargePower", "maxDischargePower", "dischargeStartPower")
    return e3dc.power["powerLimitsUsed"], *(e3dc.power[name] for name in names)


async def test_locks_restore_previous_limits(ha, e3dc):
    """The locks are independent of each other and leave nothing behind."""
    await ha.start()
    data = ha.coordinator.data
    discharge = ha["switch.battery-discharge-lock"]
    charge = ha["switch.battery-charge-lock"]
    assert (data["battery-discharge-lock"], data["battery-charge-lock"]) == (0, 0)

    await discharge.async_turn_on()
    assert _limits(e3dc) == (True, 4500, 0, 65)
    assert (data["battery-discharge-lock"], data["battery-charge-lock"]) == (1, 0)
    await charge.async_turn_on()
    assert _limits(e3dc) == (True, 0, 0, 65)
    await ha.poll()

    await discharge.async_turn_off()
    assert _limits(e3dc) == (True, 0, 4600, 65)
    await charge.async_turn_off()
    assert _limits(e3dc) == (False, 1000, 2000, 300)

    assert len(e3dc.changes) == 4
    await charge.async_turn_off()
    assert len(e3dc.changes) == 4


async def test_limits_set_during_a_lock_remain(ha, e3dc):
    """Only the lock itself is removed."""
    await ha.start()
    lock = ha["switch.battery-discharge-lock"]

    await lock.async_turn_on()
    await ha["number.pset-limit-charge"].async_set_native_value(1500.0)
    await lock.async_turn_off()

    assert _limits(e3dc) == (True, 1500, 2000, 65)


async def test_ignored_lock_is_reported(ha, e3dc):
    """The switch shows the real state after an error."""
    await ha.start()
    e3dc.is_stubborn = True

    with pytest.raises(HomeAssistantError, match="did not take over the power limits"):
        await ha["switch.battery-discharge-lock"].async_turn_on()

    assert ha["switch.battery-discharge-lock"].is_on is False
    assert ha.coordinator._update_guard_powersettings is False


async def test_operating_range(ha, e3dc):
    """Setting a limit activates it, the range is given by the E3DC."""
    await ha.coordinator._load_system_specs()
    await ha.start()
    threshold = ha["number.pset-limit-discharge-minimum"]
    assert (threshold.native_min_value, threshold.native_max_value) == (65, 1500)
    assert ha["number.pset-limit-charge"].native_max_value == 30000

    await threshold.async_set_native_value(100.0)
    assert _limits(e3dc) == (True, 1000, 2000, 100)
    await ha["switch.pset-limit-enabled"].async_turn_off()
    assert _limits(e3dc) == (False, 1000, 2000, 100)


async def test_idle_period_entities(ha, e3dc):
    """Each idle period can be changed on its own, all others are kept."""
    e3dc.periods = (NIGHT, NOON)
    await ha.start()

    assert ha["switch.idle-period-1"].is_on is True
    assert ha["switch.idle-period-1"].extra_state_attributes == {
        "name": "Nacht",
        "type": "discharge",
        "active": True,
        "weekdays": ["mon", "tue", "wed", "thu", "fri"],
        "start": "22:00",
        "stop": "06:00",
    }
    assert ha["time.idle-period-start-1"].native_value == time(22)
    assert ha["select.idle-period-type-2"].current_option == "charge"

    await ha["time.idle-period-stop-1"].async_set_value(time(5))
    await ha["switch.idle-period-2"].async_turn_on()
    await ha["select.idle-period-type-2"].async_select_option("discharge")

    assert [item.as_dict() for item in ha.coordinator.idle_periods] == [
        {**ha["switch.idle-period-1"].extra_state_attributes, "stop": "05:00"},
        {
            "name": "",
            "type": "discharge",
            "active": True,
            "weekdays": ["sat", "sun"],
            "start": "12:00",
            "stop": "13:00",
        },
    ]
    assert len(e3dc.periods) == 2


async def test_idle_periods_come_and_go(ha, e3dc):
    """Entities belong to a position in the list."""
    await ha.start()
    assert "switch.idle-period-1" not in ha.entities
    settings = {"type": "discharge", "start": time(1), "stop": time(4)}

    for name in ("Tibber", "Tibber", "Urlaub"):
        await ha.coordinator.async_change_idle_periods(
            lambda current, name=name: with_named_period(current, name, settings)
        )
    assert len(e3dc.changes) == 2
    assert ha["switch.idle-period-2"].extra_state_attributes["name"] == "Urlaub"

    for _ in range(2):
        await ha.coordinator.async_change_idle_periods(
            lambda current: without_period(current.periods, number=1)
        )
    assert e3dc.periods == ()
    assert ha["switch.idle-period-1"].available is False
    assert ha["switch.idle-period-1"].is_on is None


async def test_existing_idle_periods_do_not_get_lost(ha, e3dc):
    """Nothing is written as long as the E3DC conceals the existing periods."""
    e3dc.periods = (NIGHT,)
    e3dc.wrong_answers = 100
    await ha.start()
    settings = {"type": "charge", "start": time(1), "stop": time(4)}

    def change(current):
        return with_named_period(current, "Neu", settings)

    with pytest.raises(HomeAssistantError, match="Nothing has been changed"):
        await ha.coordinator.async_change_idle_periods(change)
    assert e3dc.changes == []

    e3dc.wrong_answers = 2
    await ha.coordinator.async_change_idle_periods(change)
    assert [item.name for item in ha.coordinator.idle_periods] == ["Nacht", "Neu"]


async def test_outdated_entity_does_not_change_another_period(ha, e3dc):
    """The list may have been changed in the portal since the last poll."""
    e3dc.periods = (NIGHT, NOON)
    await ha.start()
    e3dc.periods = (NOON,)
    e3dc._marker += 1

    with pytest.raises(ServiceValidationError, match="somebody else"):
        await ha["switch.idle-period-1"].async_turn_off()

    assert e3dc.changes == []
    assert ha["switch.idle-period-1"].is_on is False


async def test_ignored_idle_period_is_reported(ha, e3dc):
    """The entity shows the real state after an error."""
    e3dc.periods = (NIGHT,)
    await ha.start()
    e3dc.is_stubborn = True

    with pytest.raises(HomeAssistantError, match="did not take over the idle periods"):
        await ha["switch.idle-period-1"].async_turn_off()

    assert ha["switch.idle-period-1"].is_on is True


async def test_setting_entities(ha, e3dc):
    """Only supported settings have entities, changes are read back."""
    e3dc.set("price-charging-limit", "Float32", 20.5)
    e3dc.set("price-charging-month-1", "Uint16", 0b11)
    e3dc.set("abort-charging", "Bool", False, wallbox=1)
    e3dc.set("min-charge-current", "Int32", 6, wallbox=1)
    e3dc.set("number-phases", "UChar8", 3, wallbox=1)
    e3dc.set("charge-strategy", "Int32", 2, wallbox=1)
    ha.coordinator._wallboxes.append(WALLBOX)
    await ha.start()
    assert "number.emergency-delay" not in ha.entities
    assert "switch.charge-full" not in ha.entities

    await ha["number.price-charging-limit"].async_set_native_value(25.123)
    assert ha["number.price-charging-limit"].native_value == 25.123
    await ha["switch.price-charging-month-12"].async_turn_on()
    await ha["switch.price-charging-month-1"].async_turn_off()
    assert e3dc.value("price-charging-month-1") == 0b100000000010
    assert ha["switch.price-charging-month-2"].is_on is True

    await ha["switch.abort-charging"].async_turn_on()
    assert e3dc.value("abort-charging", wallbox=1) is True
    current = ha["number.min-charge-current"]
    assert (current.native_min_value, current.native_max_value) == (6, 16)
    assert ha["select.number-phases"].options == ["1", "3"]
    await ha["select.number-phases"].async_select_option("1")
    assert ha["select.number-phases"].current_option == "1"
    assert ha["select.charge-strategy"].current_option == "disabled"


async def test_unsupported_settings_are_not_polled(ha, e3dc):
    """The E3DC is not bothered with requests which it does not know."""
    e3dc.set("emergency-delay", "UChar8", 10)
    await ha.start()

    pollable = ha.coordinator._pollable_settings[""]
    assert [setting.key for setting in pollable] == ["emergency-delay"]
    with pytest.raises(HomeAssistantError, match="RSCP_ERR_NOT_HANDLED"):
        await ha.coordinator.async_change_setting("error-buzzer", True)


async def test_ignored_and_impossible_settings_are_reported(ha, e3dc):
    """The user gets an error and the entity keeps the real value."""
    e3dc.set("emergency-delay", "UChar8", 10)
    await ha.start()
    delay = ha["number.emergency-delay"]

    with pytest.raises(HomeAssistantError, match="Cannot change emergency-delay"):
        await delay.async_set_native_value(300.0)
    e3dc.is_stubborn = True
    with pytest.raises(HomeAssistantError, match="new value of emergency-delay"):
        await delay.async_set_native_value(20.0)

    assert delay.native_value == 10


async def test_settings_of_a_missing_wallbox(ha, e3dc):
    """The entities are unavailable until the wallbox is back."""
    e3dc.set("abort-charging", "Bool", False, wallbox=1)
    ha.coordinator._wallboxes.append(WALLBOX)
    await ha.start()
    assert ha["switch.abort-charging"].available is True

    ha.coordinator.settings["aa:bb"] = {}
    assert ha["switch.abort-charging"].available is False
    await ha.poll()
    assert ha["switch.abort-charging"].available is True


async def test_actuators(ha, e3dc):
    """Smart home actuators are switches, even if they are paired later on."""
    e3dc.actuators = {3: False}
    await ha.start()
    await ha["switch.actuator-3"].async_turn_on()
    assert ha["switch.actuator-3"].is_on is True

    e3dc.actuators = {4: True}
    await ha.poll()
    assert ha["switch.actuator-3"].available is False
    assert ha["switch.actuator-4"].is_on is True


async def test_power_mode(ha, monkeypatch):
    """The power is taken from the number, a running mode follows it."""
    await ha.start()
    sent: list[tuple[str, int | None]] = []

    async def set_power_mode(mode, value) -> None:
        sent.append((mode.name, value))
        data = {"set-power-mode": mode.value, "set-power-value": value}
        ha.coordinator.data.update(data)

    monkeypatch.setattr(ha.coordinator, "async_set_power_mode", set_power_mode)
    mode, power = ha["select.power-mode"], ha["number.power-target"]

    with pytest.raises(ServiceValidationError, match="power"):
        await mode.async_select_option("charge_grid")
    await power.async_set_native_value(2000.0)
    await mode.async_select_option("charge_grid")
    assert mode.current_option == "charge_grid"
    await power.async_set_native_value(3000.0)
    await mode.async_select_option("idle")
    await power.async_set_native_value(1000.0)

    assert sent == [("CHARGE_GRID", 2000), ("CHARGE_GRID", 3000), ("IDLE", None)]


async def test_manual_charge(ha):
    """The energy is only known to Home Assistant, so it is restored."""
    await ha.start()
    ha.coordinator.proxy.start_manual_charge = charge = MagicMock()
    switch = ha["switch.manual-charge-active"]
    energy = ha["number.manual-charge-target"]

    with pytest.raises(ServiceValidationError, match="energy"):
        await switch.async_turn_on()
    last = SimpleNamespace(native_value=1500.0)

    async def restore() -> SimpleNamespace:
        return last

    energy.async_get_last_number_data = restore
    await energy.async_added_to_hass()
    assert energy.native_value == 1500.0
    await switch.async_turn_on()
    await switch.async_turn_off()

    assert [call.args for call in charge.call_args_list] == [(1500,), (0,)]


async def test_buttons(ha, e3dc):
    """Only harmless buttons are enabled by default."""
    await ha.start()

    await ha["button.confirm-errors"].async_press()

    assert e3dc.changes[-1].as_dict()["tag"] == "EMS_REQ_CONFIRM_ERRORS"
    for key in ("reboot", "restart-application", "check-for-updates"):
        assert ha[f"button.{key}"].entity_registry_enabled_default is False


async def test_each_setting_has_an_entity(ha, e3dc):
    """No setting is loaded in vain."""
    for key in ALL_SETTINGS:
        e3dc.set(key, "UChar8", 1)
        e3dc.set(key, "UChar8", 1, wallbox=1)
    ha.coordinator._wallboxes.append(WALLBOX)
    await ha.start()

    keys = {key.partition(".")[2] for key in ha.entities}
    assert ALL_SETTINGS.keys() <= keys


@pytest.mark.parametrize("file", ["strings", "translations/en", "translations/de"])
def test_all_controls_have_a_name(file):
    """Names and options are translated, the placeholders are the same."""
    root = Path(coordinator_module.__file__).parent
    texts = json.loads((root / f"{file}.json").read_text(encoding="utf-8"))["entity"]
    descriptions = {
        "switch": (
            *switch.SWITCHES,
            *setting_entity.SWITCHES,
            *setting_entity.WALLBOX_SWITCHES,
        ),
        "button": button.BUTTONS,
        "number": (*setting_entity.NUMBERS, *setting_entity.WALLBOX_NUMBERS),
        "select": setting_entity.WALLBOX_SELECTS,
    }

    for platform, controls in descriptions.items():
        for control in controls:
            text = texts[platform][control.translation_key]
            assert text["name"].format(**(control.translation_placeholders or {}))
            if platform == "select" and control.key != "number-phases":
                assert text["state"].keys() == control.numbers.keys()
    for platform, key, placeholder in (
        ("switch", "idle-period", "number"),
        ("select", "idle-period-type", "number"),
        ("time", "idle-period-start", "number"),
        ("time", "idle-period-stop", "number"),
        ("switch", "actuator", "actuator"),
    ):
        assert f"{{{placeholder}}}" in texts[platform][key]["name"]
