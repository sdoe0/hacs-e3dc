"""E3DC that answers telegrams like a real one, as far as the controls are concerned."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from e3dc._rscpTags import RscpType

from custom_components.e3dc_rscp.rscp_item import (
    RscpItem,
    RscpRequestError,
    answer_tag,
    build_request,
    parse_tag,
    tag_name,
)
from custom_components.e3dc_rscp.settings import SETTINGS, WALLBOX_SETTINGS

ALL_SETTINGS = {setting.key: setting for setting in SETTINGS + WALLBOX_SETTINGS}
_READ_BY_WRITE = {setting.write: setting.read for setting in ALL_SETTINGS.values()}
_POWER_SETTINGS = {
    "EMS_POWER_LIMITS_USED": "powerLimitsUsed",
    "EMS_MAX_CHARGE_POWER": "maxChargePower",
    "EMS_MAX_DISCHARGE_POWER": "maxDischargePower",
    "EMS_DISCHARGE_START_POWER": "dischargeStartPower",
}


def _container(name: str, *children: tuple[str, str, Any]) -> dict[str, Any]:
    """Return a container as build_request expects it."""
    keys = ("tag", "type", "value")
    return {
        "tag": name,
        "type": "Container",
        "value": [
            dict(zip(keys, child, strict=True)) if isinstance(child, tuple) else child
            for child in children
        ],
    }


def period(
    kind: int, active: bool, weekdays: int, start: int, stop: int, name: str = ""
) -> RscpItem:
    """Return an idle period of version 2, the times are given in hours."""
    item = _container(
        "EMS_IDLE_PERIOD_2",
        ("EMS_IDLE_PERIOD_TYPE", "UChar8", kind),
        ("EMS_PERIOD_ACTIVE", "Bool", active),
        ("EMS_PERIOD_NAME", "CString", name),
        ("EMS_PERIOD_WEEKDAYS", "UChar8", weekdays),
        ("EMS_PERIOD_START", "Uint32", start * 3600),
        ("EMS_PERIOD_STOP", "Uint32", stop * 3600),
    )
    return build_request(item["tag"], item["type"], item["value"])


class SimulatedE3DC:
    """Replacement of the connection, it offers the same functions."""

    model = "S10E"
    serialNumber = "S10-4711"
    macAddress = "00:11:22:33:44:55"
    maxBatChargePower = 4500
    maxBatDischargePower = 4600
    startDischargeDefault = 65

    def __init__(self) -> None:
        """Start with unused power limits and without any other functions."""
        self.power: dict[str, Any] = {
            "powerLimitsUsed": False,
            "maxChargePower": 1000,
            "maxDischargePower": 2000,
            "dischargeStartPower": 300,
            "powerSaveEnabled": 0,
            "weatherRegulatedChargeEnabled": 0,
        }
        self.periods: tuple[RscpItem, ...] = ()
        self.actuators: dict[int, bool] = {}
        # Whether changes are accepted but have no effect
        self.is_stubborn = False
        # Number of lists of idle periods that are empty by mistake
        self.wrong_answers = 0
        # All requests that change something
        self.changes: list[RscpItem] = []
        # Values of the settings by index of the wallbox and by request
        self._settings: dict[int | None, dict[str, RscpItem]] = {None: {}}
        self._marker = 1

    def set(self, key: str, rscp_type: str, value: Any, wallbox: int | None = None):
        """Provide a setting, all others are not supported."""
        read = ALL_SETTINGS[key].read
        self._settings.setdefault(wallbox, {})[read] = build_request(
            answer_tag(parse_tag(read)), rscp_type, value
        )

    def value(self, key: str, wallbox: int | None = None) -> Any:
        """Return the value of a setting."""
        return self._settings[wallbox][ALL_SETTINGS[key].read].value

    def get_power_settings(self, keepAlive: bool) -> dict[str, Any]:
        """Return the power settings like pye3dc does."""
        return dict(self.power)

    def send_item(self, request: RscpItem, retries: int = 0) -> RscpItem:
        """Answer a single request."""
        answer = self.send_items([request])[0]
        if answer.error:
            raise RscpRequestError(answer.tag, answer.error)
        return answer

    def send_items(
        self, requests: Iterable[RscpItem], retries: int = 0
    ) -> tuple[RscpItem, ...]:
        """Answer all requests, they are transferred like by a real connection."""
        data = b"".join(request.encode() for request in requests)
        answers = (self._answer(request) for request in RscpItem.decode_all(data))
        return RscpItem.decode_all(b"".join(answer.encode() for answer in answers))

    def _answer(self, request: RscpItem) -> RscpItem:
        name, tag = tag_name(request.tag), answer_tag(request.tag)
        if name == "WB_REQ_DATA":
            index, *children = request.children
            answers = [self._setting(child, index.value) for child in children]
            return RscpItem.container(tag, [index, *answers])
        special = getattr(self, f"_{name.lower()}", None)
        return special(tag, request) if special else self._setting(request, None)

    def _setting(self, request: RscpItem, wallbox: int | None) -> RscpItem:
        """Read or write a setting."""
        name, tag = tag_name(request.tag), answer_tag(request.tag)
        values = self._settings.get(wallbox, {})
        read = _READ_BY_WRITE.get(name)
        if (read or name) not in values:
            return RscpItem(tag, RscpType.Error.value, (1).to_bytes(4, "little"))
        if read is None:
            return values[name]
        self.changes.append(request)
        if not self.is_stubborn:
            values[read] = RscpItem(values[read].tag, request.type, request.raw)
        return build_request(tag, "Bool", True)

    def _ems_req_set_power_settings(self, tag: int, request: RscpItem) -> RscpItem:
        self.changes.append(request)
        if not self.is_stubborn:
            for child in request.children:
                self.power[_POWER_SETTINGS[tag_name(child.tag)]] = child.value
        return build_request(
            tag,
            "Container",
            [{"tag": "EMS_RES_POWER_LIMITS_USED", "type": "Char8", "value": 0}],
        )

    def _ems_req_get_sys_specs(self, tag: int, _request: RscpItem) -> RscpItem:
        specs = {"minStartDischargePower": 65, "maxStartDischargePower": 1500}
        return build_request(
            tag,
            "Container",
            [
                _container(
                    "EMS_SYS_SPEC",
                    ("EMS_SYS_SPEC_NAME", "CString", name),
                    ("EMS_SYS_SPEC_VALUE_INT", "Int32", value),
                )
                for name, value in specs.items()
            ],
        )

    def _ems_req_get_idle_periods_2(self, tag: int, _request: RscpItem) -> RscpItem:
        if self.wrong_answers:
            self.wrong_answers -= 1
            return RscpItem.container(tag, [])
        return RscpItem.container(tag, self.periods)

    def _ems_req_set_idle_periods_2(self, tag: int, request: RscpItem) -> RscpItem:
        self.changes.append(request)
        if not self.is_stubborn:
            self.periods = request.children
            self._marker += 1
        return RscpItem.container(tag, [])

    def _ems_req_idle_period_change_marker(
        self, tag: int, _request: RscpItem
    ) -> RscpItem:
        return build_request(tag, "UChar8", self._marker)

    def _ems_req_get_idle_periods(self, tag: int, _request: RscpItem) -> RscpItem:
        """Return the old version, which only has one period per weekday and type."""
        table = {(kind, day): (False, 0, 0) for kind in (0, 1) for day in range(7)}
        for item in self.periods:
            values = {tag_name(child.tag): child.value for child in item.children}
            for day in range(7):
                if values["EMS_PERIOD_WEEKDAYS"] >> day & 1:
                    table[(values["EMS_IDLE_PERIOD_TYPE"], day)] = (
                        values["EMS_PERIOD_ACTIVE"],
                        values["EMS_PERIOD_START"],
                        values["EMS_PERIOD_STOP"],
                    )

        def point(name: str, seconds: int) -> dict[str, Any]:
            return _container(
                name,
                ("EMS_IDLE_PERIOD_HOUR", "UChar8", seconds // 3600),
                ("EMS_IDLE_PERIOD_MINUTE", "UChar8", seconds // 60 % 60),
            )

        return build_request(
            tag,
            "Container",
            [
                _container(
                    "EMS_IDLE_PERIOD",
                    ("EMS_IDLE_PERIOD_TYPE", "UChar8", kind),
                    ("EMS_IDLE_PERIOD_DAY", "UChar8", day),
                    ("EMS_IDLE_PERIOD_ACTIVE", "Bool", active),
                    point("EMS_IDLE_PERIOD_START", start),
                    point("EMS_IDLE_PERIOD_END", stop),
                )
                for (kind, day), (active, start, stop) in table.items()
            ],
        )

    def _ha_req_datapoint_list(self, tag: int, _request: RscpItem) -> RscpItem:
        return build_request(
            tag,
            "Container",
            [
                _container(
                    "HA_DATAPOINT",
                    ("HA_DATAPOINT_INDEX", "Uint16", index),
                    ("HA_DATAPOINT_NAME", "CString", f"Aktor {index}"),
                )
                for index in self.actuators
            ],
        )

    def _ha_req_actuator_states(self, tag: int, _request: RscpItem) -> RscpItem:
        return build_request(
            tag,
            "Container",
            [
                _container(
                    "HA_DATAPOINT",
                    ("HA_DATAPOINT_INDEX", "Uint16", index),
                    ("HA_DATAPOINT_STATE", "Char8", ord("1" if is_on else "2")),
                )
                for index, is_on in self.actuators.items()
            ],
        )

    def _ha_req_command_actuator(self, tag: int, request: RscpItem) -> RscpItem:
        index, command = (child.value for child in request.children)
        self.actuators[index] = command == "on"
        return build_request(tag, "Bool", True)

    def _ems_req_confirm_errors(self, tag: int, request: RscpItem) -> RscpItem:
        self.changes.append(request)
        return build_request(tag, "Bool", True)
