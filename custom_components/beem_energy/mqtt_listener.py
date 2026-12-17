# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Session MQTT cloud : réception des mesures, fraîcheur et keep-alive."""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from beem_energy import (
    battery_topic,
    energy_switch_topics,
    parse_battery_message,
    parse_energy_switch_message,
    serial_from_topic,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.start import async_at_started

from .buffers import MqttBuffer, serial_for_uid
from .const import (
    CONF_FRESHNESS_WINDOW,
    CONF_KEEPALIVE_ENABLED,
    CONF_KEEPALIVE_INTERVAL,
    DEFAULT_FRESHNESS_WINDOW,
    DEFAULT_KEEPALIVE_ENABLED,
    DEFAULT_KEEPALIVE_INTERVAL,
    ENABLE_ES_POLLING,
    MAX_KEEPALIVE_INTERVAL,
    MIN_KEEPALIVE_INTERVAL,
)
from .entity import SIGNAL_BEEM_BATTERY_UPDATE, SIGNAL_BEEM_ES_UPDATE

if TYPE_CHECKING:
    from .coordinator import BeemConfigEntry

_LOGGER = logging.getLogger(__name__)

AVAILABILITY_CHECK_INTERVAL = timedelta(seconds=30)
ES_POLL_INTERVAL = timedelta(seconds=60)
# Contrôles successifs sans données fraîches avant un rafraîchissement REST.
STALE_CHECKS_BEFORE_REFRESH = 4
# Clé du buffer qui porte l'heure de la dernière mesure reçue.
LAST_MEASURE_KEY = "__last_dt__"

# Précision des mesures de l'EnergySwitch, par clé canonique de pybeem.
ES_PRECISION = {
    "power": 1,
    "apparent_power": 1,
    "voltage": 2,
    "current": 3,
    "freq": 2,
    "pf": 2,
    "energy_active_total": 2,
    "energy_active_returned_total": 2,
}


class BeemMqttListener:
    """Reçoit les messages MQTT d'une entrée et les range dans des buffers.

    Les capteurs lisent les buffers et sont prévenus par signal (dispatcher) à
    chaque message, à chaque rafraîchissement REST et toutes les 30 s.
    """

    def __init__(self, hass: HomeAssistant, entry: BeemConfigEntry) -> None:
        self.hass = hass
        self.entry = entry
        self.runtime = entry.runtime_data
        self.coordinator = self.runtime.coordinator
        self.availability_window = int(
            entry.options.get(CONF_FRESHNESS_WINDOW, DEFAULT_FRESHNESS_WINDOW)
        )
        self.battery_buffers: dict[str, MqttBuffer] = {}
        self.es_buffers: dict[str, MqttBuffer] = {}
        # Numéros de série avec leur casse d'origine : les topics MQTT Beem
        # sont sensibles à la casse (les unique_id restent en minuscules).
        self.battery_topic_serials: dict[str, str] = {}
        for battery in self.runtime.batteries:
            original = str(battery.get("serialNumber") or "").strip()
            if original:
                self.battery_topic_serials[serial_for_uid(original)] = original

    # --- Buffers -----------------------------------------------------------

    def battery_buffer(self, serial: str) -> MqttBuffer:
        return self.battery_buffers.setdefault(
            serial_for_uid(serial), MqttBuffer(self.availability_window)
        )

    def es_buffer(self, serial: str) -> MqttBuffer:
        return self.es_buffers.setdefault(
            serial_for_uid(serial), MqttBuffer(self.availability_window)
        )

    def energy_switch_serials(self) -> set[str]:
        """Numéros de série des EnergySwitch, tels que renvoyés par l'API."""
        candidates = [
            self.runtime.energyswitch_serial,
            *self.runtime.energyswitch_serials,
            self.coordinator.es_serial,
        ]
        return {s.strip() for s in candidates if isinstance(s, str) and s.strip()}

    # --- Messages ----------------------------------------------------------

    @callback
    def on_message(self, topic: str, payload: Any) -> None:
        if topic.startswith("battery/"):
            if serial := serial_from_topic(topic):
                self._handle_battery(serial, payload)
        elif topic.startswith("brain/"):
            self._handle_energy_switch(topic, payload)

    def _handle_battery(self, serial: str, payload: Any) -> None:
        serial = serial_for_uid(serial)
        buffer = self.battery_buffer(serial)
        values = parse_battery_message(payload)
        buffer.update(LAST_MEASURE_KEY, values.pop("date", None) or datetime.now(UTC))
        for key, value in values.items():
            buffer.update(key, value)
        _LOGGER.debug("[MQTT][battery] %s -> %s", serial, list(values))
        async_dispatcher_send(self.hass, f"{SIGNAL_BEEM_BATTERY_UPDATE}_{serial}")

    def _handle_energy_switch(self, topic: str, payload: Any) -> None:
        update = parse_energy_switch_message(topic, payload)
        if update is None:
            return
        serial = serial_for_uid(update.serial)
        if update.online is not None:
            self.runtime.brain_state[serial] = update.online
        buffer = self.es_buffer(serial)
        for channel, values in update.channels.items():
            for key, value in values.items():
                precision = ES_PRECISION.get(key)
                if isinstance(value, (int, float)) and precision is not None:
                    value = round(float(value), precision)
                buffer.update(f"ch{channel}_{key}", value)
        if update.channels:
            buffer.update(LAST_MEASURE_KEY, update.timestamp or datetime.now(UTC))
        async_dispatcher_send(self.hass, f"{SIGNAL_BEEM_ES_UPDATE}_{serial}")

    # --- Session -----------------------------------------------------------

    def _set_connected(self, value: bool) -> None:
        if not self.runtime.unloading:
            self.runtime.cloud_mqtt_connected = value

    def _start_session(self) -> None:
        topics = [battery_topic(s) for s in sorted(self.battery_topic_serials.values())]
        for es_serial in sorted(self.energy_switch_serials()):
            topics.extend(energy_switch_topics(es_serial))
        if not topics:
            _LOGGER.info("[MQTT][Cloud] Aucun topic (batterie ou brain) à écouter.")
            return
        session = self.runtime.client.mqtt_session(
            topics,
            self.on_message,
            client_id=self.runtime.client_id,
            on_connect=lambda: self._set_connected(True),
            on_disconnect=lambda: self._set_connected(False),
        )
        self.runtime.mqtt_session = session
        session.start()
        _LOGGER.info("[MQTT][Cloud] Écoute de %d topics : %s", len(topics), topics)

    @callback
    def dispatch_all(self) -> None:
        """Demande aux capteurs de relire leurs données (MQTT, REST, fraîcheur)."""
        for serial in list(self.battery_buffers):
            async_dispatcher_send(self.hass, f"{SIGNAL_BEEM_BATTERY_UPDATE}_{serial}")
        for serial in list(self.es_buffers):
            async_dispatcher_send(self.hass, f"{SIGNAL_BEEM_ES_UPDATE}_{serial}")

    async def _check_freshness(self, _now=None) -> None:
        """Toutes les 30 s : disponibilité des capteurs et relance des flux figés."""
        if self.runtime.unloading:
            return
        self.dispatch_all()
        stale_counts = self.runtime.stale_counts
        try:
            for serial, buffer in list(self.battery_buffers.items()):
                if buffer.is_fresh():
                    stale_counts[serial] = 0
                    continue
                await self.coordinator.async_ensure_streaming(serial)
                stale_counts[serial] = stale_counts.get(serial, 0) + 1
                if stale_counts[serial] >= STALE_CHECKS_BEFORE_REFRESH:
                    _LOGGER.info(
                        "[MQTT][battery] Flux figé pour %s → rafraîchissement REST",
                        serial,
                    )
                    await self.coordinator.async_request_refresh()
                    stale_counts[serial] = 0
        except Exception as err:  # noqa: BLE001 - la surveillance ne doit pas s'arrêter
            _LOGGER.warning(
                "Erreur dans la surveillance de la fraîcheur MQTT : %s",
                err,
                exc_info=True,
            )

    async def _poll_energy_switches(self, _now=None) -> None:
        """Interroge l'EnergySwitch seulement si ses mesures poussées sont figées.

        L'EnergySwitch publie lui-même ses mesures (NotifyStatus) : le polling
        RPC n'est qu'un secours.
        """
        if self.runtime.unloading:
            return
        session = self.runtime.mqtt_session
        if session is None or not session.connected:
            return
        for es_serial in sorted(self.energy_switch_serials()):
            if self.es_buffer(es_serial).is_fresh():
                continue
            try:
                await session.poll_energy_switch(es_serial)
                _LOGGER.debug("[MQTT][brain] Poll de secours envoyé à %s", es_serial)
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("[MQTT][brain] Échec du poll de %s : %s", es_serial, err)

    def _track(self, action, interval: timedelta) -> None:
        self.runtime.unsubs.append(
            async_track_time_interval(self.hass, action, interval)
        )

    async def _async_start(self, _hass: HomeAssistant | None = None) -> None:
        if self.runtime.unloading:
            return
        self._start_session()
        self._track(self._check_freshness, AVAILABILITY_CHECK_INTERVAL)
        if ENABLE_ES_POLLING:
            self._track(self._poll_energy_switches, ES_POLL_INTERVAL)

        options = self.entry.options
        if not options.get(CONF_KEEPALIVE_ENABLED, DEFAULT_KEEPALIVE_ENABLED):
            _LOGGER.info("[keepalive] Désactivé dans les options.")
            return
        # Une ancienne option (jusqu'à 1800 s) laisserait le flux expirer.
        seconds = int(options.get(CONF_KEEPALIVE_INTERVAL, DEFAULT_KEEPALIVE_INTERVAL))
        keepalive_interval = timedelta(
            seconds=min(max(seconds, MIN_KEEPALIVE_INTERVAL), MAX_KEEPALIVE_INTERVAL)
        )
        self._track(self.coordinator.async_keepalive, keepalive_interval)
        if self.coordinator.es_ids:
            self._track(self.coordinator.async_keepalive_es, keepalive_interval)
            await self.coordinator.async_keepalive_es()

    @callback
    def async_setup(self) -> None:
        """Branche le listener : REST, puis MQTT une fois HA démarré."""
        self.runtime.cloud_mqtt_connected = False
        # Nouvelles données REST : les capteurs batterie relisent le coordinator.
        self.runtime.unsubs.append(
            self.coordinator.async_add_listener(self.dispatch_all)
        )
        # Tout de suite si Home Assistant a fini de démarrer, sinon à la fin du
        # démarrage. L'attente est annulée si l'entrée est déchargée entre-temps
        # (évite deux sessions MQTT avec le même client_id après un rechargement).
        self.runtime.unsubs.append(async_at_started(self.hass, self._async_start))
