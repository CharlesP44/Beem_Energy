# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Coordinator REST de l'intégration, basé sur BeemClient (pybeem)."""

import asyncio
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from beem_energy import (
    BeemAuthError,
    BeemClient,
    BeemDeviceTimeoutError,
    BeemError,
    BeemRateLimitError,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .const import CONF_REST_POLL_INTERVAL, DEFAULT_REST_POLL_INTERVAL, DOMAIN
from .schedules import SCHEDULE_LABELS, Period, build_schedule_body

_LOGGER = logging.getLogger(__name__)

RATE_LIMIT_PAUSE = 15 * 60  # secondes
# Temps maximal (s) accordé à la fermeture des flux au déchargement.
STOP_STREAMS_TIMEOUT = 10
# Attente entre deux relances de flux après une erreur serveur (5xx, réseau) :
# 5 s, 10 s, 20 s… plafonnée à 5 min, remise à zéro au premier succès.
STREAM_BACKOFF_BASE = 5
STREAM_BACKOFF_MAX = 300
# Délai minimal (s) entre deux relances réussies du flux d'une batterie quand
# ses mesures MQTT restent figées (le contrôle de fraîcheur tourne toutes les 30 s).
STREAM_RELAUNCH_INTERVAL = 120


def beem_message(err: BeemError) -> str:
    """Explication de Beem (title, details) si l'API en donne une, sinon l'erreur."""
    return getattr(err, "api_message", None) or str(err)


class BeemCoordinator(DataUpdateCoordinator):
    """Coordonne le polling REST pour les appareils Beem (batteries, etc.).

    L'authentification (login, renouvellement, 401, 429) est entièrement gérée
    par BeemClient : le coordinator ne manipule plus de token.
    """

    def __init__(
        self, hass: HomeAssistant, config_entry: ConfigEntry, client: BeemClient
    ):
        poll_seconds = int(
            config_entry.options.get(
                CONF_REST_POLL_INTERVAL, DEFAULT_REST_POLL_INTERVAL
            )
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN}_{config_entry.entry_id}",
            update_interval=timedelta(seconds=poll_seconds),
        )
        self.client = client
        self.email = config_entry.data.get("email")

        self.data: dict[str, Any] = {}
        self.batteries_by_serial: dict[str, dict[str, Any]] = {}
        self.beemboxes_by_id: dict[str, dict[str, Any]] = {}
        self.beemboxes_summary_by_id: dict[str, dict[str, Any]] = {}
        # Numéro de série de l'EnergySwitch, casse d'origine (topics MQTT
        # sensibles à la casse).
        self.es_serial: str | None = None
        self.es_ids: list[int] = []
        # Après un HTTP 429, les keep-alive se taisent jusqu'à cette heure
        # (time.time()) pour ne pas prolonger le blocage de l'API.
        self._paused_until = 0.0
        # Dernier HTTP 429 reçu (pour la notification au démarrage).
        self.last_rate_limit: BeemRateLimitError | None = None
        # Backoff exponentiel des relances de flux, par numéro de série :
        # (nombre d'échecs successifs, prochaine tentative en time.time()).
        self._stream_backoff: dict[str, tuple[int, float]] = {}

    def pause_after_rate_limit(self, err: BeemRateLimitError) -> None:
        """Suspend les appels de l'intégration après un HTTP 429."""
        delay = max(float(err.retry_after or 0), RATE_LIMIT_PAUSE)
        self._paused_until = time.time() + delay
        self.last_rate_limit = err
        _LOGGER.warning("API Beem limitée (HTTP 429) : appels suspendus %d s", delay)

    @property
    def paused(self) -> bool:
        return time.time() < self._paused_until

    @property
    def pause_remaining(self) -> float:
        """Secondes restantes de la pause qui suit un HTTP 429 (0 sinon)."""
        return max(0.0, self._paused_until - time.time())

    def _rate_limited(self, message: str) -> UpdateFailed:
        """UpdateFailed qui reporte le prochain essai à la fin de la pause.

        Home Assistant décale alors le poll suivant et, au démarrage, le
        nouvel essai de l'entrée (2026.12 et suivants), au lieu de réessayer
        après 5 s, 10 s, 20 s… pendant le blocage.
        """
        try:
            return UpdateFailed(message, retry_after=self.pause_remaining)
        except TypeError:  # Home Assistant sans retry_after sur UpdateFailed
            return UpdateFailed(message)

    async def _async_update_data(self) -> dict[str, Any]:
        """Récupère et normalise les données REST via BeemClient.get_snapshot."""
        if self.paused:
            # Pas d'appel pendant la pause qui suit un HTTP 429.
            raise self._rate_limited(
                "API Beem limitée (HTTP 429) : nouvel essai après la pause"
            )
        try:
            snapshot = await self.client.get_snapshot(
                tz=dt_util.get_time_zone(self.hass.config.time_zone)
            )
        except BeemAuthError as err:
            raise ConfigEntryAuthFailed(f"Identifiants Beem refusés : {err}") from err
        except BeemRateLimitError as err:
            self.pause_after_rate_limit(err)
            raise self._rate_limited(f"API Beem limitée (HTTP 429) : {err}") from err
        except BeemError as err:
            raise UpdateFailed(f"Erreur API Beem : {err}") from err

        self.batteries_by_serial = snapshot["batteries_by_serial"]
        self.beemboxes_by_id = snapshot["beemboxes_by_id"]
        self.beemboxes_summary_by_id = snapshot["beemboxes_summary_by_id"]
        self.es_serial = snapshot.get("energyswitch_serial")
        self.es_ids = [
            int(es["id"]) for es in snapshot.get("energyswitches") or [] if es.get("id")
        ]

        self.data = snapshot
        _LOGGER.debug(
            "Données REST normalisées (main=%s), batteries=%d, beemboxes=%d, summaries=%d",
            snapshot.get("main_battery_serial"),
            len(self.batteries_by_serial),
            len(self.beemboxes_by_id),
            len(self.beemboxes_summary_by_id),
        )
        return self.data

    def battery_ids(self) -> list[int]:
        return sorted(
            int(bat["id"])
            for bat in self.batteries_by_serial.values()
            if isinstance(bat, dict) and bat.get("id")
        )

    async def async_set_control_parameters(
        self, battery_id: int, **changes: Any
    ) -> None:
        """Modifie des paramètres de contrôle puis rafraîchit les données.

        BeemClient renvoie l'objet complet (comme l'app Beem) en fusionnant
        les changements avec les paramètres actuels.
        """
        try:
            await self.client.update_battery_control_parameters(
                int(battery_id), **changes
            )
        except BeemDeviceTimeoutError as err:
            raise HomeAssistantError(
                "La batterie n'a pas répondu à temps, vérifiez sa connexion Internet."
            ) from err
        except BeemError as err:
            raise HomeAssistantError(
                f"Impossible de modifier la batterie : {beem_message(err)}"
            ) from err
        finally:
            await self.async_request_refresh()

    async def async_set_schedule(
        self, battery_id: int, key: str, periods: list[Period]
    ) -> None:
        """Remplace les plages d'un planning, le reste des réglages inchangé.

        Les paramètres sont relus juste avant l'envoi : les plages de l'autre
        planning servent au contrôle des chevauchements, qui a lieu avant tout
        appel d'écriture.
        """
        if self.paused:
            raise HomeAssistantError(
                "API Beem limitée (HTTP 429) : réessayez dans quelques minutes."
            )
        try:
            current = await self.client.get_battery_control_parameters(int(battery_id))
            body = build_schedule_body(current, key, periods)
            await self.client.set_battery_control_parameters(int(battery_id), body)
        except BeemRateLimitError as err:
            self.pause_after_rate_limit(err)
            raise HomeAssistantError(
                "API Beem limitée (HTTP 429) : réessayez dans quelques minutes."
            ) from err
        except BeemDeviceTimeoutError as err:
            raise HomeAssistantError(
                "La batterie n'a pas répondu à temps, vérifiez sa connexion Internet."
            ) from err
        except BeemError as err:
            raise HomeAssistantError(
                f"Beem a refusé le planning de {SCHEDULE_LABELS[key]} : "
                f"{beem_message(err)}"
            ) from err
        await self.async_request_refresh()

    async def async_set_led_brightness(self, battery_id: int, brightness: str) -> None:
        try:
            await self.client.set_battery_led_brightness(int(battery_id), brightness)
        except BeemDeviceTimeoutError as err:
            raise HomeAssistantError(
                "La batterie n'a pas répondu à temps, vérifiez sa connexion Internet."
            ) from err
        except BeemError as err:
            raise HomeAssistantError(
                f"Impossible de changer la luminosité LED : {beem_message(err)}"
            ) from err

    async def async_keepalive(self, now=None) -> None:
        """Maintient les flux de données des batteries ouverts, comme l'app Beem."""
        if self.paused:
            return
        battery_ids = self.battery_ids()
        if not battery_ids:
            _LOGGER.debug(
                "[keepalive] Aucune batterie connue, rafraîchissement global."
            )
            await self.async_request_refresh()
            return
        try:
            # Seul le POST data-stream prolonge le flux : les mesures viennent
            # déjà du poll REST.
            results = await self.client.keep_alive(battery_ids, fetch_live_data=False)
        except BeemRateLimitError as err:
            self.pause_after_rate_limit(err)
            return
        except BeemError as err:
            _LOGGER.warning("[keepalive] Échec du maintien des flux : %s", err)
            return
        _LOGGER.debug("[keepalive] Résultat : %s", results)

    async def async_ensure_streaming(self, serial: str) -> bool:
        """S'assure que le flux MQTT est actif pour une batterie donnée."""
        if self.paused:
            return False
        key = (serial or "").upper()
        failures, retry_at = self._stream_backoff.get(key, (0, 0.0))
        if time.time() < retry_at:
            return False
        battery = self.batteries_by_serial.get(key)
        if not battery or not battery.get("id"):
            _LOGGER.warning("[STREAMING] ID introuvable pour le serial %s", serial)
            return False
        try:
            await self.client.ensure_battery_streaming(int(battery["id"]))
        except BeemAuthError as err:
            _LOGGER.warning("[STREAMING] Authentification refusée : %s", err)
            return False
        except BeemRateLimitError as err:
            self.pause_after_rate_limit(err)
            return False
        except BeemError as err:
            failures += 1
            delay = min(STREAM_BACKOFF_BASE * 2 ** (failures - 1), STREAM_BACKOFF_MAX)
            self._stream_backoff[key] = (failures, time.time() + delay)
            _LOGGER.warning(
                "[STREAMING] Échec du maintien du flux pour %s (nouvel essai dans %d s) : %s",
                serial,
                delay,
                err,
            )
            return False
        # Succès : compteur d'échecs à zéro, et pas d'autre relance avant
        # STREAM_RELAUNCH_INTERVAL même si les mesures restent figées.
        self._stream_backoff[key] = (0, time.time() + STREAM_RELAUNCH_INTERVAL)
        return True

    async def async_stop_streams(self) -> None:
        """Ferme les flux de données ouverts, comme l'app Beem en partant.

        Appelé au déchargement : rien n'est fait pendant une pause 429, et une
        erreur ou une API lente ne bloque pas le déchargement.
        """
        if self.paused:
            return
        calls = [self.client.stop_battery_streaming(i) for i in self.battery_ids()]
        calls += [self.client.stop_energy_switch_streaming(i) for i in self.es_ids]
        if not calls:
            return
        try:
            async with asyncio.timeout(STOP_STREAMS_TIMEOUT):
                results = await asyncio.gather(*calls, return_exceptions=True)
        except TimeoutError:
            _LOGGER.debug("[STREAMING] Fermeture des flux trop lente, abandonnée")
            return
        for result in results:
            if isinstance(result, BaseException):
                _LOGGER.debug(
                    "[STREAMING] Échec de la fermeture d'un flux : %s", result
                )

    async def async_keepalive_es(self, now=None) -> None:
        """Maintient le flux de données de chaque EnergySwitch."""
        if not self.es_ids or self.paused:
            return
        try:
            results = await self.client.keep_alive(energy_switch_ids=self.es_ids)
        except BeemRateLimitError as err:
            self.pause_after_rate_limit(err)
            return
        except BeemError as err:
            _LOGGER.warning("[KEEP-ALIVE ES] Échec : %s", err)
            return
        _LOGGER.debug("[KEEP-ALIVE ES] Résultat : %s", results)


@dataclass
class BeemRuntimeData:
    """État d'une entrée de configuration (entry.runtime_data)."""

    client: BeemClient
    coordinator: BeemCoordinator
    user_id: str | None
    client_id: str | None
    batteries: list[dict[str, Any]]
    energyswitch_serial: str | None
    energyswitch_serials: list[str]
    mqtt_session: Any = None
    cloud_mqtt_connected: bool = False
    # État en ligne de chaque EnergySwitch, par numéro de série (minuscules).
    brain_state: dict[str, bool] = field(default_factory=dict)
    # Nombre de contrôles successifs sans données MQTT fraîches, par batterie.
    stale_counts: dict[str, int] = field(default_factory=dict)
    # Désabonnements (minuteurs, attente du démarrage) appelés au déchargement.
    unsubs: list[Callable[[], None]] = field(default_factory=list)
    unloading: bool = False


type BeemConfigEntry = ConfigEntry[BeemRuntimeData]
