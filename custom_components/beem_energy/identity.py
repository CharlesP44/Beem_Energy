# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Identification des requêtes de Home Assistant auprès de Beem.

Demandé par Beem pour distinguer les requêtes de Home Assistant de celles de
son application.
"""

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_loaded_integration

from .const import DOMAIN


def user_agent(hass: HomeAssistant) -> str:
    """Complément du User-Agent de pybeem : « HomeAssistant/x beem_energy/y »."""
    try:
        version = async_get_loaded_integration(hass, DOMAIN).version
    except Exception:  # intégration pas encore chargée
        version = None
    return f"HomeAssistant/{HA_VERSION} {DOMAIN}/{version or 'unknown'}"
