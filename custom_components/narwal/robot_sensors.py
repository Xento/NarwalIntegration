"""Robot hardware sensors from the developer/robot_sensor_info broadcast.

The robot only sends RobotSensorData while the topic subscription asks for it
(TopicDuration field 8); the app does so in its diagnosis tool. The entities
are disabled by default, and the integration only asks for the data while at
least one of them is enabled.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfTemperature

from .coordinator import NarwalCoordinator
from .entity import NarwalEntity

# Data older than this is treated as unavailable (broadcast every 2 s).
SENSOR_DATA_MAX_AGE = 15.0

CLEAN_WATER_TANK_STATES = {1: "empty", 2: "partial", 3: "full"}
SEWAGE_TANK_STATES = {1: "not_full", 2: "full"}


def fresh_sensor_data(coordinator: NarwalCoordinator) -> dict[str, Any] | None:
    """Return RobotSensorData if a broadcast arrived recently."""
    state = coordinator.client.state
    data = state.robot_sensor_data
    if data is None or time.monotonic() - state.robot_sensor_time > SENSOR_DATA_MAX_AGE:
        return None
    return data


def _flag(field: str) -> Callable[[dict[str, Any]], bool]:
    # proto3 omits false: a missing field in a fresh message is false.
    return lambda d: bool(d.get(field))


def _any_flag(*fields: str) -> Callable[[dict[str, Any]], bool]:
    return lambda d: any(bool(d.get(f)) for f in fields)


def _enum(field: str, names: dict[int, str]) -> Callable[[dict[str, Any]], str | None]:
    return lambda d: names.get(d.get(field, 0))


def _float(field: str) -> Callable[[dict[str, Any]], float | None]:
    def read(d: dict[str, Any]) -> float | None:
        import struct

        v = d.get(field)
        if v is None:
            return None
        if isinstance(v, int):  # fixed64 bit pattern
            return round(struct.unpack("<d", struct.pack("<Q", v & (2**64 - 1)))[0], 1)
        return round(float(v), 1)

    return read


@dataclass(frozen=True, kw_only=True)
class RobotBinarySensorDescription(BinarySensorEntityDescription):
    """A flag of RobotSensorData."""

    value_fn: Callable[[dict[str, Any]], bool]


@dataclass(frozen=True, kw_only=True)
class RobotSensorDescription(SensorEntityDescription):
    """A value of RobotSensorData."""

    value_fn: Callable[[dict[str, Any]], Any]


ROBOT_BINARY_SENSORS: tuple[RobotBinarySensorDescription, ...] = (
    RobotBinarySensorDescription(
        key="robot_mop_left_installed", translation_key="robot_mop_left_installed",
        device_class=BinarySensorDeviceClass.PLUG, value_fn=_flag("11"),
    ),
    RobotBinarySensorDescription(
        key="robot_mop_right_installed", translation_key="robot_mop_right_installed",
        device_class=BinarySensorDeviceClass.PLUG, value_fn=_flag("12"),
    ),
    RobotBinarySensorDescription(
        key="robot_roll_brush_installed", translation_key="robot_roll_brush_installed",
        device_class=BinarySensorDeviceClass.PLUG, value_fn=_flag("13"),
    ),
    RobotBinarySensorDescription(
        key="robot_dust_bag_installed", translation_key="robot_dust_bag_installed",
        device_class=BinarySensorDeviceClass.PLUG, value_fn=_flag("15"),
    ),
    RobotBinarySensorDescription(
        key="robot_dust_box_installed", translation_key="robot_dust_box_installed",
        device_class=BinarySensorDeviceClass.PLUG, value_fn=_flag("16"),
    ),
    RobotBinarySensorDescription(
        key="robot_charger_contact", translation_key="robot_charger_contact",
        device_class=BinarySensorDeviceClass.PLUG, value_fn=_flag("23"),
    ),
    RobotBinarySensorDescription(
        key="robot_bumper", translation_key="robot_bumper",
        value_fn=_any_flag("1", "2", "3", "4", "5"),
    ),
    RobotBinarySensorDescription(
        key="robot_cliff", translation_key="robot_cliff",
        value_fn=_any_flag("6", "7", "8", "9", "10"),
    ),
)

ROBOT_SENSORS: tuple[RobotSensorDescription, ...] = (
    RobotSensorDescription(
        key="robot_clean_water_tank", translation_key="robot_clean_water_tank",
        device_class=SensorDeviceClass.ENUM, options=list(CLEAN_WATER_TANK_STATES.values()),
        value_fn=_enum("27", CLEAN_WATER_TANK_STATES),
    ),
    RobotSensorDescription(
        key="robot_sewage_tank", translation_key="robot_sewage_tank",
        device_class=SensorDeviceClass.ENUM, options=list(SEWAGE_TANK_STATES.values()),
        value_fn=_enum("28", SEWAGE_TANK_STATES),
    ),
    RobotSensorDescription(
        key="robot_temperature", translation_key="robot_temperature",
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        state_class=SensorStateClass.MEASUREMENT, value_fn=_float("18"),
    ),
    RobotSensorDescription(
        key="robot_humidity", translation_key="robot_humidity",
        device_class=SensorDeviceClass.HUMIDITY, native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT, value_fn=_float("17"),
    ),
    RobotSensorDescription(
        key="robot_dust_density", translation_key="robot_dust_density",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: int(d.get("22", 0)),
    ),
)


class _RobotSensorMixin(NarwalEntity):
    """Shared wiring: ask for the data while enabled, unavailable when stale."""

    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: NarwalCoordinator, description) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._attr_unique_id = f"{coordinator.config_entry.data['device_id']}_{description.key}"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        client = self.coordinator.client
        users = getattr(client, "_sensor_data_users", 0) + 1
        client._sensor_data_users = users
        if not client.sensor_data_wanted:
            client.sensor_data_wanted = True
            # Renew now so the robot starts sending without waiting a cycle.
            await client.subscribe_to_topics(client._topic_subscription_schedule()[0])

    async def async_will_remove_from_hass(self) -> None:
        client = self.coordinator.client
        client._sensor_data_users = max(0, getattr(client, "_sensor_data_users", 1) - 1)
        if client._sensor_data_users == 0:
            client.sensor_data_wanted = False
        await super().async_will_remove_from_hass()

    @property
    def available(self) -> bool:
        return super().available and fresh_sensor_data(self.coordinator) is not None


class NarwalRobotBinarySensor(_RobotSensorMixin, BinarySensorEntity):
    """A RobotSensorData flag."""

    entity_description: RobotBinarySensorDescription

    @property
    def is_on(self) -> bool | None:
        data = fresh_sensor_data(self.coordinator)
        return None if data is None else self.entity_description.value_fn(data)


class NarwalRobotSensor(_RobotSensorMixin, SensorEntity):
    """A RobotSensorData value."""

    entity_description: RobotSensorDescription

    @property
    def native_value(self) -> Any:
        data = fresh_sensor_data(self.coordinator)
        return None if data is None else self.entity_description.value_fn(data)
