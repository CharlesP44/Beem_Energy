# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Flux d'options de l'intégration Beem Energy."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import ConfigFlowResult, OptionsFlow
from homeassistant.const import Platform
from homeassistant.helpers.selector import EntitySelector, EntitySelectorConfig

from .const import (
    CONF_EXTRA_PRODUCTION,
    CONF_FRESHNESS_WINDOW,
    CONF_INCLUDE_BEEMBOXES,
    CONF_KEEPALIVE_ENABLED,
    CONF_KEEPALIVE_INTERVAL,
    CONF_REST_POLL_INTERVAL,
    DEFAULT_FRESHNESS_WINDOW,
    DEFAULT_INCLUDE_BEEMBOXES,
    DEFAULT_KEEPALIVE_ENABLED,
    DEFAULT_KEEPALIVE_INTERVAL,
    DEFAULT_REST_POLL_INTERVAL,
    MAX_KEEPALIVE_INTERVAL,
    MIN_KEEPALIVE_INTERVAL,
)

OPTIONS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_FRESHNESS_WINDOW, default=DEFAULT_FRESHNESS_WINDOW): vol.All(
            vol.Coerce(int), vol.Range(min=10, max=3600)
        ),
        vol.Required(
            CONF_REST_POLL_INTERVAL, default=DEFAULT_REST_POLL_INTERVAL
        ): vol.All(vol.Coerce(int), vol.Range(min=30, max=3600)),
        vol.Required(CONF_KEEPALIVE_ENABLED, default=DEFAULT_KEEPALIVE_ENABLED): bool,
        vol.Required(
            CONF_KEEPALIVE_INTERVAL, default=DEFAULT_KEEPALIVE_INTERVAL
        ): vol.All(
            vol.Coerce(int),
            vol.Range(min=MIN_KEEPALIVE_INTERVAL, max=MAX_KEEPALIVE_INTERVAL),
        ),
        # Bilan « consommation de la maison » : productions hors batterie.
        vol.Required(CONF_INCLUDE_BEEMBOXES, default=DEFAULT_INCLUDE_BEEMBOXES): bool,
        vol.Optional(CONF_EXTRA_PRODUCTION, default=[]): EntitySelector(
            EntitySelectorConfig(
                domain=Platform.SENSOR,
                device_class=SensorDeviceClass.POWER,
                multiple=True,
            )
        ),
    }
)


class BeemOptionsFlowHandler(OptionsFlow):
    """Réglages de l'intégration ; l'entrée est rechargée à l'enregistrement."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)

        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                OPTIONS_SCHEMA, self.config_entry.options
            ),
        )
