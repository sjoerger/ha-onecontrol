"""Shared test fixtures.

Stubs out homeassistant and related packages so the protocol-layer tests
can import ``custom_components.onecontrol.protocol.*`` without a full
Home Assistant installation.
"""

import sys
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# ── Stub out homeassistant and friends so __init__.py can be imported ────


class _StubModule(MagicMock):
    """A MagicMock that acts as a module for `from X import Y` support."""

    def __repr__(self) -> str:
        return f"<StubModule {self._mock_name!r}>"


_STUBS = [
    "homeassistant",
    "homeassistant.config_entries",
    "homeassistant.core",
    "homeassistant.const",
    "homeassistant.exceptions",
    "homeassistant.helpers",
    "homeassistant.helpers.storage",
    "homeassistant.helpers.update_coordinator",
    "homeassistant.helpers.device_registry",
    "homeassistant.helpers.entity_registry",
    "homeassistant.helpers.entity_platform",
    "homeassistant.components",
    "homeassistant.components.bluetooth",
    "homeassistant.components.sensor",
    "voluptuous",
    "bleak",
    "bleak.exc",
    "bleak_retry_connector",
]

for _name in _STUBS:
    sys.modules.setdefault(_name, _StubModule(name=_name))

# DataUpdateCoordinator must be a real (subscriptable) class: with a MagicMock
# base, ``class OneControlCoordinator(DataUpdateCoordinator[...])`` collapses
# into a mock and its methods can't be exercised.
class _StubDataUpdateCoordinator:
    def __class_getitem__(cls, item):
        return cls


sys.modules[
    "homeassistant.helpers.update_coordinator"
].DataUpdateCoordinator = _StubDataUpdateCoordinator

# HomeAssistantError must be a real exception class so code under test can
# ``raise`` it and tests can ``pytest.raises`` it (a MagicMock isn't raisable).
sys.modules["homeassistant.exceptions"].HomeAssistantError = type(
    "HomeAssistantError", (Exception,), {}
)
