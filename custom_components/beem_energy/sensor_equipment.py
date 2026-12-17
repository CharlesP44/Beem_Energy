# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Capteurs REST des panneaux solaires (MPPT) et des BeemBox."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from beem_energy import parse_datetime
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    DEGREE,
    SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
)
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .buffers import serial_for_uid
from .const import DOMAIN
from .coordinator import BeemCoordinator
from .entity import legacy_entity_id, via_battery_fields

SOLAR_EQUIPMENT_SENSORS: tuple[SensorEntityDescription, ...] = (
    SensorEntityDescription(
        key="mpptId", translation_key="mppt_id", icon="mdi:identifier"
    ),
    SensorEntityDescription(
        key="orientation",
        translation_key="orientation",
        icon="mdi:compass-outline",
        native_unit_of_measurement=DEGREE,
    ),
    SensorEntityDescription(
        key="tilt",
        translation_key="tilt",
        icon="mdi:sun-angle-outline",
        native_unit_of_measurement=DEGREE,
    ),
    SensorEntityDescription(
        key="peakPower",
        translation_key="peak_power",
        icon="mdi:solar-power",
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    SensorEntityDescription(
        key="solarPanelsInParallel",
        translation_key="solar_panels_in_parallel",
        icon="mdi:equal",
    ),
    SensorEntityDescription(
        key="solarPanelsInSeries",
        translation_key="solar_panels_in_series",
        icon="mdi:align-vertical-bottom",
    ),
)


class SolarEquipmentSensor(CoordinatorEntity[BeemCoordinator], SensorEntity):
    """Caractéristique d'un groupe de panneaux (MPPT) d'une batterie."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: BeemCoordinator,
        battery_serial: str,
        equipment_id: str,
        equipment_index: int,
        description: SensorEntityDescription,
        battery_device_id: str,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._battery_serial = serial_for_uid(battery_serial)
        self._equipment_index = equipment_index
        equipment_id = str(equipment_id)
        self._attr_unique_id = f"beem_solar_{self._battery_serial}_{equipment_id}_{description.key.lower()}"
        device_name = f"Beem Solar Equipment {self._battery_serial} - {equipment_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"solar_{self._battery_serial}_{equipment_id}")},
            name=device_name,
            manufacturer="Beem Energy",
            model="MPPT / Solar Equipment",
            # Rattachement à l'appareil de la batterie.
            **via_battery_fields(self._battery_serial, battery_device_id),
        )
        self.entity_id = legacy_entity_id(
            "sensor", device_name, description.key.lower()
        )

    @property
    def native_value(self) -> Any:
        battery = (self.coordinator.data.get("batteries_by_serial") or {}).get(
            self._battery_serial.upper()
        ) or {}
        equipments = battery.get("solarEquipments") or []
        if len(equipments) <= self._equipment_index:
            return None
        return equipments[self._equipment_index].get(self.entity_description.key)


@dataclass(frozen=True, kw_only=True)
class BeemBoxSensorDescription(SensorEntityDescription):
    """Valeur du résumé mensuel d'une BeemBox. key : suffixe de l'unique_id."""

    # Clé dans le résumé renvoyé par l'API (/box/summary).
    summary_key: str
    # Nom (français) des versions précédentes : sert à garder les entity_id.
    legacy_name: str


BEEMBOX_SENSORS: tuple[BeemBoxSensorDescription, ...] = (
    # À confirmer sur un vrai compte BeemBox : l'API nomme cette valeur
    # « wattHour », elle est exposée comme une puissance instantanée (W).
    BeemBoxSensorDescription(
        key="power",
        summary_key="wattHour",
        legacy_name="Puissance",
        translation_key="beembox_power",
        icon="mdi:solar-power",
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
    ),
    BeemBoxSensorDescription(
        key="today",
        summary_key="totalDay",
        legacy_name="Production Aujourd'hui",
        translation_key="beembox_today",
        icon="mdi:counter",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    BeemBoxSensorDescription(
        key="month",
        summary_key="totalMonth",
        legacy_name="Production du Mois",
        translation_key="beembox_month",
        icon="mdi:calendar-month",
        native_unit_of_measurement=UnitOfEnergy.WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
    ),
    BeemBoxSensorDescription(
        key="wifi",
        summary_key="lastDbm",
        legacy_name="Signal WiFi",
        translation_key="beembox_wifi",
        icon="mdi:wifi",
        native_unit_of_measurement=SIGNAL_STRENGTH_DECIBELS_MILLIWATT,
        device_class=SensorDeviceClass.SIGNAL_STRENGTH,
        state_class=SensorStateClass.MEASUREMENT,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
    BeemBoxSensorDescription(
        key="last_production",
        summary_key="lastProduction",
        legacy_name="Dernière Production",
        translation_key="beembox_last_production",
        icon="mdi:clock-outline",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
    ),
)


class BeemBoxSensor(CoordinatorEntity[BeemCoordinator], SensorEntity):
    """Production d'une BeemBox (résumé du mois en cours)."""

    entity_description: BeemBoxSensorDescription
    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: BeemCoordinator,
        box_id: str,
        description: BeemBoxSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._box_id = str(box_id)
        self._attr_unique_id = f"beembox_{self._box_id}_{description.key}".lower()
        box_info = (coordinator.data.get("beemboxes_by_id") or {}).get(self._box_id)
        device_name = (box_info or {}).get("name") or f"BeemBox {self._box_id}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"beembox_{self._box_id}")},
            name=device_name,
            manufacturer="Beem Energy",
            model="BeemOn / PnP",
        )
        self.entity_id = legacy_entity_id(
            "sensor", device_name, description.legacy_name
        )

    @property
    def _summary(self) -> dict[str, Any] | None:
        return (self.coordinator.data.get("beemboxes_summary_by_id") or {}).get(
            self._box_id
        )

    @property
    def native_value(self) -> Any:
        value = (self._summary or {}).get(self.entity_description.summary_key)
        if self.device_class == SensorDeviceClass.TIMESTAMP:
            return value if isinstance(value, datetime) else parse_datetime(value)
        return value

    @property
    def available(self) -> bool:
        return super().available and self._summary is not None
