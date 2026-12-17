# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Service set_schedule : plages de charge réseau ou de blocage de décharge."""

from __future__ import annotations

import voluptuous as vol
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from ..const import DOMAIN
from ..schedules import SCHEDULE_TYPES, parse_periods
from .export_csv import loaded_entry_for_device

SERVICE_SET_SCHEDULE = "set_schedule"

SET_SCHEDULE_SCHEMA = vol.Schema(
    {
        vol.Required("device"): cv.string,
        vol.Required("type"): vol.In(list(SCHEDULE_TYPES)),
        vol.Optional("periods", default=list): vol.All(cv.ensure_list, [dict]),
    }
)


async def async_set_schedule(call: ServiceCall) -> None:
    hass = call.hass
    device_id = call.data["device"]
    entry = loaded_entry_for_device(hass, device_id)
    coordinator = entry.runtime_data.coordinator
    device = dr.async_get(hass).async_get(device_id)
    batteries = coordinator.batteries_by_serial
    battery = next(
        (
            batteries[value.upper()]
            for domain, value in device.identifiers
            if domain == DOMAIN and str(value).upper() in batteries
        ),
        None,
    )
    if not battery or not battery.get("id"):
        raise ServiceValidationError(
            f"L'appareil {device.name or device_id} n'est pas une batterie Beem."
        )
    periods = parse_periods(call.data.get("periods"))
    await coordinator.async_set_schedule(
        int(battery["id"]), SCHEDULE_TYPES[call.data["type"]], periods
    )


def async_register_schedule_services(hass: HomeAssistant) -> None:
    hass.services.async_register(
        DOMAIN, SERVICE_SET_SCHEDULE, async_set_schedule, schema=SET_SCHEDULE_SCHEMA
    )
