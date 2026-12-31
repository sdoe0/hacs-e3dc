"""Tests for exchanging single RSCP items using the connection of pye3dc."""

from __future__ import annotations

from itertools import count
from threading import Lock
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from e3dc import RSCPKeyError, SendError
from e3dc._RSCPEncryptDecrypt import RSCPEncryptDecrypt
from e3dc._rscpLib import rscpFrame
from e3dc._rscpTags import RscpTag, RscpType
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError

from custom_components.e3dc_rscp.e3dc_proxy import (
    E3DCFeatureUnsupportedError,
    E3DCProxy,
    ThreadSafeE3DC,
)
from custom_components.e3dc_rscp.rscp_frame_compat import receive_frame
from custom_components.e3dc_rscp.rscp_item import RscpItem, RscpRequestError

REQUEST = RscpItem(RscpTag.EMS_REQ_POWER_PV.value)
ANSWER = RscpItem.plain(RscpTag.EMS_POWER_PV.value, RscpType.Int32.value, 4200)


class _Socket:
    """Socket that returns the given data in parts."""

    def __init__(self, data: bytes, size: int) -> None:
        """Split the data into parts."""
        self._parts = [data[i : i + size] for i in range(0, len(data), size)]

    def recv(self, _: int) -> bytes:
        """Return the next part, nothing is returned once the connection is closed."""
        return self._parts.pop(0) if self._parts else b""


def _receive(frames: list[bytes], size: int) -> list[bytes]:
    """Encrypt frames like the E3DC does and receive them one after the other."""
    e3dc = RSCPEncryptDecrypt(b"key")
    rscp = SimpleNamespace(encdec=RSCPEncryptDecrypt(b"key"))
    received = []
    for frame in frames:
        rscp.socket = _Socket(e3dc.encrypt(frame), size)
        received.append(receive_frame(rscp))
    return received


@pytest.mark.parametrize("size", [20, 32, 45, 4096])
def test_frames_may_arrive_in_parts(size):
    """Frames are complete and the encryption stays in sync."""
    frames = [rscpFrame(b"x" * length) for length in (10, 100, 3)]

    assert _receive(frames, size) == frames


@pytest.mark.parametrize("size", [20, 4096])
def test_checksum_may_end_with_zero(size):
    """A zero at the end of the frame is not mistaken for padding."""
    candidates = (rscpFrame(b"%d" % number) for number in count())
    frames = [
        next(frame for frame in candidates if frame.endswith(b"\0")),
        rscpFrame(b"next"),
    ]

    assert _receive(frames, size) == frames


def test_closed_connection_is_reported():
    """The beginning of a frame is not mistaken for a complete one."""
    data = RSCPEncryptDecrypt(b"key").encrypt(rscpFrame(b"x" * 40))
    rscp = SimpleNamespace(
        encdec=RSCPEncryptDecrypt(b"key"), socket=_Socket(data[:32], 4096)
    )

    with pytest.raises(RSCPKeyError):
        receive_frame(rscp)


def _connection(*results) -> ThreadSafeE3DC:
    """Return a connected E3DC, the given results are those of its exchanges."""
    e3dc = object.__new__(ThreadSafeE3DC)
    e3dc._lock = Lock()
    e3dc.rscp = MagicMock()
    e3dc._exchange = MagicMock(
        side_effect=[
            (result,) if isinstance(result, RscpItem) else result for result in results
        ]
    )
    return e3dc


def test_connection_is_reused():
    """No additional request is necessary while the connection is alive."""
    e3dc = _connection(ANSWER)

    assert e3dc.send_item(REQUEST) == ANSWER

    e3dc.rscp.connect.assert_not_called()
    e3dc.rscp.sendRequest.assert_not_called()
    e3dc.rscp.disconnect.assert_not_called()


def test_several_requests_are_sent_at_once():
    """An error only concerns the request which it belongs to."""
    error = RscpItem(ANSWER.tag, RscpType.Error.value, bytes([1, 0, 0, 0]))
    e3dc = _connection((ANSWER, error))

    assert e3dc.send_items([REQUEST, REQUEST]) == (ANSWER, error)

    e3dc._exchange.assert_called_once_with(REQUEST.encode() * 2)


def test_exchange_with_the_e3dc():
    """All parts of an answer are decrypted and decoded, there has to be at least one."""
    encryption = RSCPEncryptDecrypt(b"key")
    e3dc = object.__new__(ThreadSafeE3DC)
    e3dc.rscp = SimpleNamespace(encdec=RSCPEncryptDecrypt(b"key"))

    for content, expected in ((ANSWER.encode() * 2, (ANSWER, ANSWER)), (b"", None)):
        e3dc.rscp.socket = _Socket(encryption.encrypt(rscpFrame(content)), 4096)
        e3dc.rscp.socket.sendall = MagicMock()
        if expected:
            assert e3dc._exchange(REQUEST.encode()) == expected
        else:
            with pytest.raises(ValueError, match="empty"):
                e3dc._exchange(REQUEST.encode())
        e3dc.rscp.socket.sendall.assert_called_once()


def test_connection_is_established_if_necessary():
    """Connecting and the login are left to pye3dc."""
    e3dc = _connection(ANSWER)
    e3dc.rscp.isConnected.return_value = False

    assert e3dc.send_item(REQUEST) == ANSWER

    e3dc.rscp.connect.assert_called_once_with()


def test_lost_telegram_is_not_repeated_by_default():
    """It is unknown whether the E3DC received a telegram without an answer."""
    e3dc = _connection(TimeoutError(), ANSWER)

    with pytest.raises(SendError):
        e3dc.send_item(REQUEST)

    assert e3dc._exchange.call_count == 1
    e3dc.rscp.disconnect.assert_called_once_with()
    assert e3dc._lock.locked() is False


def test_query_can_be_repeated():
    """Reading data may be repeated after a lost connection."""
    e3dc = _connection(TimeoutError(), ANSWER)

    assert e3dc.send_item(REQUEST, retries=1) == ANSWER
    e3dc.rscp.disconnect.assert_called_once_with()


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        ("RSCP_ERR_NOT_HANDLED", E3DCFeatureUnsupportedError),
        ("RSCP_ERR_UNKNOWN_TAG", E3DCFeatureUnsupportedError),
        ("RSCP_ERR_NOT_AVAILABLE", E3DCFeatureUnsupportedError),
        ("RSCP_ERR_ACCESS_DENIED", HomeAssistantError),
        ("RSCP_ERR_FORMAT", HomeAssistantError),
    ],
)
def test_rejected_request(code, expected):
    """A rejection is reported without closing the connection or a new login."""
    numbers = {
        "RSCP_ERR_NOT_HANDLED": 1,
        "RSCP_ERR_ACCESS_DENIED": 2,
        "RSCP_ERR_FORMAT": 3,
        "RSCP_ERR_NOT_AVAILABLE": 6,
        "RSCP_ERR_UNKNOWN_TAG": 7,
    }
    error = RscpItem(ANSWER.tag, RscpType.Error.value, bytes([numbers[code], 0, 0, 0]))
    proxy = object.__new__(E3DCProxy)
    proxy.e3dc = _connection(error, error)

    with pytest.raises(RscpRequestError):
        proxy.e3dc.send_item(REQUEST)
    with pytest.raises(HomeAssistantError, match=f"EMS_POWER_PV: {code}") as err:
        proxy.send_telegram(REQUEST)

    assert type(err.value) is expected
    assert not isinstance(err.value, ConfigEntryAuthFailed)
    proxy.e3dc.rscp.disconnect.assert_not_called()


def test_proxy_returns_the_answer_as_dictionary():
    """The answer can be used as response of an action."""
    proxy = object.__new__(E3DCProxy)
    proxy.e3dc = _connection(ANSWER)

    assert proxy.send_telegram(REQUEST) == {
        "tag": "EMS_POWER_PV",
        "type": "Int32",
        "value": 4200,
    }
