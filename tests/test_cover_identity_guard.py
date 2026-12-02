"""Coordinator-level tests for the cover identity guard.

Builds a bare OneControlCoordinator (no Home Assistant, no BLE) and drives
the guard methods directly, so the wiring — persisted identities loading
before anything can learn, motion refused on mismatch, Stop never gated — is
exercised, not just the pure comparison.
"""

import asyncio

import pytest

from custom_components.ha_onecontrol.coordinator import OneControlCoordinator
from custom_components.ha_onecontrol.protocol.cover_identity import CoverIdentity
from custom_components.ha_onecontrol.protocol.events import DeviceMetadata
from homeassistant.exceptions import HomeAssistantError

AWNING_KEY = "16:02"
AWNING = CoverIdentity(105, 0)


class _FakeStore:
    def __init__(self, data=None):
        self._data = data
        self.saved = None

    async def async_load(self):
        return self._data

    def async_delay_save(self, data_func, delay):
        self.saved = data_func()


class _Entry:
    entry_id = "test-entry"


def _coordinator(persisted=None) -> OneControlCoordinator:
    c = object.__new__(OneControlCoordinator)
    c.entry = _Entry()
    c._cover_identities = {}
    c._cover_identity_store = _FakeStore(persisted)
    c._cover_identities_loaded = False
    c._cover_identity_mismatch_logged = set()
    c._metadata_raw = {}
    c.device_names = {}
    c.covers = {}
    return c


def _meta(key, function_name, function_instance):
    table, dev = (int(p, 16) for p in key.split(":"))
    return DeviceMetadata(
        table_id=table,
        device_id=dev,
        function_name=function_name,
        function_instance=function_instance,
    )


def _require(c, key=AWNING_KEY):
    table, dev = (int(p, 16) for p in key.split(":"))
    return asyncio.run(c._async_require_cover_identity(table, dev))


def test_first_command_learns_and_persists():
    c = _coordinator()
    c._metadata_raw[AWNING_KEY] = _meta(AWNING_KEY, 105, 0)
    _require(c)
    assert c._cover_identities[AWNING_KEY] == AWNING
    assert c._cover_identity_store.saved == {AWNING_KEY: [105, 0]}


def test_refused_when_metadata_not_loaded():
    c = _coordinator()
    with pytest.raises(HomeAssistantError, match="metadata"):
        _require(c)


def test_refused_when_row_now_holds_a_slide():
    c = _coordinator({AWNING_KEY: [105, 0]})
    c._metadata_raw[AWNING_KEY] = _meta(AWNING_KEY, 96, 2)  # Slide 2 took the row
    with pytest.raises(HomeAssistantError, match="not moved"):
        _require(c)
    # The remembered identity must NOT be overwritten by the live one.
    assert c._cover_identities[AWNING_KEY] == AWNING


def test_persisted_identity_wins_over_live_after_restart():
    """A table rebuilt while HA was down must not be adopted as the new truth."""
    c = _coordinator({AWNING_KEY: [105, 0]})
    asyncio.run(c._async_load_cover_identities())
    c.covers[AWNING_KEY] = object()
    c._metadata_raw[AWNING_KEY] = _meta(AWNING_KEY, 96, 3)
    c._note_cover_identity(AWNING_KEY)
    assert c._cover_identities[AWNING_KEY] == AWNING


def test_note_ignored_until_persisted_identities_loaded():
    c = _coordinator({AWNING_KEY: [105, 0]})
    c.covers[AWNING_KEY] = object()
    c._metadata_raw[AWNING_KEY] = _meta(AWNING_KEY, 96, 3)
    c._note_cover_identity(AWNING_KEY)  # not loaded yet -> must not learn
    assert AWNING_KEY not in c._cover_identities


def test_matching_row_allows_motion():
    c = _coordinator({AWNING_KEY: [105, 0]})
    c._metadata_raw[AWNING_KEY] = _meta(AWNING_KEY, 105, 0)
    _require(c)  # no exception


def test_garbage_persisted_data_is_ignored():
    c = _coordinator({AWNING_KEY: "nonsense", "16:09": [96]})
    asyncio.run(c._async_load_cover_identities())
    assert c._cover_identities == {}


def test_stop_paths_do_not_call_the_guard():
    """Stop must never be blocked: neither stop method may reference the guard."""
    import inspect

    for name in ("async_stop_hbridge_motion", "async_test_hbridge_stop"):
        assert "_async_require_cover_identity" not in inspect.getsource(
            getattr(OneControlCoordinator, name)
        ), name


def test_every_motion_start_calls_the_guard():
    import inspect

    for name in (
        "async_start_hbridge_open",
        "async_start_hbridge_close",
        "async_start_hbridge_test_forward",
        "async_test_hbridge_reverse",
    ):
        assert "_async_require_cover_identity" in inspect.getsource(
            getattr(OneControlCoordinator, name)
        ), name
