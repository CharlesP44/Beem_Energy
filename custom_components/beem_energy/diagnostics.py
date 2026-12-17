# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Diagnostics : seules les clés listées ici sont exportées (liste blanche)."""

import re
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .coordinator import BeemConfigEntry

# Identifiants masqués, même s'ils sont demandés plus bas.
TO_REDACT = {"email", "user_id", "client_id"}

BATTERY_FIELDS = (
    "id",
    "firmwareVersion",
    "workingModeLabel",
    "soc",
    "globalSoh",
    "numberOfCycles",
    "numberOfModules",
    "capacityInKwh",
    "maxPower",
    "isBatteryWorkingModeOk",
    "isBatteryInBackupMode",
    "lastKnownMeasureDate",
    "batteryPower",
    "solarPower",
    "meterPower",
    "inverterPower",
    "mppt1Power",
    "mppt2Power",
    "mppt3Power",
    "ledBrightness",
    "_live_error",
)
CONTROL_FIELDS = (
    "mode",
    "canChangeMode",
    "allowChargeFromGrid",
    "preventDischarge",
    "chargeFromGridMaxPower",
    "minSoc",
    "maxSoc",
)
SOLAR_FIELDS = (
    "mpptId",
    "orientation",
    "tilt",
    "peakPower",
    "solarPanelsInParallel",
    "solarPanelsInSeries",
)
BEEMBOX_FIELDS = ("id", "power", "lastAlive")
BEEMBOX_SUMMARY_FIELDS = (
    "wattHour",
    "totalDay",
    "totalMonth",
    "lastDbm",
    "lastProduction",
)


def _pick(source: Any, fields: tuple[str, ...]) -> dict[str, Any]:
    if not isinstance(source, dict):
        return {}
    return {key: source[key] for key in fields if key in source}


class SerialMasker:
    """Remplace chaque numéro de série par device_1, device_2…

    Le même numéro donne toujours le même alias (casse ignorée), qu'il
    apparaisse comme clé, comme valeur ou dans un topic MQTT.
    """

    def __init__(self, serials: list[Any]) -> None:
        self._aliases: dict[str, str] = {}
        for serial in serials:
            if (
                isinstance(serial, str)
                and serial
                and serial.upper() not in self._aliases
            ):
                self._aliases[serial.upper()] = f"device_{len(self._aliases) + 1}"
        # Les plus longs d'abord, pour qu'un numéro n'en masque pas un autre.
        ordered = sorted(self._aliases, key=len, reverse=True)
        self._pattern = (
            re.compile("|".join(re.escape(s) for s in ordered), re.IGNORECASE)
            if ordered
            else None
        )

    def text(self, value: str) -> str:
        if self._pattern is None:
            return value
        return self._pattern.sub(lambda m: self._aliases[m.group(0).upper()], value)

    def mask(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {
                (self.text(k) if isinstance(k, str) else k): self.mask(v)
                for k, v in value.items()
            }
        if isinstance(value, list | tuple):
            return [self.mask(v) for v in value]
        return value


def _keys(source: Any) -> list[str]:
    """Noms des clés reçues (sans les valeurs) : utile pour suivre l'API."""
    return sorted(source) if isinstance(source, dict) else []


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BeemConfigEntry
) -> dict[str, Any]:
    """Return diagnostics for a config entry."""
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    session = runtime.mqtt_session
    mqtt_running = session is not None and session.connected
    data = coordinator.data or {}

    batteries = {}
    for serial, battery in (data.get("batteries_by_serial") or {}).items():
        batteries[serial] = {
            **_pick(battery, BATTERY_FIELDS),
            "control_parameters": _pick(
                battery.get("control_parameters"), CONTROL_FIELDS
            ),
            "solar_equipments": [
                _pick(eq, SOLAR_FIELDS) for eq in battery.get("solarEquipments") or []
            ],
            "received_keys": _keys(battery),
        }

    summaries = data.get("beemboxes_summary_by_id") or {}
    beemboxes = {
        box_id: {
            **_pick(box, BEEMBOX_FIELDS),
            "summary": _pick(summaries.get(box_id), BEEMBOX_SUMMARY_FIELDS),
            "summary_keys": _keys(summaries.get(box_id)),
        }
        for box_id, box in (data.get("beemboxes_by_id") or {}).items()
    }

    status = "OK"
    if not mqtt_running:
        status = "MQTT disconnected"
    if not coordinator.last_update_success:
        status = "REST unavailable"

    diagnostics = {
        "entry_info": {
            "entry_id": entry.entry_id,
            "email": entry.data.get("email"),
            "user_id": runtime.user_id,
            "client_id": runtime.client_id,
            "options": dict(entry.options),
        },
        "mqtt": {
            "cloud_connected": runtime.cloud_mqtt_connected,
            "status": "connected" if mqtt_running else "disconnected",
            "topics": list(getattr(session, "topics", []) or []),
            "energyswitch_online": dict(runtime.brain_state),
        },
        "rest_status": {
            "last_update_success": coordinator.last_update_success,
            "main_battery_serial": data.get("main_battery_serial"),
            "energyswitch_serials": [
                es.get("serialNumber") for es in data.get("energyswitches") or []
            ],
        },
        "batteries": batteries,
        "beemboxes": beemboxes,
        "integration_status": status,
    }
    masker = SerialMasker(
        [
            *(data.get("batteries_by_serial") or {}),
            data.get("main_battery_serial"),
            *(es.get("serialNumber") for es in data.get("energyswitches") or []),
            *runtime.energyswitch_serials,
            runtime.energyswitch_serial,
            *runtime.brain_state,
            *(
                bat.get("serialNumber")
                for bat in (data.get("batteries_by_serial") or {}).values()
                if isinstance(bat, dict)
            ),
        ]
    )
    return async_redact_data(masker.mask(diagnostics), TO_REDACT)
