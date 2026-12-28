"""RobotSensorData from developer/robot_sensor_info."""

from __future__ import annotations

import struct
from unittest.mock import MagicMock

import blackboxprotobuf

import tests.ha_stubs

tests.ha_stubs.install()

from custom_components.narwal import robot_sensors as rs  # noqa: E402
from narwal_client.client import NarwalClient  # noqa: E402
from narwal_client.models import parse_robot_sensor_info  # noqa: E402

# Captured docked on a Flow 2 (v01.10.31.07).
DOCKED = {"1": {"11": 1, "12": 1, "14": {"2": 1}, "15": 1, "23": 1, "27": 1, "28": 1}}


def _coordinator(data, age: float = 0.0):
    coord = MagicMock()
    coord.client.state.robot_sensor_data = data
    coord.client.state.robot_sensor_time = rs.time.monotonic() - age
    return coord


def _value(descs, key, data):
    return next(d for d in descs if d.key == key).value_fn(data)


def test_parse_message_and_empty_message() -> None:
    assert parse_robot_sensor_info(DOCKED) == DOCKED["1"]
    # A message with every flag false decodes to an empty sub-message.
    assert parse_robot_sensor_info({"1": {}}) == {}
    assert parse_robot_sensor_info({"1": b""}) == {}
    assert parse_robot_sensor_info({}) is None


def test_flags_missing_means_false() -> None:
    data = DOCKED["1"]
    assert _value(rs.ROBOT_BINARY_SENSORS, "robot_mop_left_installed", data) is True
    assert _value(rs.ROBOT_BINARY_SENSORS, "robot_dust_bag_installed", data) is True
    assert _value(rs.ROBOT_BINARY_SENSORS, "robot_charger_contact", data) is True
    assert _value(rs.ROBOT_BINARY_SENSORS, "robot_roll_brush_installed", data) is False
    assert _value(rs.ROBOT_BINARY_SENSORS, "robot_bumper", data) is False
    assert _value(rs.ROBOT_BINARY_SENSORS, "robot_bumper", {"2": 1}) is True
    assert _value(rs.ROBOT_BINARY_SENSORS, "robot_cliff", {"8": 1}) is True


def test_tank_enums_and_doubles() -> None:
    data = DOCKED["1"]
    assert _value(rs.ROBOT_SENSORS, "robot_clean_water_tank", data) == "empty"
    assert _value(rs.ROBOT_SENSORS, "robot_sewage_tank", data) == "not_full"
    assert _value(rs.ROBOT_SENSORS, "robot_clean_water_tank", {}) is None
    bits = struct.unpack("<Q", struct.pack("<d", 23.46))[0]
    assert _value(rs.ROBOT_SENSORS, "robot_temperature", {"18": bits}) == 23.5
    assert _value(rs.ROBOT_SENSORS, "robot_humidity", {"17": 41.0}) == 41.0
    assert _value(rs.ROBOT_SENSORS, "robot_dust_density", {}) == 0


def test_stale_data_is_unavailable() -> None:
    assert rs.fresh_sensor_data(_coordinator(DOCKED["1"])) == DOCKED["1"]
    assert rs.fresh_sensor_data(_coordinator(DOCKED["1"], age=60)) is None
    assert rs.fresh_sensor_data(_coordinator(None)) is None


def test_subscription_asks_for_sensor_data_only_when_wanted() -> None:
    client = NarwalClient("10.0.0.1")
    plain, _ = blackboxprotobuf.decode_message(client._build_topic_subscription(60))
    assert "8" not in plain["1"]
    client.sensor_data_wanted = True
    wanted, _ = blackboxprotobuf.decode_message(client._build_topic_subscription(60))
    assert wanted["1"]["8"] == 2000


def test_broadcast_updates_state() -> None:
    client = NarwalClient("10.0.0.1")
    client._update_robot_sensor_data(DOCKED)
    assert client.state.robot_sensor_data == DOCKED["1"]
    assert client.state.robot_sensor_time > 0
