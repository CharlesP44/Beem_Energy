# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Capteurs Beem : batteries (MQTT et REST), EnergySwitch, BeemBox, panneaux."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from beem_energy import parse_datetime
from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import (
    MATCH_ALL,
    PERCENTAGE,
    EntityCategory,
    UnitOfEnergy,
    UnitOfPower,
)
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.restore_state import RestoreEntity

from .buffers import LiveBatteryView, MqttBuffer, fresh, rest_usable, to_float
from .const import (
    CONF_EXTRA_PRODUCTION,
    CONF_INCLUDE_BEEMBOXES,
    DEFAULT_INCLUDE_BEEMBOXES,
    DOMAIN,
)
from .coordinator import BeemConfigEntry, BeemCoordinator
from .entity import BeemBatterySensor, battery_device_fields
from .firmware import firmware_entities
from .house_balance import BeemBoxPowerTracker, assign_beemboxes, external_power
from .sensor_schedule import schedule_entities
from .mqtt_listener import LAST_MEASURE_KEY, BeemMqttListener
from .sensor_energyswitch import ENERGYSWITCH_SENSORS, BeemEnergySwitchSensor
from .sensor_equipment import (
    BEEMBOX_SENSORS,
    SOLAR_EQUIPMENT_SENSORS,
    BeemBoxSensor,
    SolarEquipmentSensor,
)

_LOGGER = logging.getLogger(__name__)


@dataclass(frozen=True, kw_only=True)
class BeemBatterySensorDescription(SensorEntityDescription):
    """Mesure d'une batterie. key : clé camelCase de l'API REST et de pybeem."""

    # Valeur poussée en MQTT (REST en secours), sinon lue d'abord en REST.
    mqtt: bool = False


def _power(key: str, translation_key: str, icon: str, mqtt: bool = True):
    return BeemBatterySensorDescription(
        key=key,
        translation_key=translation_key,
        icon=icon,
        native_unit_of_measurement=UnitOfPower.WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        mqtt=mqtt,
    )


BATTERY_SENSORS: tuple[BeemBatterySensorDescription, ...] = (
    _power("batteryPower", "battery_power", "mdi:home-battery-outline"),
    _power("meterPower", "meter_power", "mdi:flash"),
    _power("solarPower", "solar_power", "mdi:solar-power"),
    _power("inverterPower", "inverter_power", "mdi:swap-horizontal"),
    BeemBatterySensorDescription(
        key="soc",
        translation_key="soc",
        icon="mdi:battery-charging-60",
        native_unit_of_measurement=PERCENTAGE,
        device_class=SensorDeviceClass.BATTERY,
        state_class=SensorStateClass.MEASUREMENT,
        mqtt=True,
    ),
    BeemBatterySensorDescription(
        key="workingModeLabel",
        translation_key="working_mode_label",
        icon="mdi:cog-outline",
    ),
    BeemBatterySensorDescription(
        key="numberOfCycles",
        translation_key="number_of_cycles",
        icon="mdi:cog-clockwise",
    ),
    BeemBatterySensorDescription(
        key="numberOfModules",
        translation_key="number_of_modules",
        icon="mdi:battery-high",
    ),
    BeemBatterySensorDescription(
        key="globalSoh",
        translation_key="global_soh",
        icon="mdi:battery-heart-outline",
        native_unit_of_measurement=PERCENTAGE,
    ),
    BeemBatterySensorDescription(
        key="capacityInKwh",
        translation_key="capacity_in_kwh",
        icon="mdi:home-battery-outline",
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        device_class=SensorDeviceClass.ENERGY,
    ),
    BeemBatterySensorDescription(
        key="maxPower",
        translation_key="max_power",
        icon="mdi:speedometer",
        native_unit_of_measurement=UnitOfPower.WATT,
    ),
    BeemBatterySensorDescription(
        key="isBatteryWorkingModeOk",
        translation_key="is_battery_working_mode_ok",
        icon="mdi:check-circle",
    ),
    BeemBatterySensorDescription(
        key="lastKnownMeasureDate",
        translation_key="last_known_measure_date",
        icon="mdi:clock-outline",
        device_class=SensorDeviceClass.TIMESTAMP,
    ),
    BeemBatterySensorDescription(
        key="isBatteryInBackupMode",
        translation_key="is_battery_in_backup_mode",
        icon="mdi:backup-restore",
    ),
    _power("mppt1Power", "mppt1_power", "mdi:solar-power"),
    _power("mppt2Power", "mppt2_power", "mdi:solar-power"),
    _power("mppt3Power", "mppt3_power", "mdi:solar-power"),
)

# Anciennes graphies renvoyées par l'API REST pour certaines clés.
REST_ALIASES = {"workingModeLabel": ("workingModelabel",)}

# Puissances dérivées (W, toujours positives) : (source, mode, translation_key).
DERIVED_SENSORS = (
    ("batteryPower", "charging", "battery_power_charging"),
    ("batteryPower", "discharging", "battery_power_discharging"),
    ("solarPower", "production", "solar_power_production"),
    ("meterPower", "consumption", "meter_power_consumption"),
    ("meterPower", "injection", "meter_power_injection"),
)

# Puissances recalculées comme dans l'application Beem.
APP_LOGIC_SENSORS = (
    ("solar", "autoconsumption", "mdi:solar-power"),
    ("home", "total_consumption", "mdi:home-lightning-bolt"),
)

# Énergies (kWh) intégrées à partir des puissances ci-dessus.
ENERGY_SENSORS = (
    *((source, mode, f"{key}_kwh") for source, mode, key in DERIVED_SENSORS),
    ("solar", "autoconsumption", "solar_autoconsumption_kwh"),
    ("home", "total_consumption", "home_total_consumption_kwh"),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: BeemConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    runtime = entry.runtime_data
    coordinator = runtime.coordinator
    data = coordinator.data or {}
    listener = BeemMqttListener(hass, entry)

    entities: list[Any] = []
    house_sources = _house_sources(entry, coordinator, runtime.batteries)
    for battery in runtime.batteries:
        serial = str(battery.get("serialNumber") or "").strip().lower()
        if not serial:
            continue
        buffer = listener.battery_buffer(serial)
        rest = LiveBatteryView(coordinator, serial)
        entities.extend(
            BeemMqttOrRestSensor(serial, description, buffer, rest)
            for description in BATTERY_SENSORS
        )
        entities.extend(
            BeemDerivedSensor(serial, source, mode, key, buffer, rest)
            for source, mode, key in DERIVED_SENSORS
        )
        entities.extend(
            BeemEnergySensor(serial, source, mode, key)
            for source, mode, key in ENERGY_SENSORS
        )
        entities.extend(
            BeemAppLogicSensor(
                serial, source, mode, icon, buffer, rest, house_sources.get(serial)
            )
            for source, mode, icon in APP_LOGIC_SENSORS
        )
        entities.append(BeemMqttLastUpdateSensor(serial, buffer))
        entities.append(BeemMqttDebugSensor(serial, buffer))

    # Équipements solaires de chaque batterie (plusieurs maisons possibles),
    # rattachés à l'appareil de leur batterie.
    device_registry = dr.async_get(hass)
    for bat_serial, bat in (data.get("batteries_by_serial") or {}).items():
        equipments = bat.get("solarEquipments") or []
        if not equipments:
            continue
        battery_device = device_registry.async_get_or_create(
            config_entry_id=entry.entry_id, **battery_device_fields(bat_serial)
        )
        for idx, equipment in enumerate(equipments):
            equipment_id = str(equipment.get("mpptId", f"{idx + 1}"))
            entities.extend(
                SolarEquipmentSensor(
                    coordinator,
                    bat_serial,
                    equipment_id,
                    idx,
                    description,
                    battery_device.id,
                )
                for description in SOLAR_EQUIPMENT_SENSORS
                if description.key in equipment
            )

    for box_id in data.get("beemboxes_by_id") or {}:
        entities.extend(
            BeemBoxSensor(coordinator, box_id, description)
            for description in BEEMBOX_SENSORS
        )

    for es_serial in sorted({s.lower() for s in listener.energy_switch_serials()}):
        buffer = listener.es_buffer(es_serial)
        entities.extend(
            BeemEnergySwitchSensor(es_serial, channel, description, buffer)
            for channel in (0, 1)
            for description in ENERGYSWITCH_SENSORS
        )

    # Plannings de charge réseau et de blocage de décharge (poll REST).
    entities.extend(schedule_entities(coordinator))

    # Versions firmware : diagnostic, désactivées par défaut, lues toutes les 12 h.
    entities.extend(firmware_entities(hass, entry, coordinator, runtime.batteries))

    async_add_entities(entities)
    _LOGGER.info(
        "🟢 %d entités Beem Energy ajoutées pour entry %s",
        len(entities),
        entry.entry_id,
    )
    listener.async_setup()


@dataclass
class HouseSources:
    """Productions hors batterie comptées dans le bilan d'une batterie."""

    coordinator: BeemCoordinator
    tracker: BeemBoxPowerTracker
    box_ids: list[str]
    external_ids: list[str]

    def refresh(self) -> None:
        """Relit les résumés BeemOn (sans effet si rien de nouveau)."""
        if self.box_ids:
            self.tracker.update(
                (self.coordinator.data or {}).get("beemboxes_summary_by_id") or {}
            )

    def measure(self, hass: HomeAssistant) -> tuple[float, float, list[str]]:
        """(BeemOn W, externe W, sources indisponibles)."""
        boxes = 0.0
        unavailable: list[str] = []
        for box_id in self.box_ids:
            power = self.tracker.power(box_id)
            if power is None:
                unavailable.append(f"beembox_{box_id}")
            else:
                boxes += power
        external, missing = external_power(hass, self.external_ids)
        return boxes, external, unavailable + missing


def _house_sources(
    entry: BeemConfigEntry,
    coordinator: BeemCoordinator,
    batteries: list[dict[str, Any]],
) -> dict[str, HouseSources]:
    """Sources hors batterie, par batterie (numéro de série en minuscules).

    Chaque source n'est comptée que pour une batterie : avec plusieurs
    batteries, les capteurs externes vont à la première, les BeemOn à la
    première batterie de leur maison.
    """
    serials = [
        str(b.get("serialNumber") or "").strip().lower()
        for b in batteries
        if str(b.get("serialNumber") or "").strip()
    ]
    if not serials:
        return {}
    data = coordinator.data or {}
    boxes = (
        assign_beemboxes(serials, data)
        if entry.options.get(CONF_INCLUDE_BEEMBOXES, DEFAULT_INCLUDE_BEEMBOXES)
        else {}
    )
    external = [str(e) for e in entry.options.get(CONF_EXTRA_PRODUCTION) or []]
    tracker = BeemBoxPowerTracker()
    sources = {}
    for serial in serials:
        box_ids = boxes.get(serial) or []
        external_ids = external if serial == serials[0] else []
        if box_ids or external_ids:
            sources[serial] = HouseSources(coordinator, tracker, box_ids, external_ids)
            sources[serial].refresh()
    return sources


def _rest_value(rest_battery: Any, key: str) -> Any:
    """Valeur REST d'une clé, si le dernier rafraîchissement a réussi."""
    if not rest_usable(rest_battery):
        return None
    for candidate in (key, *REST_ALIASES.get(key, ())):
        if candidate in rest_battery:
            return rest_battery[candidate]
    return None


def _mqtt_value(buffer: MqttBuffer | None, key: str) -> Any:
    """Valeur MQTT d'une clé, si le buffer est frais."""
    return buffer.value(key) if fresh(buffer) else None


class BeemMqttOrRestSensor(BeemBatterySensor):
    """Mesure d'une batterie, lue en MQTT (si frais) ou en REST."""

    entity_description: BeemBatterySensorDescription
    # Attribut de debug : utile en direct, inutile dans l'historique.
    _unrecorded_attributes = frozenset({"debug_source"})

    def __init__(
        self,
        serial: str,
        description: BeemBatterySensorDescription,
        mqtt_buffer: MqttBuffer,
        rest_battery: Any,
    ) -> None:
        super().__init__(serial, description.key.lower(), description.translation_key)
        self.entity_description = description
        self._mqtt_buffer = mqtt_buffer
        self._rest_battery = rest_battery
        self._source = "init"

    def _raw_value(self) -> Any:
        key = self.entity_description.key
        sources = (
            (("mqtt", _mqtt_value(self._mqtt_buffer, key)),)
            if self.entity_description.mqtt
            else ()
        ) + (("rest", _rest_value(self._rest_battery, key)),)
        for source, value in sources:
            if value is not None:
                self._source = source
                return value
        self._source = "none"
        return None

    @property
    def native_value(self) -> Any:
        value = self._raw_value()
        if value is not None and self.device_class == SensorDeviceClass.TIMESTAMP:
            return parse_datetime(value)
        return value

    @property
    def available(self) -> bool:
        """Indisponible sans donnée MQTT fraîche ni donnée REST à jour."""
        return self.native_value is not None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        return {"debug_source": self._source}


def _split_power(value: float, mode: str) -> float:
    """Part positive d'une puissance signée, selon le sens demandé."""
    if mode in ("charging", "production", "injection"):
        return value if value > 0 else 0.0
    if mode in ("discharging", "consumption"):
        return -value if value < 0 else 0.0
    return 0.0


class BeemDerivedSensor(BeemBatterySensor):
    """Puissance positive dans un sens (charge, décharge, injection...)."""

    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, serial, source_key, mode, translation_key, buffer, rest):
        super().__init__(serial, f"{source_key}_{mode}".lower(), translation_key)
        self._source_key = source_key
        self._mode = mode
        self._mqtt_buffer = buffer
        self._rest_battery = rest
        self._attr_icon = (
            "mdi:transmission-tower-export"
            if mode in ("discharging", "injection")
            else "mdi:battery-charging-100"
        )

    @property
    def native_value(self) -> float | None:
        value = _mqtt_value(self._mqtt_buffer, self._source_key)
        if value is None:
            value = _rest_value(self._rest_battery, self._source_key)
        value = to_float(value)
        return None if value is None else _split_power(value, self._mode)

    @property
    def available(self) -> bool:
        """Indisponible sans donnée MQTT fraîche ni donnée REST à jour."""
        return self.native_value is not None


class BeemAppLogicSensor(BeemBatterySensor):
    """Autoconsommation et consommation de la maison, par bilan de puissance.

    Production totale = PV de la batterie + BeemOn + capteurs externes.
    Le bilan n'est ramené à 0 qu'à la fin : un écrêtage intermédiaire donnait
    0 W quand la batterie se chargeait avec la production des BeemOn.
    """

    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_device_class = SensorDeviceClass.POWER
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    # Détail du bilan : utile en direct, inutile dans l'historique.
    _unrecorded_attributes = frozenset(
        {"battery_solar_power", "beembox_power", "external_power"}
    )

    def __init__(self, serial, source_key, mode, icon, buffer, rest, sources=None):
        # Ancien entity_id : sans le préfixe source (…_autoconsumption).
        super().__init__(serial, f"{source_key}_{mode}", mode, legacy_name=mode)
        self._mode = mode
        self._attr_icon = icon
        self._mqtt_buffer = buffer
        self._rest_battery = rest
        self._sources: HouseSources | None = sources

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        sources = self._sources
        if sources is None:
            return

        @callback
        def _on_coordinator_update() -> None:
            sources.refresh()
            self.async_write_ha_state()

        @callback
        def _on_external_change(_event: Event) -> None:
            self.async_write_ha_state()

        if sources.box_ids:
            self.async_on_remove(
                sources.coordinator.async_add_listener(_on_coordinator_update)
            )
        if sources.external_ids:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    sources.external_ids,
                    _on_external_change,
                )
            )

    def _get_raw(self, key: str) -> float | None:
        value = _mqtt_value(self._mqtt_buffer, key)
        if value is None:
            value = _rest_value(self._rest_battery, key)
        return to_float(value)

    @property
    def available(self) -> bool:
        """Indisponible si aucune des trois puissances n'est connue."""
        return any(
            self._get_raw(key) is not None
            for key in ("solarPower", "batteryPower", "meterPower")
        )

    def _extra_production(self) -> tuple[float, float, list[str]]:
        if self._sources is None or self.hass is None:
            return 0.0, 0.0, []
        return self._sources.measure(self.hass)

    @property
    def native_value(self) -> float | None:
        solar = self._get_raw("solarPower") or 0.0
        battery = self._get_raw("batteryPower") or 0.0
        meter = self._get_raw("meterPower") or 0.0
        boxes, external, _ = self._extra_production()

        production = _split_power(solar, "production") + boxes + external
        charging = _split_power(battery, "charging")
        discharging = _split_power(battery, "discharging")
        injection = _split_power(meter, "injection")
        consumption = _split_power(meter, "consumption")

        balance = production - charging - injection
        if self._mode == "autoconsumption":
            return round(max(0.0, balance), 0)
        if self._mode == "total_consumption":
            return round(max(0.0, balance + discharging + consumption), 0)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Détail de la production comptée (seulement avec d'autres sources)."""
        if self._sources is None:
            return None
        boxes, external, unavailable = self._extra_production()
        solar = self._get_raw("solarPower") or 0.0
        return {
            "battery_solar_power": round(_split_power(solar, "production"), 0),
            "beembox_power": round(boxes, 0),
            "external_power": round(external, 0),
            "unavailable_sources": unavailable,
        }


# Intervalle d'intégration des BeemEnergySensor, et écart maximal intégré.
ENERGY_UPDATE_INTERVAL = timedelta(seconds=60)
ENERGY_MAX_GAP = 2 * ENERGY_UPDATE_INTERVAL


class BeemEnergySensor(BeemBatterySensor, RestoreEntity):
    """Énergie (kWh) intégrée à partir d'une puissance de l'intégration.

    Prêt à l'emploi pour le tableau de bord Énergie, sans helper à créer.
    """

    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_icon = "mdi:counter"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, serial, source_key, mode, translation_key):
        super().__init__(serial, f"{source_key}_{mode}_kwh".lower(), translation_key)
        # unique_id du capteur de puissance intégré.
        self._power_unique_id = f"beem_{self._serial}_{source_key}_{mode}".lower()
        self._power_entity_id: str | None = None
        self._last_updated: datetime | None = None
        self._integrated_value = 0.0

    async def async_added_to_hass(self) -> None:
        # Pas de signal : ce capteur a son propre minuteur d'intégration.
        self._last_updated = datetime.now(UTC)
        last_state = await self.async_get_last_state()
        if last_state and (restored := to_float(last_state.state)) is not None:
            self._integrated_value = restored
        self.async_on_remove(
            async_track_time_interval(
                self.hass, self._handle_update, ENERGY_UPDATE_INTERVAL
            )
        )

    def _resolve_power_entity(self) -> str | None:
        if not self._power_entity_id:
            self._power_entity_id = er.async_get(self.hass).async_get_entity_id(
                "sensor", DOMAIN, self._power_unique_id
            )
        return self._power_entity_id

    async def _handle_update(self, _now=None) -> None:
        power_entity_id = self._resolve_power_entity()
        if not power_entity_id:
            return

        # L'horodatage avance même sans valeur exploitable : sinon, au retour
        # des données, toute la durée de la coupure serait intégrée avec la
        # puissance du moment (kWh fantômes).
        now = datetime.now(UTC)
        last_updated, self._last_updated = self._last_updated, now

        state = self.hass.states.get(power_entity_id)
        power_watts = to_float(state.state) if state is not None else None
        if power_watts is None:
            return

        if last_updated is not None:
            elapsed = (now - last_updated).total_seconds()
            # Un écart anormal (boucle d'événements bloquée, horloge
            # modifiée...) n'est pas intégré : la puissance y est inconnue.
            if 0 < elapsed <= ENERGY_MAX_GAP.total_seconds():
                self._integrated_value += abs(power_watts) * elapsed / 3600 / 1000
        self.async_write_ha_state()

    @property
    def native_value(self) -> float:
        return round(self._integrated_value, 3)


class BeemMqttLastUpdateSensor(BeemBatterySensor):
    """Heure de la dernière mesure MQTT reçue pour la batterie."""

    _attr_icon = "mdi:clock-outline"
    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, serial: str, mqtt_buffer: MqttBuffer) -> None:
        super().__init__(serial, "mqtt_last_update", "mqtt_last_update")
        self._mqtt_buffer = mqtt_buffer

    @property
    def native_value(self) -> datetime | None:
        measured = self._mqtt_buffer.value(LAST_MEASURE_KEY)
        if isinstance(measured, datetime):
            return measured
        return self._mqtt_buffer.last_ts()


class BeemMqttDebugSensor(BeemBatterySensor):
    """Contenu brut du buffer MQTT (diagnostic, désactivé par défaut)."""

    # Toutes les valeurs du buffer changent à chaque message : jamais enregistrées.
    _unrecorded_attributes = frozenset({MATCH_ALL})
    _attr_entity_registry_enabled_default = False
    _attr_icon = "mdi:bug"
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, serial: str, mqtt_buffer: MqttBuffer) -> None:
        super().__init__(serial, "mqtt_debug", "mqtt_debug")
        self._mqtt_buffer = mqtt_buffer

    @property
    def native_value(self) -> int:
        return len(self._mqtt_buffer)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        attrs: dict[str, Any] = {}
        for key, (value, ts) in self._mqtt_buffer.items():
            attrs[f"buf__{key}"] = value
            attrs[f"buf__{key}__ts"] = ts.isoformat()
        return attrs
