"""Tests for stale-bond removal safety (OneControlCoordinator._bond_removal_permitted).

A Bluetooth bond that has authenticated before must never be deleted
automatically: connection failures are usually a weak signal, a gateway that
is off or busy, or a restart racing the gateway — and re-pairing can fail.
"""

import inspect

from custom_components.ha_onecontrol.coordinator import (
    _STALE_BOND_MIN_FAILED_CYCLES,
    OneControlCoordinator,
)
from custom_components.ha_onecontrol.const import CONF_BONDED_SOURCE

ADDR = "24:4C:AB:15:E2:52"


class _Entry:
    def __init__(self, options=None):
        self.options = options or {}


def _coordinator(*, options=None, authenticated_once=False, failures=0):
    c = object.__new__(OneControlCoordinator)
    c.address = ADDR
    c.entry = _Entry(options)
    c._authenticated_once = authenticated_once
    c._bond_removal_warned = False
    c._consecutive_failures = failures
    return c


def test_never_removed_when_persisted_bonded_source_exists():
    # Exactly this user's situation: bond works, bonded_source persisted.
    c = _coordinator(options={CONF_BONDED_SOURCE: "00:01:95:CC:31:9C"}, failures=30)
    assert c._bond_removal_permitted("test") is False


def test_never_removed_when_authenticated_this_run():
    c = _coordinator(authenticated_once=True, failures=30)
    assert c._bond_removal_permitted("test") is False


def test_long_outage_does_not_escalate_to_removal():
    # A gateway powered off for days keeps the failure count climbing.
    c = _coordinator(options={CONF_BONDED_SOURCE: "x"})
    for failures in (3, 6, 9, 12, 300):
        c._consecutive_failures = failures
        assert c._bond_removal_permitted("reconnect backoff") is False


def test_never_worked_bond_waits_for_minimum_failed_cycles():
    c = _coordinator(failures=_STALE_BOND_MIN_FAILED_CYCLES - 1)
    assert c._bond_removal_permitted("test") is False


def test_never_worked_bond_removable_after_minimum_failed_cycles():
    c = _coordinator(failures=_STALE_BOND_MIN_FAILED_CYCLES)
    assert c._bond_removal_permitted("test") is True


def test_warning_is_logged_once_per_outage(caplog):
    import logging

    c = _coordinator(options={CONF_BONDED_SOURCE: "x"})
    with caplog.at_level(logging.DEBUG):
        c._bond_removal_permitted("a")
        c._bond_removal_permitted("b")
    warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1


def test_every_bond_removal_call_site_is_guarded():
    """remove_bond / _remove_stale_bond must only be reachable via the guard."""
    src = inspect.getsource(
        __import__(
            "custom_components.ha_onecontrol.coordinator", fromlist=["x"]
        )
    )
    import re

    # _remove_stale_bond is called at exactly one site, directly guarded.
    calls = [m.start() for m in re.finditer(r"await self\._remove_stale_bond\(\)", src)]
    assert len(calls) == 1
    assert "_bond_removal_permitted" in src[max(0, calls[0] - 500) : calls[0]]
    # The only other remove_bond() caller is _remove_stale_bond itself and the
    # _do_connect fallback, which sits behind _bond_removal_permitted.
    do_connect = inspect.getsource(OneControlCoordinator._do_connect)
    assert "_bond_removal_permitted" in do_connect
    assert do_connect.index("_bond_removal_permitted") < do_connect.index("remove_bond(")


def test_authenticated_once_is_set_wherever_authenticated_is():
    src = inspect.getsource(
        __import__(
            "custom_components.ha_onecontrol.coordinator", fromlist=["x"]
        )
    )
    import re

    sets = re.findall(r"( *)self\._authenticated = True\n( *)self\._authenticated_once = True", src)
    total = len(re.findall(r"self\._authenticated = True\n", src))
    assert total >= 4 and len(sets) == total
