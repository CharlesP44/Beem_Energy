# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Capteurs de l'EnergySwitch (mesures MQTT poussées sur le topic brain/*)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    UnitOfApparentPower,
    UnitOfElectricCurrent,
    UnitOfElectricPotential,
    UnitOfEnergy,
    UnitOfFrequency,
    UnitOfPower,
)
from homeassistant.helpers.device_registry import DeviceInfo

from .buffers import MqttBuffer, serial_for_uid
from .const import DOMAIN
from .entity import SIGNAL_BEEM_ES_UPDATE, BeemSignalSensor, legacy_entity_id


@dataclass(frozen=True, kw_only=True)
class BeemEnergySwitchSensorDescription(SensorEntityDescription):
    """Mesure d'un canal. key : clé canonique de pybeem (power, voltage...)."""

    # Nom anglais des versions précédentes : sert à garder les entity_id.
    legacy_name: str


def _es(key, legacy_name, unit, device_class, icon, state_class=None):
    return BeemEnergySwitchSensorDescription(
        key=key,
        translation_key=f"es_{key}",
        legacy_name=legacy_name,
        native_unit_of_measurement=unit,
        device_class=device_class,
        state_class=state_class or SensorStateClass.MEASUREMENT,
        icon=icon,
    )


ENERGYSWITCH_SENSORS: tuple[BeemEnergySwitchSensorDescription, ...] = (
    _es("power", "Power", UnitOfPower.WATT, SensorDeviceClass.POWER, "mdi:flash"),
    _es(
        "apparent_power",
        "Apparent Power",
        UnitOfApparentPower.VOLT_AMPERE,
        SensorDeviceClass.APPARENT_POWER,
        "mdi:flash-outline",
    ),
    _es(
        "voltage",
        "Voltage",
        UnitOfElectricPotential.VOLT,
        SensorDeviceClass.VOLTAGE,
        "mdi:alpha-v-circle",
    ),
    _es(
        "current",
        "Current",
        UnitOfElectricCurrent.AMPERE,
        SensorDeviceClass.CURRENT,
        "mdi:sine-wave",
    ),
    _es(
        "freq",
        "Frequency",
        UnitOfFrequency.HERTZ,
        SensorDeviceClass.FREQUENCY,
        "mdi:sine-wave",
    ),
    _es("pf", "Power Factor", None, SensorDeviceClass.POWER_FACTOR, "mdi:cosine-wave"),
    _es(
        "energy_active_total",
        "Energy Active Total",
        UnitOfEnergy.WATT_HOUR,
        SensorDeviceClass.ENERGY,
        "mdi:counter",
        SensorStateClass.TOTAL_INCREASING,
    ),
    _es(
        "energy_active_returned_total",
        "Energy Active Returned Total",
        UnitOfEnergy.WATT_HOUR,
        SensorDeviceClass.ENERGY,
        "mdi:counter",
        SensorStateClass.TOTAL_INCREASING,
    ),
)


class BeemEnergySwitchSensor(BeemSignalSensor):
    """Mesure d'un canal de l'EnergySwitch.

    Pas de restauration de l'état au démarrage : sans mesure fraîche, le
    capteur est indisponible, une valeur restaurée ne serait jamais affichée.
    """

    entity_description: BeemEnergySwitchSensorDescription
    _unrecorded_attributes = frozenset({"last_update_utc"})

    def __init__(
        self,
        serial: str,
        channel: int,
        description: BeemEnergySwitchSensorDescription,
        mqtt_buffer: MqttBuffer,
    ) -> None:
        self.entity_description = description
        self._serial = serial_for_uid(serial)
        self._channel = channel
        self._buffer_key = f"ch{channel}_{description.key}"
        self._mqtt_buffer = mqtt_buffer
        self._signal = f"{SIGNAL_BEEM_ES_UPDATE}_{self._serial}"
        self._attr_unique_id = f"beem_es_{self._serial}_ch{channel}_{description.key}"
        self._attr_translation_placeholders = {"channel": str(channel)}
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, f"energyswitch_{self._serial}")},
            name=f"Beem EnergySwitch {self._serial}",
            manufacturer="Beem Energy",
            model="EnergySwitch",
        )
        self.entity_id = legacy_entity_id(
            "sensor", "ES", self._serial, f"Ch {channel}", description.legacy_name
        )

    @property
    def native_value(self) -> Any:
        return self._mqtt_buffer.value(self._buffer_key)

    @property
    def available(self) -> bool:
        """Indisponible si l'EnergySwitch n'a rien publié dans la fenêtre de fraîcheur."""
        return self._mqtt_buffer.is_fresh() and self.native_value is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        _, ts = self._mqtt_buffer.get(self._buffer_key)
        return {
            "channel": self._channel,
            "last_update_utc": ts.isoformat() if isinstance(ts, datetime) else None,
        }
