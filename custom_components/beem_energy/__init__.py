# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Intégration Beem Energy, basée sur la bibliothèque beem-energy (pybeem)."""

import importlib
import logging
import time
from typing import Any

from beem_energy import (
    BeemAuthError,
    BeemClient,
    BeemError,
    BeemRateLimitError,
)
from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.storage import Store
from homeassistant.helpers.typing import ConfigType
from homeassistant.util.ssl import get_default_context

from . import services
from .const import (
    CONF_KEEPALIVE_INTERVAL,
    DEFAULT_KEEPALIVE_INTERVAL,
    DOMAIN,
    MAX_KEEPALIVE_INTERVAL,
    PLATFORMS,
)
from .identity import user_agent
from .coordinator import BeemConfigEntry, BeemCoordinator, BeemRuntimeData

CONFIG_SCHEMA = cv.empty_config_schema("beem_energy")

_LOGGER = logging.getLogger(__name__)

# Clés historiques de config_entry.data <-> paramètres de BeemClient.
_TOKEN_KEYS = {
    "access_token": "access_token",
    "user_id": "user_id",
    "rest_expires_at": "rest_expires_at",
    "client_id": "mqtt_client_id",
    "mqtt_token": "mqtt_token",
    "mqtt_expires_at": "mqtt_token_expires_at",
}


def tokens_to_entry_data(tokens: dict[str, Any]) -> dict[str, Any]:
    """Convertit BeemClient.tokens au format stocké dans config_entry.data."""
    return {
        entry_key: tokens.get(client_key)
        for entry_key, client_key in _TOKEN_KEYS.items()
        if tokens.get(client_key) is not None
    }


def stream_client_id(entry: ConfigEntry) -> str:
    """clientId des appels data-stream et keep-alive, propre à Home Assistant.

    Beem s'en sert pour distinguer les requêtes de Home Assistant de celles de
    son application. Il change à chaque démarrage de l'entrée, comme avant la
    migration vers pybeem.
    """
    return f"ha-stream-{entry.entry_id}-{int(time.time())}"


def create_client(hass: HomeAssistant, entry: ConfigEntry) -> BeemClient:
    """Crée le client Beem en réutilisant les tokens sauvegardés.

    Les tokens sont réécrits dans la config entry à chaque renouvellement,
    ce qui évite un login (et un risque de HTTP 429) à chaque redémarrage.
    """

    def _save_tokens(tokens: dict[str, Any]) -> None:
        hass.config_entries.async_update_entry(
            entry, data={**entry.data, **tokens_to_entry_data(tokens)}
        )

    saved = {
        client_key: entry.data[entry_key]
        for entry_key, client_key in _TOKEN_KEYS.items()
        if entry.data.get(entry_key) is not None
    }
    return BeemClient(
        entry.data.get("email"),
        entry.data.get("password"),
        **saved,
        # Demandé par Beem : les flux de données ouverts par Home Assistant
        # portent un clientId reconnaissable, distinct de celui de l'app.
        stream_client_id=stream_client_id(entry),
        user_agent=user_agent(hass),
        session=async_get_clientsession(hass),
        ssl_context=get_default_context(),
        on_tokens_updated=_save_tokens,
    )


def _notify_rate_limit(
    hass: HomeAssistant, err: BeemRateLimitError, delay: float | None = None
) -> None:
    """delay : attente réelle avant le nouvel essai (s), sinon celle de l'API."""
    minutes = max(1, round((delay or err.retry_after or 1200) / 60))
    persistent_notification.async_create(
        hass,
        (
            "L'API Beem bloque temporairement les connexions (HTTP 429). "
            f"Home Assistant réessaiera dans environ {minutes} min."
        ),
        title="Beem Energy - Limite API atteinte",
        notification_id=f"{DOMAIN}_rate_limit",
    )


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Initialisation globale : les services sont enregistrés une seule fois.

    Ils restent disponibles quel que soit le nombre de comptes chargés et
    vérifient eux-mêmes que l'appareil ciblé appartient à un compte chargé.
    """
    services.async_register_services(hass)
    return True


# Options des versions 2026.11 et antérieures (dépôt Beem_Energy) :
# « enable_internal_energy » n'est plus lue, et le keep-alive valait 240 s par
# défaut, une valeur que l'ancien code ignorait (2 min codées en dur).
_LEGACY_OPTION_KEYS = ("enable_internal_energy",)
_LEGACY_KEEPALIVE_DEFAULT = 240
# Mots de passe d'une ancienne version, inutilisés depuis.
_LEGACY_PASSWORD_STORE = "Beem_Energy_passwords"


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migre une entrée créée par une version antérieure à 2026.12."""
    if entry.version > 1:
        # Entrée d'une version plus récente : retour arrière non géré.
        return False

    if entry.minor_version < 2:
        options = {
            k: v for k, v in entry.options.items() if k not in _LEGACY_OPTION_KEYS
        }
        interval = options.get(CONF_KEEPALIVE_INTERVAL)
        if interval == _LEGACY_KEEPALIVE_DEFAULT:
            options[CONF_KEEPALIVE_INTERVAL] = DEFAULT_KEEPALIVE_INTERVAL
        elif isinstance(interval, int) and interval > MAX_KEEPALIVE_INTERVAL:
            options[CONF_KEEPALIVE_INTERVAL] = MAX_KEEPALIVE_INTERVAL
        await Store(hass, 1, _LEGACY_PASSWORD_STORE).async_remove()
        hass.config_entries.async_update_entry(
            entry, options=options, version=1, minor_version=2
        )
        _LOGGER.info("Entrée %s migrée vers la version 1.2", entry.entry_id)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: BeemConfigEntry) -> bool:
    """Initialisation d'une entrée de configuration."""
    # pybeem importe aiomqtt (paho, dnspython) à la première connexion MQTT ;
    # cet import lit des fichiers sur disque : on le fait hors de la boucle
    # d'événements pour éviter l'avertissement « Detected blocking call ».
    await hass.async_add_import_executor_job(importlib.import_module, "aiomqtt")

    client = create_client(hass, entry)

    # Aucun état n'est conservé hors de l'entrée : un nouvel essai après un
    # échec repart toujours d'un client et d'un coordinator neufs.
    try:
        await client.ensure_access_token()
        coordinator = BeemCoordinator(hass, entry, client)
        try:
            await coordinator.async_config_entry_first_refresh()
        except ConfigEntryNotReady:
            # Un HTTP 429 arrive ici déjà converti par le coordinator.
            if coordinator.last_rate_limit is not None:
                _notify_rate_limit(
                    hass, coordinator.last_rate_limit, coordinator.pause_remaining
                )
            raise
        client_id = await client.get_mqtt_client_id()
    except BeemRateLimitError as err:
        _notify_rate_limit(hass, err)
        raise ConfigEntryNotReady(str(err)) from err
    except BeemAuthError as err:
        raise ConfigEntryAuthFailed(f"Identifiants Beem refusés : {err}") from err
    except BeemError as err:
        raise ConfigEntryNotReady(f"Beem indisponible : {err}") from err

    data = coordinator.data or {}
    batteries = data.get("batteries", [])
    energyswitch_serial = data.get("energyswitch_serial")
    # Tous les EnergySwitch du compte (une maison chacun, si plusieurs maisons).
    energyswitch_serials = [
        es["serialNumber"]
        for es in data.get("energyswitches") or []
        if es.get("serialNumber")
    ]

    entry.runtime_data = BeemRuntimeData(
        client=client,
        coordinator=coordinator,
        user_id=client.user_id,
        client_id=client_id,
        batteries=batteries,
        energyswitch_serial=energyswitch_serial,
        energyswitch_serials=energyswitch_serials,
    )

    _LOGGER.debug(
        "[INIT] Entry %s : batteries=%s, energyswitch=%s",
        entry.entry_id,
        [b.get("serialNumber") for b in batteries],
        energyswitch_serial,
    )

    # Options modifiées : rechargement pour appliquer les nouveaux réglages.
    # Le listener est aussi appelé à chaque sauvegarde des tokens (data) :
    # on ne recharge que si les options ont changé.
    options_at_setup = dict(entry.options)

    async def _async_update_listener(
        hass: HomeAssistant, updated: BeemConfigEntry
    ) -> None:
        if dict(updated.options) != options_at_setup:
            await hass.config_entries.async_reload(updated.entry_id)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))

    # Home Assistant ne décharge pas les entrées à l'arrêt : sans cela, chaque
    # redémarrage laisserait des flux ouverts côté Beem (jusqu'à 30 min), le
    # clientId changeant à chaque démarrage.
    async def _async_on_stop(_event: Event) -> None:
        await _async_stop_activity(entry.runtime_data)

    entry.async_on_unload(
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STOP, _async_on_stop)
    )
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _LOGGER.info("[INIT] Setup_entry terminé pour %s.", entry.entry_id)
    return True


async def _async_stop_activity(data: BeemRuntimeData) -> None:
    """Arrête minuteurs, session MQTT et flux de données (une seule fois)."""
    if data.unloading:
        return
    data.unloading = True
    while data.unsubs:
        data.unsubs.pop()()
    session, data.mqtt_session = data.mqtt_session, None
    if session is not None:
        await session.stop()
    await data.coordinator.async_stop_streams()


async def async_unload_entry(hass: HomeAssistant, entry: BeemConfigEntry) -> bool:
    """Nettoyage au déchargement de l'entrée."""
    _LOGGER.info("Déchargement de l'intégration Beem Energy pour %s", entry.entry_id)

    # Plateformes d'abord : si leur déchargement échoue, l'entrée reste
    # entière (MQTT et flux toujours actifs) au lieu d'être à moitié arrêtée.
    if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        _LOGGER.error("Échec du déchargement des plateformes pour %s.", entry.entry_id)
        return False
    await _async_stop_activity(entry.runtime_data)
    return True
