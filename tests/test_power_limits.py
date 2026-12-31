"""Tests for limits and locks of the battery."""

from __future__ import annotations

from dataclasses import replace

import pytest
from e3dc._rscpTags import RscpTag, RscpType

from custom_components.e3dc_rscp.power_limits import (
    CHARGE,
    DISCHARGE,
    LockMemory,
    PowerLimits,
    is_rejected,
    observe,
    remove_lock,
    set_lock,
    write_request,
)
from custom_components.e3dc_rscp.rscp_item import RscpItem

UNLIMITED = PowerLimits(True, 4500, 4600, 65)
AUTOMATIC = PowerLimits(False, 1000, 2000, 300)
MANUAL = PowerLimits(True, 1000, 2000, 300)


def _codes(*codes: int) -> RscpItem:
    """Return the answer of the E3DC to changed limits."""
    return RscpItem.container(
        RscpTag.EMS_SET_POWER_SETTINGS.value,
        [
            RscpItem.plain(
                RscpTag.EMS_RES_MAX_CHARGE_POWER.value, RscpType.Char8.value, code
            )
            for code in codes
        ],
    )


def test_lock_does_not_activate_unused_limits():
    """Limits that have been set some time ago must not apply all of a sudden."""
    locked, _ = set_lock(AUTOMATIC, DISCHARGE, UNLIMITED, None)

    assert locked == PowerLimits(True, 4500, 0, 65)
    assert (locked.is_locked(DISCHARGE), locked.is_locked(CHARGE)) == (True, False)


def test_lock_keeps_other_limits_in_use():
    """Limits set by hand still apply."""
    locked, _ = set_lock(MANUAL, CHARGE, UNLIMITED, None)

    assert locked == PowerLimits(True, 0, 2000, 300)


def test_unused_limit_of_zero_is_no_lock():
    """Limits have no effect as long as they are not used."""
    assert not PowerLimits(False, 0, 0, 65).is_locked(DISCHARGE)


@pytest.mark.parametrize("before", [AUTOMATIC, MANUAL])
@pytest.mark.parametrize("first", [CHARGE, DISCHARGE])
@pytest.mark.parametrize("removed", [CHARGE, DISCHARGE])
def test_everything_is_restored_after_both_locks(before, first, removed):
    """The order in which locks are set and removed does not matter."""
    limits, memory = before, None
    for direction in (first, DISCHARGE if first == CHARGE else CHARGE):
        limits, memory = set_lock(limits, direction, UNLIMITED, memory)
        memory = observe(memory, limits)
    assert (limits.charge, limits.discharge) == (0, 0)

    limits, memory = remove_lock(limits, removed, UNLIMITED, memory)
    memory = observe(memory, limits)
    assert not limits.is_locked(removed)
    remaining = DISCHARGE if removed == CHARGE else CHARGE
    assert limits.is_locked(remaining)

    assert remove_lock(limits, remaining, UNLIMITED, memory) == (before, None)


@pytest.mark.parametrize(
    ("limits", "expected"),
    [
        (PowerLimits(True, 4500, 0, 65), PowerLimits(False, 4500, 4600, 65)),
        (PowerLimits(True, 1000, 0, 65), PowerLimits(True, 1000, 4600, 65)),
        (PowerLimits(True, 0, 0, 65), PowerLimits(True, 0, 4600, 65)),
        (PowerLimits(True, 4500, 0, 300), PowerLimits(True, 4500, 4600, 300)),
    ],
)
def test_lock_can_be_removed_after_a_restart(limits, expected):
    """Limits are only used further on if there are any left."""
    assert remove_lock(limits, DISCHARGE, UNLIMITED, None) == (expected, None)


def test_limits_set_during_a_lock_are_kept():
    """The user can change other limits in the portal in the meantime."""
    limits, memory = set_lock(AUTOMATIC, DISCHARGE, UNLIMITED, None)
    limits = replace(limits, charge=1500)

    limits, _ = remove_lock(limits, DISCHARGE, UNLIMITED, observe(memory, limits))

    assert limits == PowerLimits(True, 1500, 2000, 65)


def test_lock_removed_by_somebody_else_is_forgotten():
    """The next lock starts from scratch."""
    limits, memory = set_lock(MANUAL, DISCHARGE, UNLIMITED, None)

    assert observe(memory, replace(limits, discharge=500)) is None
    assert observe(memory, replace(limits, used=False)) is None
    assert observe(memory, limits) == LockMemory(MANUAL, limits)


def test_only_changed_limits_are_written():
    """The E3DC stores each of them permanently."""
    request = write_request(AUTOMATIC, PowerLimits(True, 1000, 0, 300))

    assert request.as_dict() == {
        "tag": "EMS_REQ_SET_POWER_SETTINGS",
        "type": "Container",
        "value": [
            {"tag": "EMS_POWER_LIMITS_USED", "type": "Bool", "value": True},
            {"tag": "EMS_MAX_DISCHARGE_POWER", "type": "Uint32", "value": 0},
        ],
    }


def test_rejected_limits():
    """Negative codes are errors, 1 just means that a limit is not recommended."""
    assert not is_rejected(_codes(0, 1))
    assert is_rejected(_codes(0, -1))
    assert is_rejected(_codes(-2))
