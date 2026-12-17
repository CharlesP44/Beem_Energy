# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Bases communes des entités Beem : appareils, signaux et entity_id."""

from __future__ import annotations

import inspect
from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import slugify

from .buffers import serial_for_uid
from .const import DOMAIN

SIGNAL_BEEM_BATTERY_UPDATE = "beem_battery_update"
SIGNAL_BEEM_ES_UPDATE = "beem_es_update"

# HA 2026.8 remplace via_device (identifiant) par via_device_id (id du
# registre). Les versions plus anciennes n'acceptent que via_device.
SUPPORTS_VIA_DEVICE_ID = (
    "via_device_id"
    in inspect.signature(dr.DeviceRegistry.async_get_or_create).parameters
)


def battery_device_name(serial: str) -> str:
    return f"Batterie Beem {serial_for_uid(serial)}"


def battery_device_fields(serial: str) -> dict[str, Any]:
    """Champs de l'appareil « batterie », en dict ordinaire.

    À passer tel quel à ``DeviceRegistry.async_get_or_create(**...)`` : depuis
    HA 2026.12, DeviceInfo est une dataclass et la dépaqueter (``**``) est
    déprécié (cassé en HA 2027.12).
    """
    serial = serial_for_uid(serial)
    return {
        "identifiers": {(DOMAIN, serial)},
        "name": battery_device_name(serial),
        "manufacturer": "Beem Energy",
        "model": "Beem Battery",
    }


def battery_device_info(serial: str) -> DeviceInfo:
    """Appareil « batterie » auquel sont rattachées les entités d'une batterie."""
    return DeviceInfo(**battery_device_fields(serial))


def via_battery_fields(battery_serial: str, battery_device_id: str) -> dict[str, Any]:
    """Champ de rattachement à l'appareil batterie, selon la version de HA.

    À passer au constructeur de DeviceInfo : depuis HA 2026.12, affecter
    ``device_info["via_device_id"]`` après coup est déprécié.
    """
    if SUPPORTS_VIA_DEVICE_ID:
        return {"via_device_id": battery_device_id}
    return {"via_device": (DOMAIN, serial_for_uid(battery_serial))}


def legacy_entity_id(domain: str, *parts: str) -> str:
    """entity_id des versions précédentes (noms non traduits).

    Les noms des entités sont maintenant traduits : sans cela, une nouvelle
    installation obtiendrait des entity_id différents de ceux documentés et
    utilisés dans les tableaux de bord. Une entité déjà enregistrée garde
    toujours l'entity_id du registre.
    """
    return f"{domain}.{slugify(' '.join(parts))}"


class BeemSignalSensor(SensorEntity):
    """Capteur mis à jour par signal (MQTT, REST, fraîcheur), sans polling."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _signal: str

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, self._signal, self.async_write_ha_state)
        )


class BeemBatterySensor(BeemSignalSensor):
    """Capteur rattaché à une batterie, relu à chaque signal de cette batterie."""

    def __init__(
        self,
        serial: str,
        uid_key: str,
        translation_key: str,
        legacy_name: str | None = None,
    ) -> None:
        """uid_key : suffixe de l'unique_id (inchangé depuis les premières versions).

        legacy_name : fin de l'ancien entity_id, si elle diffère de uid_key.
        """
        self._serial = serial_for_uid(serial)
        self._signal = f"{SIGNAL_BEEM_BATTERY_UPDATE}_{self._serial}"
        self._attr_unique_id = f"beem_{self._serial}_{uid_key}"
        self._attr_translation_key = translation_key
        self._attr_device_info = battery_device_info(self._serial)
        self.entity_id = legacy_entity_id(
            "sensor", battery_device_name(self._serial), legacy_name or uid_key
        )
