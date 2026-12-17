# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Capteurs des plannings de la batterie (lus au poll REST, sans appel en plus)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .buffers import serial_for_uid
from .coordinator import BeemCoordinator
from .entity import battery_device_info
from .schedules import SCHEDULE_SWITCH_KEYS, current_periods

# Clé de control-parameters -> (suffixe de l'unique_id, translation_key).
SCHEDULE_SENSORS = {
    "chargeFromGridSchedules": "charge_from_grid_schedule",
    "preventDischargeSchedules": "prevent_discharge_schedule",
}


class BeemScheduleSensor(CoordinatorEntity[BeemCoordinator], SensorEntity):
    """Nombre de plages d'un planning ; la liste est dans l'attribut periods."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:calendar-clock"

    def __init__(self, coordinator: BeemCoordinator, serial: str, key: str) -> None:
        super().__init__(coordinator)
        self._serial = serial_for_uid(serial)
        self._key = key
        name = SCHEDULE_SENSORS[key]
        self._attr_unique_id = f"beem_{self._serial}_{name}"
        self._attr_translation_key = name
        self._attr_device_info = battery_device_info(self._serial)

    @property
    def _control_params(self) -> dict[str, Any]:
        battery = (self.coordinator.data.get("batteries_by_serial") or {}).get(
            self._serial.upper()
        ) or {}
        params = battery.get("control_parameters")
        return params if isinstance(params, dict) else {}

    @property
    def available(self) -> bool:
        return super().available and isinstance(
            self._control_params.get(self._key), list
        )

    @property
    def native_value(self) -> int:
        return len(current_periods(self._control_params.get(self._key)))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        params = self._control_params
        return {
            "periods": [p.label for p in current_periods(params.get(self._key))],
            "enabled": params.get(SCHEDULE_SWITCH_KEYS[self._key]),
        }


def schedule_entities(coordinator: BeemCoordinator) -> list[BeemScheduleSensor]:
    return [
        BeemScheduleSensor(coordinator, serial, key)
        for serial, battery in (
            coordinator.data.get("batteries_by_serial") or {}
        ).items()
        if isinstance(battery, dict) and battery.get("id")
        for key in SCHEDULE_SENSORS
    ]
