# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
from homeassistant.core import HomeAssistant

from .export_csv import async_register_export_services
from .import_statistic import async_register_import_services
from .schedule import async_register_schedule_services


def async_register_services(hass: HomeAssistant) -> None:
    """Enregistre les services du domaine (une seule fois, dans async_setup)."""
    async_register_export_services(hass)
    async_register_import_services(hass)
    async_register_schedule_services(hass)
