# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Versions firmware des batteries (diagnostic, désactivées par défaut).

Les versions viennent de ``GET /batteries/{id}/firmwares/all``, appelé toutes
les 12 h par un coordinator séparé du poll REST. Tant qu'aucun de ces capteurs
n'est activé, cet appel n'est jamais fait.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from beem_energy import BeemError, BeemRateLimitError, parse_battery_firmwares
from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import (
    CoordinatorEntity,
    DataUpdateCoordinator,
    UpdateFailed,
)

from .buffers import serial_for_uid
from .const import DOMAIN
from .entity import battery_device_info

if TYPE_CHECKING:
    from .coordinator import BeemCoordinator

_LOGGER = logging.getLogger(__name__)

FIRMWARE_UPDATE_INTERVAL = timedelta(hours=12)

# Composants affichés par l'app Beem, dans son ordre.
FIRMWARE_COMPONENTS = ("data-logger", "monitor", "dc-ac", "dc-dc", "bms")


class BeemFirmwareCoordinator(DataUpdateCoordinator[dict[str, dict[str, Any]]]):
    """Réponses ``firmwares/all`` par numéro de série (minuscules).

    Sans entité activée, le coordinator n'a aucun abonné : Home Assistant ne
    planifie alors aucun rafraîchissement et l'API n'est pas appelée.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        main: BeemCoordinator,
        battery_ids: dict[str, int],
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN}_{config_entry.entry_id}_firmware",
            update_interval=FIRMWARE_UPDATE_INTERVAL,
        )
        self._main = main
        self._battery_ids = battery_ids
        self._first_refresh_requested = False

    def async_request_first_refresh(self) -> None:
        """Premier appel, une seule fois, quand un capteur activé apparaît."""
        if self._first_refresh_requested:
            return
        self._first_refresh_requested = True
        self.config_entry.async_create_background_task(
            self.hass, self.async_refresh(), f"{self.name}_first_refresh"
        )

    async def _async_update_data(self) -> dict[str, dict[str, Any]]:
        if self._main.paused:
            # Pas d'appel pendant la pause qui suit un HTTP 429.
            raise self._main._rate_limited(
                "API Beem limitée (HTTP 429) : firmware lu après la pause"
            )
        data = dict(self.data or {})
        errors: list[str] = []
        for serial, battery_id in self._battery_ids.items():
            try:
                data[serial] = await self._main.client.get_battery_firmwares(battery_id)
            except BeemRateLimitError as err:
                self._main.pause_after_rate_limit(err)
                raise self._main._rate_limited(
                    f"API Beem limitée (HTTP 429) : {err}"
                ) from err
            except BeemError as err:
                # La dernière valeur connue est gardée.
                errors.append(f"{serial_for_uid(serial)} : {err}")
        if errors:
            _LOGGER.warning("Versions firmware indisponibles : %s", "; ".join(errors))
        if not data:
            raise UpdateFailed("Versions firmware indisponibles")
        return data


class BeemFirmwareSensor(CoordinatorEntity[BeemFirmwareCoordinator], SensorEntity):
    """Version firmware d'une batterie ou d'un de ses composants."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:chip"

    def __init__(
        self,
        coordinator: BeemFirmwareCoordinator,
        serial: str,
        component: str | None = None,
    ) -> None:
        """component : None pour la version globale de la batterie."""
        super().__init__(coordinator)
        self._serial = serial_for_uid(serial)
        self._component = component
        suffix = component.replace("-", "_") if component else None
        self._attr_unique_id = (
            f"beem_{self._serial}_firmware_{suffix}"
            if suffix
            else f"beem_{self._serial}_firmware"
        )
        self._attr_translation_key = f"firmware_{suffix}" if suffix else "firmware"
        self._attr_device_info = battery_device_info(self._serial)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.coordinator.async_request_first_refresh()

    @property
    def _raw(self) -> dict[str, Any] | None:
        raw = (self.coordinator.data or {}).get(self._serial)
        return raw if isinstance(raw, dict) else None

    @property
    def _component_raw(self) -> dict[str, Any]:
        for item in (self._raw or {}).get("components") or []:
            if isinstance(item, dict) and item.get("component") == self._component:
                return item
        return {}

    @property
    def available(self) -> bool:
        return super().available and self._raw is not None

    @property
    def native_value(self) -> str | None:
        versions = parse_battery_firmwares(self._raw)
        return versions.get(self._component or "global")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        if self._component is None:
            raw = self._raw or {}
            return {
                "target_firmware_version": raw.get("targetFirmwareVersion"),
                "upgrade_status": raw.get("upgradeStatus"),
            }
        item = self._component_raw
        return {
            "upgrade_available": item.get("upgradeAvailable"),
            "upgrade_in_progress": item.get("upgradeInProgress"),
            "upgrade_progression": item.get("upgradeProgression"),
            "upgrade_failed": item.get("upgradeFailed"),
            "upgrading_to_version": item.get("upgradingToVersion"),
        }


def firmware_entities(
    hass: HomeAssistant, entry: ConfigEntry, main: BeemCoordinator, batteries: list
) -> list[BeemFirmwareSensor]:
    """Six capteurs par batterie : version globale puis un par composant."""
    battery_ids: dict[str, int] = {}
    for battery in batteries:
        serial = serial_for_uid(str(battery.get("serialNumber") or "").strip())
        if serial and battery.get("id"):
            battery_ids[serial] = int(battery["id"])
    if not battery_ids:
        return []
    coordinator = BeemFirmwareCoordinator(hass, entry, main, battery_ids)
    entities: list[BeemFirmwareSensor] = []
    for serial in battery_ids:
        entities.append(BeemFirmwareSensor(coordinator, serial))
        entities.extend(
            BeemFirmwareSensor(coordinator, serial, component)
            for component in FIRMWARE_COMPONENTS
        )
    return entities
