"""Sensor platform for OneControl BLE integration.

Creates sensor entities for:
  - System voltage (RvStatus event 0x07)
  - AC voltage (RvStatus event 0x07, extended frame) — when available
  - System temperature (RvStatus event 0x07) — diagnostic, unavailable when gateway lacks sensor
  - Tank levels (TankSensorStatus events 0x0C / 0x1B)
  - Tank alerts (threshold/connectivity events)
  - Generator status (event 0x0A)
  - Hour meter (event 0x0F)
  - Leveler status (Type 4, event 0x10) — flags/screen state plus front-back and left-right tilt angle
  - Cover / slide / awning motor current (events 0x0D/0x0E) — control lives in cover.py
  - Gateway diagnostics: device count, table ID, protocol version

Reference: docs/TECH_SPEC.md § H-Bridge Cover Control, § Leveler Status
"""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_ADDRESS,
    DEGREE,
    EntityCategory,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfTemperature,
    UnitOfTime,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import OneControlCoordinator
from .protocol.events import CoverStatus, GeneratorStatus, HourMeter, LevelerStatus, TankAlert, TankLevel

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up OneControl sensors from a config entry."""
    coordinator: OneControlCoordinator = hass.data[DOMAIN][entry.entry_id]
    address = entry.data[CONF_ADDRESS]

    # Always-present sensors
    entities: list[SensorEntity] = [
        OneControlVoltageSensor(coordinator, address),
        OneControlAcVoltageSensor(coordinator, address),
        OneControlTemperatureSensor(coordinator, address),
        # Diagnostic sensors
        OneControlDeviceCountSensor(coordinator, address),
        OneControlTableIdSensor(coordinator, address),
        OneControlProtocolVersionSensor(coordinator, address),
    ]

    discovered_tanks: set[str] = set()
    discovered_generators: set[str] = set()
    discovered_hour_meters: set[str] = set()
    discovered_covers: set[str] = set()
    discovered_levelers: set[str] = set()
    discovered_tank_alerts: set[str] = set()

    @callback
    def _on_event(event: Any) -> None:
        """Dynamically add sensor entities as new devices appear."""
        new: list[SensorEntity] = []

        items = event if isinstance(event, list) else [event]
        for item in items:
            if isinstance(item, TankLevel):
                key = f"{item.table_id:02x}:{item.device_id:02x}"
                if key not in discovered_tanks:
                    discovered_tanks.add(key)
                    new.append(OneControlTankSensor(coordinator, address, item.table_id, item.device_id))

            elif isinstance(item, GeneratorStatus):
                key = f"{item.table_id:02x}:{item.device_id:02x}"
                if key not in discovered_generators:
                    discovered_generators.add(key)
                    new.extend([
                        OneControlGeneratorSensor(coordinator, address, item.table_id, item.device_id),
                        OneControlGeneratorBatterySensor(coordinator, address, item.table_id, item.device_id),
                        OneControlGeneratorTemperatureSensor(coordinator, address, item.table_id, item.device_id),
                    ])

            elif isinstance(item, HourMeter):
                key = f"{item.table_id:02x}:{item.device_id:02x}"
                if key not in discovered_hour_meters:
                    discovered_hour_meters.add(key)
                    new.append(OneControlHourMeterSensor(coordinator, address, item.table_id, item.device_id))

            elif isinstance(item, CoverStatus):
                key = f"{item.table_id:02x}:{item.device_id:02x}"
                if key not in discovered_covers:
                    discovered_covers.add(key)
                    new.extend([
                        OneControlCoverStateSensor(coordinator, address, item.table_id, item.device_id),
                        OneControlCoverCurrentSensor(coordinator, address, item.table_id, item.device_id),
                    ])

            elif isinstance(item, LevelerStatus):
                key = f"{item.table_id:02x}:{item.device_id:02x}"
                if key not in discovered_levelers:
                    discovered_levelers.add(key)
                    new.extend([
                        OneControlLevelerStatusSensor(coordinator, address, item.table_id, item.device_id),
                        OneControlLevelerAngleSensor(coordinator, address, item.table_id, item.device_id, "x"),
                        OneControlLevelerAngleSensor(coordinator, address, item.table_id, item.device_id, "y"),
                    ])

            elif isinstance(item, TankAlert):
                key = f"{item.table_id:02x}:{item.device_id:02x}"
                if key not in discovered_tank_alerts:
                    discovered_tank_alerts.add(key)
                    new.append(OneControlTankAlertSensor(coordinator, address, item.table_id, item.device_id))

        if new:
            async_add_entities(new)

    coordinator.register_event_callback(_on_event)

    # Pre-discover from coordinator state
    for key, tank in coordinator.tanks.items():
        if key not in discovered_tanks:
            discovered_tanks.add(key)
            entities.append(OneControlTankSensor(coordinator, address, tank.table_id, tank.device_id))
    for key, gen in coordinator.generators.items():
        if key not in discovered_generators:
            discovered_generators.add(key)
            entities.extend([
                OneControlGeneratorSensor(coordinator, address, gen.table_id, gen.device_id),
                OneControlGeneratorBatterySensor(coordinator, address, gen.table_id, gen.device_id),
                OneControlGeneratorTemperatureSensor(coordinator, address, gen.table_id, gen.device_id),
            ])
    for key, hm in coordinator.hour_meters.items():
        if key not in discovered_hour_meters:
            discovered_hour_meters.add(key)
            entities.append(OneControlHourMeterSensor(coordinator, address, hm.table_id, hm.device_id))
    for key, cov in coordinator.covers.items():
        if key not in discovered_covers:
            discovered_covers.add(key)
            entities.extend([
                OneControlCoverStateSensor(coordinator, address, cov.table_id, cov.device_id),
                OneControlCoverCurrentSensor(coordinator, address, cov.table_id, cov.device_id),
            ])
    for key, lev in coordinator.levelers.items():
        if key not in discovered_levelers:
            discovered_levelers.add(key)
            entities.extend([
                OneControlLevelerStatusSensor(coordinator, address, lev.table_id, lev.device_id),
                OneControlLevelerAngleSensor(coordinator, address, lev.table_id, lev.device_id, "x"),
                OneControlLevelerAngleSensor(coordinator, address, lev.table_id, lev.device_id, "y"),
            ])
    for key, alert in coordinator.tank_alerts.items():
        if key not in discovered_tank_alerts:
            discovered_tank_alerts.add(key)
            entities.append(OneControlTankAlertSensor(coordinator, address, alert.table_id, alert.device_id))
    async_add_entities(entities)


# ── Base ──────────────────────────────────────────────────────────────────


class _OneControlSensorBase(CoordinatorEntity[OneControlCoordinator], SensorEntity):
    """Base class for OneControl sensors."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: OneControlCoordinator, address: str) -> None:
        super().__init__(coordinator)
        self._address = address
        mac = address.replace(":", "").lower()
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, address)},
            name=f"OneControl {address}",
            manufacturer="Lippert / LCI",
            model="BLE Gateway",
            connections={("bluetooth", address)},
        )
        self._mac = mac

    @property
    def available(self) -> bool:
        return self.coordinator.data_healthy


# ── System Sensors ────────────────────────────────────────────────────────


class OneControlVoltageSensor(_OneControlSensorBase):
    """System voltage from RvStatus events."""

    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_name = "System Voltage"
    _attr_icon = "mdi:car-battery"

    def __init__(self, coordinator: OneControlCoordinator, address: str) -> None:
        super().__init__(coordinator, address)
        self._attr_unique_id = f"{self._mac}_system_voltage"

    @property
    def available(self) -> bool:
        """Only available when MyRVLink RvStatus voltage is present."""
        if self.coordinator.is_can_ble_gateway:
            return False
        data = self.coordinator.data
        return super().available and bool(data and data.get("voltage") is not None)

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if data and "voltage" in data:
            return data["voltage"]
        return None


class OneControlAcVoltageSensor(_OneControlSensorBase):
    """AC voltage from RvStatus events (extended frame).

    Only available on gateways with AC voltage monitoring capability.
    """

    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_name = "AC Voltage"
    _attr_icon = "mdi:flash"

    def __init__(self, coordinator: OneControlCoordinator, address: str) -> None:
        super().__init__(coordinator, address)
        self._attr_unique_id = f"{self._mac}_ac_voltage"

    @property
    def available(self) -> bool:
        """Only available when AC voltage is present."""
        rv_status = self.coordinator.rv_status
        return super().available and bool(rv_status and rv_status.ac_voltage is not None)

    @property
    def native_value(self) -> float | None:
        rv_status = self.coordinator.rv_status
        if rv_status and rv_status.ac_voltage is not None:
            return rv_status.ac_voltage
        return None


class OneControlTemperatureSensor(_OneControlSensorBase):
    """System temperature from RvStatus events.

    Many OneControl gateways don't have a temperature sensor; the gateway
    returns 0xFFFF / None in that case.  Mark entity unavailable so it
    doesn't clutter the dashboard.
    """

    _attr_native_unit_of_measurement = UnitOfTemperature.FAHRENHEIT
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "System Temperature"
    _attr_icon = "mdi:thermometer"

    def __init__(self, coordinator: OneControlCoordinator, address: str) -> None:
        super().__init__(coordinator, address)
        self._attr_unique_id = f"{self._mac}_system_temperature"

    @property
    def available(self) -> bool:
        """Only available when gateway actually reports a temperature."""
        if self.coordinator.is_can_ble_gateway:
            return False
        data = self.coordinator.data
        return super().available and bool(data and data.get("temperature") is not None)

    @property
    def native_value(self) -> float | None:
        data = self.coordinator.data
        if data and "temperature" in data:
            return data["temperature"]
        return None


# ── Diagnostic Sensors ────────────────────────────────────────────────────


class OneControlDeviceCountSensor(_OneControlSensorBase):
    """Number of CAN bus devices reported by gateway."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Device Count"
    _attr_icon = "mdi:counter"

    def __init__(self, coordinator: OneControlCoordinator, address: str) -> None:
        super().__init__(coordinator, address)
        self._attr_unique_id = f"{self._mac}_device_count"

    @property
    def native_value(self) -> int | None:
        gi = self.coordinator.gateway_info
        return gi.device_count if gi else None


class OneControlTableIdSensor(_OneControlSensorBase):
    """MyRVLink gateway CAN table ID."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Table ID"
    _attr_icon = "mdi:identifier"

    def __init__(self, coordinator: OneControlCoordinator, address: str) -> None:
        super().__init__(coordinator, address)
        self._attr_unique_id = f"{self._mac}_table_id"

    @property
    def available(self) -> bool:
        """IDS-CAN gateways do not expose a meaningful MyRVLink table ID."""
        return super().available and not self.coordinator.is_can_ble_gateway

    @property
    def native_value(self) -> int | None:
        if self.coordinator.is_can_ble_gateway:
            return None
        gi = self.coordinator.gateway_info
        return gi.table_id if gi else None


class OneControlProtocolVersionSensor(_OneControlSensorBase):
    """Gateway protocol version."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Protocol Version"
    _attr_icon = "mdi:information-outline"

    def __init__(self, coordinator: OneControlCoordinator, address: str) -> None:
        super().__init__(coordinator, address)
        self._attr_unique_id = f"{self._mac}_protocol_version"

    @property
    def native_value(self) -> int | None:
        gi = self.coordinator.gateway_info
        return gi.protocol_version if gi else None


# ── Tank Sensors ──────────────────────────────────────────────────────────


class OneControlTankSensor(_OneControlSensorBase):
    """Tank level sensor — created dynamically as tanks are discovered."""

    _attr_native_unit_of_measurement = "%"
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:gauge"

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
    ) -> None:
        super().__init__(coordinator, address)
        self._table_id = table_id
        self._device_id = device_id
        self._key = f"{table_id:02x}:{device_id:02x}"
        self._attr_unique_id = f"{self._mac}_tank_{device_id:02x}"
        self._unsub = coordinator.register_event_callback(self._on_event)

    @property
    def name(self) -> str:
        base = self.coordinator.device_name(self._table_id, self._device_id)
        return f"{base} Level"

    @property
    def native_value(self) -> int | None:
        tank = self.coordinator.tanks.get(self._key)
        return tank.level if tank else None

    async def async_will_remove_from_hass(self) -> None:
        self._unsub()

    @callback
    def _on_event(self, event: Any) -> None:
        items = event if isinstance(event, list) else [event]
        for item in items:
            if (
                isinstance(item, TankLevel)
                and item.table_id == self._table_id
                and item.device_id == self._device_id
            ):
                self.async_write_ha_state()
                return


# ── Generator / Hour Meter ────────────────────────────────────────────────


class OneControlGeneratorSensor(_OneControlSensorBase):
    """Generator running/stopped sensor — event 0x0A."""

    _attr_icon = "mdi:engine"

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
    ) -> None:
        super().__init__(coordinator, address)
        self._table_id = table_id
        self._device_id = device_id
        self._key = f"{table_id:02x}:{device_id:02x}"
        self._attr_unique_id = f"{self._mac}_generator_{device_id:02x}"
        self._unsub = coordinator.register_event_callback(self._on_event)

    @property
    def name(self) -> str:
        base = self.coordinator.device_name(self._table_id, self._device_id)
        return f"{base} Status"

    @property
    def native_value(self) -> str | None:
        gen = self.coordinator.generators.get(self._key)
        if gen is None:
            return None
        return gen.state_name.capitalize()  # Off/Priming/Starting/Running/Stopping

    async def async_will_remove_from_hass(self) -> None:
        self._unsub()

    @callback
    def _on_event(self, event: Any) -> None:
        if (
            isinstance(event, GeneratorStatus)
            and event.table_id == self._table_id
            and event.device_id == self._device_id
        ):
            self.async_write_ha_state()


class OneControlGeneratorBatterySensor(_OneControlSensorBase):
    """Generator battery voltage sensor — event 0x0A."""

    _attr_native_unit_of_measurement = UnitOfElectricPotential.VOLT
    _attr_device_class = SensorDeviceClass.VOLTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:car-battery"

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
    ) -> None:
        super().__init__(coordinator, address)
        self._table_id = table_id
        self._device_id = device_id
        self._key = f"{table_id:02x}:{device_id:02x}"
        self._attr_unique_id = f"{self._mac}_gen_battery_{device_id:02x}"
        self._unsub = coordinator.register_event_callback(self._on_event)

    @property
    def name(self) -> str:
        base = self.coordinator.device_name(self._table_id, self._device_id)
        return f"{base} Battery"

    @property
    def native_value(self) -> float | None:
        gen = self.coordinator.generators.get(self._key)
        if gen is None:
            return None
        return round(gen.battery_voltage, 2)

    async def async_will_remove_from_hass(self) -> None:
        self._unsub()

    @callback
    def _on_event(self, event: Any) -> None:
        if (
            isinstance(event, GeneratorStatus)
            and event.table_id == self._table_id
            and event.device_id == self._device_id
        ):
            self.async_write_ha_state()


class OneControlGeneratorTemperatureSensor(_OneControlSensorBase):
    """Generator temperature sensor — event 0x0A.

    Returns None (unavailable) when the generator reports 0x8000 (not supported)
    or 0x7FFF (sensor invalid).
    """

    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_icon = "mdi:thermometer"

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
    ) -> None:
        super().__init__(coordinator, address)
        self._table_id = table_id
        self._device_id = device_id
        self._key = f"{table_id:02x}:{device_id:02x}"
        self._attr_unique_id = f"{self._mac}_gen_temp_{device_id:02x}"
        self._unsub = coordinator.register_event_callback(self._on_event)

    @property
    def name(self) -> str:
        base = self.coordinator.device_name(self._table_id, self._device_id)
        return f"{base} Temperature"

    @property
    def native_value(self) -> float | None:
        gen = self.coordinator.generators.get(self._key)
        if gen is None or gen.temperature_c is None:
            return None
        return round(gen.temperature_c, 1)

    async def async_will_remove_from_hass(self) -> None:
        self._unsub()

    @callback
    def _on_event(self, event: Any) -> None:
        if (
            isinstance(event, GeneratorStatus)
            and event.table_id == self._table_id
            and event.device_id == self._device_id
        ):
            self.async_write_ha_state()


class OneControlHourMeterSensor(_OneControlSensorBase):
    """Hour meter sensor — event 0x0F."""

    _attr_native_unit_of_measurement = UnitOfTime.HOURS
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_device_class = SensorDeviceClass.DURATION
    _attr_icon = "mdi:timer-outline"

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
    ) -> None:
        super().__init__(coordinator, address)
        self._table_id = table_id
        self._device_id = device_id
        self._key = f"{table_id:02x}:{device_id:02x}"
        self._attr_unique_id = f"{self._mac}_hourmeter_{device_id:02x}"
        self._unsub = coordinator.register_event_callback(self._on_event)

    @property
    def name(self) -> str:
        base = self.coordinator.device_name(self._table_id, self._device_id)
        return f"{base} Hours"

    @property
    def native_value(self) -> float | None:
        hm = self.coordinator.hour_meters.get(self._key)
        return hm.hours if hm else None

    @property
    def extra_state_attributes(self) -> dict | None:
        hm = self.coordinator.hour_meters.get(self._key)
        if hm is None:
            return None
        return {
            "maintenance_due": hm.maintenance_due,
            "maintenance_past_due": hm.maintenance_past_due,
            "error": hm.error,
        }

    async def async_will_remove_from_hass(self) -> None:
        self._unsub()

    @callback
    def _on_event(self, event: Any) -> None:
        if (
            isinstance(event, HourMeter)
            and event.table_id == self._table_id
            and event.device_id == self._device_id
        ):
            self.async_write_ha_state()


# ── Cover State Sensors ────────────────────────────────────────────────


class OneControlCoverStateSensor(_OneControlSensorBase):
    """Cover/Slide/Awning state as a plain-text sensor (Opening/Closing/Stopped).

    Coexists with the real `cover.*` entity (cover.py), which now also
    exposes open/close/stop control backed by current-based auto-stop
    detection — see docs/TECH_SPEC.md § H-Bridge Cover Control. This sensor
    predates that and is kept for a simple text-state view/history separate
    from the cover entity's state machine.
    """

    _attr_icon = "mdi:blinds-horizontal"

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
    ) -> None:
        super().__init__(coordinator, address)
        self._table_id = table_id
        self._device_id = device_id
        self._key = f"{table_id:02x}:{device_id:02x}"
        self._attr_unique_id = f"{self._mac}_cover_{device_id:02x}"
        self._unsub = coordinator.register_event_callback(self._on_event)

    @property
    def name(self) -> str:
        base = self.coordinator.device_name(self._table_id, self._device_id)
        return f"{base}"

    @property
    def native_value(self) -> str | None:
        cov = self.coordinator.covers.get(self._key)
        if not cov:
            return None
        return cov.ha_state.capitalize()  # "Opening", "Closing", "Stopped"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        cov = self.coordinator.covers.get(self._key)
        if not cov:
            return {}
        attrs: dict[str, Any] = {
            "raw_status": f"0x{cov.status:02X}",
            "control_disabled": True,
        }
        if cov.position is not None:
            attrs["position"] = cov.position
        return attrs

    async def async_will_remove_from_hass(self) -> None:
        self._unsub()

    @callback
    def _on_event(self, event: Any) -> None:
        if (
            isinstance(event, CoverStatus)
            and event.table_id == self._table_id
            and event.device_id == self._device_id
        ):
            self.async_write_ha_state()


class OneControlCoverCurrentSensor(_OneControlSensorBase):
    """H-Bridge motor current draw (RELAY_TYPE_2_STATUS_PARAMS bytes 2-3).

    Created for every cover/slide/awning H-bridge device, but reports
    unavailable when the device doesn't populate this field (raw 0xFFFF —
    observed on slides on hardware where only the awning wires it up).
    """

    _attr_icon = "mdi:current-dc"
    _attr_native_unit_of_measurement = UnitOfElectricCurrent.AMPERE
    _attr_device_class = SensorDeviceClass.CURRENT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 2

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
    ) -> None:
        super().__init__(coordinator, address)
        self._table_id = table_id
        self._device_id = device_id
        self._key = f"{table_id:02x}:{device_id:02x}"
        self._attr_unique_id = f"{self._mac}_cover_current_{device_id:02x}"
        self._unsub = coordinator.register_event_callback(self._on_event)

    @property
    def name(self) -> str:
        base = self.coordinator.device_name(self._table_id, self._device_id)
        return f"{base} Motor Current"

    @property
    def available(self) -> bool:
        cov = self.coordinator.covers.get(self._key)
        return super().available and bool(cov and cov.current_draw is not None)

    @property
    def native_value(self) -> float | None:
        cov = self.coordinator.covers.get(self._key)
        return cov.current_draw if cov else None

    async def async_will_remove_from_hass(self) -> None:
        self._unsub()

    @callback
    def _on_event(self, event: Any) -> None:
        if (
            isinstance(event, CoverStatus)
            and event.table_id == self._table_id
            and event.device_id == self._device_id
        ):
            self.async_write_ha_state()


# ── Leveler Sensors ───────────────────────────────────────────────────────


class _OneControlLevelerSensorBase(_OneControlSensorBase):
    """Base for leveler sensors keyed by table_id/device_id.

    Shared by the status and angle sensors below, which both react only to
    LevelerStatus events for their own device.
    """

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
    ) -> None:
        super().__init__(coordinator, address)
        self._table_id = table_id
        self._device_id = device_id
        self._key = f"{table_id:02x}:{device_id:02x}"
        self._unsub = coordinator.register_event_callback(self._on_event)

    async def async_will_remove_from_hass(self) -> None:
        self._unsub()

    @callback
    def _on_event(self, event: Any) -> None:
        items = event if isinstance(event, list) else [event]
        for item in items:
            if (
                isinstance(item, LevelerStatus)
                and item.table_id == self._table_id
                and item.device_id == self._device_id
            ):
                self.async_write_ha_state()
                return


class OneControlLevelerStatusSensor(_OneControlLevelerSensorBase):
    """Leveler status sensor — created dynamically as levelers are discovered.

    Primary state is a priority-ordered summary of the confirmed flag bits
    (moving > excess twist > excess angle > level > not_level); the
    individual flags, console screen, and tilt angles are all exposed as
    attributes too (angles also get their own numeric sensors below, since
    that's the most generally useful new data here). Replaces a prior
    sensor that read the wrong bytes entirely — see protocol/events.py
    LevelerStatus / parse_leveler_status and docs/TECH_SPEC.md § Leveler
    Status for the verified byte layout.
    """

    _attr_icon = "mdi:spirit-level"

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
    ) -> None:
        super().__init__(coordinator, address, table_id, device_id)
        self._attr_unique_id = f"{self._mac}_leveler_status_{device_id:02x}"

    @property
    def name(self) -> str:
        base = self.coordinator.device_name(self._table_id, self._device_id)
        return f"{base} Status"

    @property
    def native_value(self) -> str | None:
        leveler = self.coordinator.levelers.get(self._key)
        if not leveler:
            return None
        if leveler.jacks_moving:
            return "moving"
        if leveler.excess_twist:
            return "excess_twist"
        if leveler.excess_angle:
            return "excess_angle"
        if leveler.is_level:
            return "level"
        return "not_level"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        leveler = self.coordinator.levelers.get(self._key)
        if not leveler:
            return {}
        return {
            "is_level": leveler.is_level,
            "jacks_fully_retracted": leveler.jacks_fully_retracted,
            "jacks_grounded": leveler.jacks_grounded,
            "jacks_moving": leveler.jacks_moving,
            "excess_angle": leveler.excess_angle,
            "excess_twist": leveler.excess_twist,
            # LogicalDeviceLevelerScreenType4 enum value — which console UI
            # screen is active (Home=0, AutoLevel=1, JackMovementManual=2
            # confirmed; the remaining ~14 named values weren't individually
            # decompiled — see docs/TECH_SPEC.md § Leveler Status).
            "screen_selected": leveler.screen_selected,
            "x_angle": leveler.x_angle,
            "y_angle": leveler.y_angle,
        }


class OneControlLevelerAngleSensor(_OneControlLevelerSensorBase):
    """Leveler tilt angle sensor (front/back or left/right), in degrees.

    See protocol/events.py LevelerStatus.x_angle/y_angle — confirmed to the
    tenth of a degree against the console's own readout (docs/TECH_SPEC.md
    § Leveler Status). Not exposed at all by the sensor this replaces;
    likely the most genuinely useful new data here.
    """

    _attr_native_unit_of_measurement = DEGREE
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1
    _attr_icon = "mdi:angle-acute"

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
        axis: str,  # "x" (left/right) or "y" (front/back)
    ) -> None:
        super().__init__(coordinator, address, table_id, device_id)
        self._axis = axis
        label = "left_right" if axis == "x" else "front_back"
        self._attr_unique_id = f"{self._mac}_leveler_{label}_angle_{device_id:02x}"

    @property
    def name(self) -> str:
        base = self.coordinator.device_name(self._table_id, self._device_id)
        suffix = "Left/Right Angle" if self._axis == "x" else "Front/Back Angle"
        return f"{base} {suffix}"

    @property
    def native_value(self) -> float | None:
        leveler = self.coordinator.levelers.get(self._key)
        if not leveler:
            return None
        return leveler.x_angle if self._axis == "x" else leveler.y_angle

    async def async_will_remove_from_hass(self) -> None:
        self._unsub()

    @callback
    def _on_event(self, event: Any) -> None:
        items = event if isinstance(event, list) else [event]
        for item in items:
            if (
                isinstance(item, LevelerStatus)
                and item.table_id == self._table_id
                and item.device_id == self._device_id
            ):
                self.async_write_ha_state()
                return


# ── Tank Alert Sensors ────────────────────────────────────────────────────


class OneControlTankAlertSensor(_OneControlSensorBase):
    """Tank alert sensor — alert type and status."""

    _attr_icon = "mdi:water-alert"

    def __init__(
        self,
        coordinator: OneControlCoordinator,
        address: str,
        table_id: int,
        device_id: int,
    ) -> None:
        super().__init__(coordinator, address)
        self._table_id = table_id
        self._device_id = device_id
        self._key = f"{table_id:02x}:{device_id:02x}"
        self._attr_unique_id = f"{self._mac}_tank_alert_{device_id:02x}"
        self._unsub = coordinator.register_event_callback(self._on_event)

    @property
    def name(self) -> str:
        base = self.coordinator.device_name(self._table_id, self._device_id)
        return f"{base} Alert"

    @property
    def native_value(self) -> str | None:
        alert = self.coordinator.tank_alerts.get(self._key)
        if not alert:
            return None
        alert_types = {0: "connectivity", 1: "low_level", 2: "high_level"}
        alert_type_str = alert_types.get(alert.alert_type, f"unknown_{alert.alert_type}")
        return "triggered" if alert.is_triggered else f"{alert_type_str}_clear"

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        alert = self.coordinator.tank_alerts.get(self._key)
        if not alert:
            return {}
        return {
            "alert_type": {0: "connectivity", 1: "low_level", 2: "high_level"}.get(
                alert.alert_type, f"unknown_{alert.alert_type}"
            ),
            "is_triggered": alert.is_triggered,
        }

    async def async_will_remove_from_hass(self) -> None:
        self._unsub()

    @callback
    def _on_event(self, event: Any) -> None:
        if (
            isinstance(event, TankAlert)
            and event.table_id == self._table_id
            and event.device_id == self._device_id
        ):
            self.async_write_ha_state()
