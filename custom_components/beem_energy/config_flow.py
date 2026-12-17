# Copyright (c) 2025 Charles P44
# SPDX-License-Identifier: MIT
import logging
from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from beem_energy import (
    BeemAuthError,
    BeemClient,
    BeemConnectionError,
    BeemRateLimitError,
)
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util.ssl import get_default_context

from .const import DOMAIN
from .identity import user_agent
from .options_flow import BeemOptionsFlowHandler

_LOGGER = logging.getLogger(__name__)

STEP_USER_DATA_SCHEMA = vol.Schema(
    {
        vol.Required("email"): str,
        vol.Required("password"): str,
    }
)

STEP_REAUTH_DATA_SCHEMA = vol.Schema({vol.Required("password"): str})


class _NoDevicesError(Exception):
    """Le compte ne contient aucun équipement Beem."""


def _replace_credentials(entry, data: dict[str, Any]) -> dict[str, Any]:
    """Nouvelles données de l'entrée : anciens tokens retirés, nouveaux ajoutés."""
    from . import _TOKEN_KEYS

    kept = {k: v for k, v in entry.data.items() if k not in _TOKEN_KEYS}
    return {**kept, **data}


class BeemEnergyConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Flux de configuration de l'intégration Beem Energy."""

    VERSION = 1
    MINOR_VERSION = 2

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Réglages : fraîcheur MQTT, intervalle REST, keep-alive."""
        return BeemOptionsFlowHandler()

    async def _async_login(self, email: str, password: str) -> dict[str, Any]:
        """Vérifie les identifiants et retourne les données à stocker.

        Lève BeemAuthError, BeemConnectionError, BeemRateLimitError ou
        _NoDevicesError. Définit le unique_id du flux (beem_<user_id>).
        """
        from . import tokens_to_entry_data

        client = BeemClient(
            email,
            password,
            session=async_get_clientsession(self.hass),
            ssl_context=get_default_context(),
            user_agent=user_agent(self.hass),
        )
        tokens = await client.login()
        devices = await client.get_devices()
        if not (
            devices.get("batteries")
            or devices.get("energySwitches")
            or devices.get("beemboxes")
        ):
            raise _NoDevicesError
        await self.async_set_unique_id(f"beem_{tokens['user_id']}")
        return {
            "email": email,
            "password": password,
            # Réutilisés au démarrage : évite un second login.
            **tokens_to_entry_data(client.tokens),
        }

    async def _async_try_login(
        self, email: str, password: str, errors: dict[str, str]
    ) -> dict[str, Any] | None:
        """Comme _async_login, mais remplit errors au lieu de lever."""
        try:
            return await self._async_login(email, password)
        except _NoDevicesError:
            errors["base"] = "no_devices_found"
        except BeemRateLimitError:
            errors["base"] = "rate_limited"
        except BeemAuthError:
            errors["base"] = "invalid_auth"
        except BeemConnectionError:
            errors["base"] = "cannot_connect"
        except Exception:
            _LOGGER.exception("Erreur inattendue Beem ConfigFlow")
            errors["base"] = "unknown"
        return None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Premier écran: saisie des identifiants."""
        errors: dict[str, str] = {}
        if user_input is not None:
            email = (user_input.get("email") or "").strip()
            data = await self._async_try_login(
                email, user_input.get("password"), errors
            )
            if data is not None:
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Beem Energy ({email})", data=data
                )

        return self.async_show_form(
            step_id="user",
            data_schema=STEP_USER_DATA_SCHEMA,
            errors=errors,
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Identifiants refusés par Beem : demande un nouveau mot de passe."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ressaisie du mot de passe du compte déjà configuré."""
        entry = self._get_reauth_entry()
        email = entry.data.get("email", "")
        errors: dict[str, str] = {}
        if user_input is not None:
            data = await self._async_try_login(email, user_input["password"], errors)
            if data is not None:
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    entry, data=_replace_credentials(entry, data)
                )

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=STEP_REAUTH_DATA_SCHEMA,
            description_placeholders={"email": email},
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Changement d'e-mail ou de mot de passe, sans supprimer l'intégration."""
        entry = self._get_reconfigure_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            email = (user_input.get("email") or "").strip()
            data = await self._async_try_login(email, user_input["password"], errors)
            if data is not None:
                self._abort_if_unique_id_mismatch(reason="wrong_account")
                return self.async_update_reload_and_abort(
                    entry,
                    title=f"Beem Energy ({email})",
                    data=_replace_credentials(entry, data),
                )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                STEP_USER_DATA_SCHEMA, {"email": entry.data.get("email")}
            ),
            errors=errors,
        )
