# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
import asyncio
import logging
import os
import csv
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import voluptuous as vol
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    entity_registry as er,
)
from homeassistant.helpers.service import async_register_admin_service
from homeassistant.util import dt as dt_util, slugify

from beem_energy import BeemAuthError, BeemError, BeemRateLimitError

from ..const import DOMAIN

_LOGGER = logging.getLogger(__name__)

API_DELAY = 1
# Taille des morceaux d'historique demandés à l'API, et période maximale d'un
# export : un an fait déjà 53 morceaux × 5 historiques = 265 requêtes.
HISTORY_CHUNK = timedelta(days=7)
MAX_EXPORT_DAYS = 366

API_NAMES = (
    "production",
    "house_active",
    "house_returned",
    "battery_charged",
    "battery_discharged",
)

# --- Définition des services ---
SERVICE_EXPORT_CSV = "export_to_csv"
SERVICE_EXPORT_FOR_IMPORT = "export_for_import"
SERVICE_EXPORT_FOR_HA_IMPORT = "export_for_ha_import"

BASE_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Required("device"): vol.All(cv.ensure_list, [cv.string]),
        vol.Required("start_date"): cv.date,
        vol.Required("end_date"): cv.date,
    }
)


# Dossier d'export, hors de www/ : tout fichier de www/ est servi sans
# authentification sous /local/.
EXPORT_SUBDIR = "beem_exports"
# Ancien emplacement (avant 2026.12), encore lu par l'import en masse.
LEGACY_EXPORT_SUBDIR = "www/beem_exports"


# --- Fonctions utilitaires ---
def loaded_entry_for_device(hass: HomeAssistant, device_id: str):
    """Entrée Beem chargée à laquelle appartient l'appareil ciblé.

    Lève ServiceValidationError si l'appareil est inconnu, n'est pas un
    appareil Beem, ou si son compte n'est pas chargé.
    """
    device = dr.async_get(hass).async_get(device_id)
    if device is None:
        raise ServiceValidationError(f"Appareil inconnu : {device_id}")
    # Home Assistant 2026.10+ : un appareil n'a plus qu'une entrée
    # (config_entry_id) ; avant, un ensemble (config_entries).
    if hasattr(device, "config_entry_id"):
        entry_ids = [device.config_entry_id]
    else:
        entry_ids = list(device.config_entries)
    for entry_id in entry_ids:
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            continue
        if entry.state is not ConfigEntryState.LOADED:
            raise ServiceValidationError(
                f"Le compte Beem de l'appareil {device.name} n'est pas chargé."
            )
        return entry
    raise ServiceValidationError(
        f"L'appareil {device.name or device_id} n'est pas un appareil Beem Energy."
    )


def export_dir(hass: HomeAssistant) -> str:
    """Dossier des exports CSV (non publié par le serveur web de HA)."""
    return hass.config.path(EXPORT_SUBDIR)


def _account_slug(hass: HomeAssistant, entry_id: str) -> str:
    """Identifiant de compte pour les noms de fichiers, sans donnée personnelle.

    Avant 2026.12, le titre de l'entrée (qui contient l'e-mail) était utilisé.
    """
    entry = hass.config_entries.async_get_entry(entry_id)
    return slugify((entry and entry.unique_id) or entry_id)


def _api_names(battery_id: int | None) -> list[str]:
    return [n for n in API_NAMES if battery_id or not n.startswith("battery_")]


def check_export_request(entry, start_date, end_date) -> None:
    """Refuse un export qui solliciterait trop l'API Beem.

    Période inversée ou de plus de MAX_EXPORT_DAYS jours, ou pause en cours
    après un HTTP 429.
    """
    if end_date < start_date:
        raise ServiceValidationError(
            "La date de fin doit être postérieure ou égale à la date de début."
        )
    days = (end_date - start_date).days + 1
    if days > MAX_EXPORT_DAYS:
        raise ServiceValidationError(
            f"Période trop longue ({days} jours) : {MAX_EXPORT_DAYS} jours au maximum "
            "par export. Découpez l'export en plusieurs périodes."
        )
    if entry.runtime_data.coordinator.paused:
        raise HomeAssistantError(
            "L'API Beem est temporairement limitée (HTTP 429). "
            "Réessayez l'export dans une quinzaine de minutes."
        )


async def _fetch_measures(
    coordinator, api_name: str, battery_id, start_dt: datetime, end_dt: datetime
) -> list[dict]:
    """Historique horaire via BeemClient.get_history, par morceaux de 7 jours.

    Un morceau en erreur (serveur, réseau) est ignoré. Un HTTP 429 arrête
    tout l'export et suspend les appels de l'intégration : les morceaux
    suivants seraient refusés eux aussi et prolongeraient le blocage.

    Retourne des lignes {"start": datetime UTC, "value": Wh, "device_id": ...}.
    """
    rows: list[dict] = []
    cursor = start_dt
    while cursor < end_dt:
        chunk_end = min(end_dt, cursor + HISTORY_CHUNK)
        try:
            rows.extend(
                await coordinator.client.get_history(
                    api_name,
                    cursor,
                    chunk_end,
                    battery_id=battery_id if api_name.startswith("battery_") else None,
                    scale="PT60M",
                    chunk=HISTORY_CHUNK,
                    chunk_delay=0,
                )
            )
        except BeemRateLimitError as err:
            coordinator.pause_after_rate_limit(err)
            raise HomeAssistantError(
                "L'API Beem a limité les requêtes (HTTP 429) : export interrompu. "
                "Réessayez dans une quinzaine de minutes."
            ) from err
        except BeemAuthError as err:
            raise HomeAssistantError(f"Identifiants Beem refusés : {err}") from err
        except BeemError as err:
            _LOGGER.warning(
                "Historique %s du %s au %s ignoré : %s",
                api_name,
                cursor,
                chunk_end,
                err,
            )
        cursor = chunk_end
        if cursor < end_dt:
            await asyncio.sleep(API_DELAY)

    measures = []
    for row in rows:
        dt_utc = dt_util.parse_datetime(str(row["start"]))
        if dt_utc is None:
            continue
        measures.append(
            {
                "start": dt_util.as_utc(dt_utc),
                "value": float(row["value"]),
                "device_id": row.get("device_id"),
            }
        )
    return measures


def _write_csv_sync(file_path: str, all_rows: list[dict], fieldnames: list[str]):
    _LOGGER.debug("Écriture de %d lignes dans %s", len(all_rows), file_path)
    os.makedirs(os.path.dirname(file_path), exist_ok=True)
    with open(file_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_rows)


# --- Logique des services ---
async def async_export_to_csv(service_call: ServiceCall):
    """Service pour exporter les données historiques en CSV standard."""
    hass = service_call.hass
    start_date = service_call.data["start_date"]
    end_date = service_call.data["end_date"]

    device_ids = service_call.data.get("device", [])
    if not isinstance(device_ids, list):
        device_ids = [device_ids]
    if not device_ids:
        raise ServiceValidationError("Aucun appareil n'a été ciblé pour l'exportation.")

    for device_id in device_ids:
        entry = loaded_entry_for_device(hass, device_id)
        check_export_request(entry, start_date, end_date)
        entry_id = entry.entry_id
        _LOGGER.info(
            "Exportation CSV pour le compte %s (appareil %s), de %s à %s",
            entry_id,
            device_id,
            start_date,
            end_date,
        )

        coordinator = entry.runtime_data.coordinator
        if not coordinator.data:
            continue

        battery_id = coordinator.data.get("battery", {}).get("id")
        if not battery_id:
            _LOGGER.warning("Aucun ID de batterie pour le compte %s.", entry_id)

        CSV_DIR = export_dir(hass)
        start_dt = dt_util.as_local(datetime.combine(start_date, datetime.min.time()))
        end_dt = dt_util.as_local(
            datetime.combine(end_date + timedelta(days=1), datetime.min.time())
        )

        for api_name in _api_names(battery_id):
            _LOGGER.info(
                "📡 Traitement de : %s pour l'appareil %s", api_name, device_id
            )
            all_rows = []
            for m in await _fetch_measures(
                coordinator, api_name, battery_id, start_dt, end_dt
            ):
                dt_paris = m["start"].astimezone(ZoneInfo("Europe/Paris"))
                all_rows.append(
                    {
                        "startDate_utc": m["start"].isoformat(),
                        "datetime_paris": dt_paris.strftime("%Y-%m-%d %H:%M:%S"),
                        "device_id": str(m["device_id"] or "N/A"),
                        "value_Wh": m["value"],
                    }
                )

            if all_rows:
                entry_title = _account_slug(hass, entry_id)
                filename = (
                    f"{api_name}_export_{entry_title}_{start_date}_to_{end_date}.csv"
                )
                file_path = os.path.join(CSV_DIR, filename)

                fieldnames = [
                    "startDate_utc",
                    "datetime_paris",
                    "device_id",
                    "value_Wh",
                ]
                await hass.async_add_executor_job(
                    _write_csv_sync,
                    file_path,
                    sorted(all_rows, key=lambda x: x["datetime_paris"]),
                    fieldnames,
                )

                _LOGGER.info(
                    f"✅ Fichier exporté : {file_path} ({len(all_rows)} lignes)"
                )
            else:
                _LOGGER.info(f"Aucune donnée à exporter pour {api_name}")

    await hass.services.async_call(
        "persistent_notification",
        "create",
        {
            "title": "Beem Energy Export",
            "message": f"Exportation CSV terminée. Fichiers dans {export_dir(hass)}.",
        },
    )


async def async_export_for_import(service_call: ServiceCall):
    """Service pour exporter les données dans un format cumulatif générique."""
    hass = service_call.hass
    start_date, end_date = (
        service_call.data["start_date"],
        service_call.data["end_date"],
    )
    device_ids = service_call.data.get("device", [])
    if not isinstance(device_ids, list):
        device_ids = [device_ids]
    if not device_ids:
        raise ServiceValidationError("Aucun appareil n'a été ciblé.")

    for device_id in device_ids:
        entry = loaded_entry_for_device(hass, device_id)
        check_export_request(entry, start_date, end_date)
        entry_id = entry.entry_id
        _LOGGER.info(
            "Export (format import) pour le compte %s de %s à %s",
            entry_id,
            start_date,
            end_date,
        )

        coordinator = entry.runtime_data.coordinator
        if not coordinator.data:
            continue

        battery_id = coordinator.data.get("battery", {}).get("id")

        CSV_DIR = export_dir(hass)
        start_dt = dt_util.as_local(datetime.combine(start_date, datetime.min.time()))
        end_dt = dt_util.as_local(
            datetime.combine(end_date + timedelta(days=1), datetime.min.time())
        )

        for api_name in _api_names(battery_id):
            _LOGGER.info(
                "Traitement (format import) de : %s pour l'appareil %s",
                api_name,
                device_id,
            )
            raw_measures = await _fetch_measures(
                coordinator, api_name, battery_id, start_dt, end_dt
            )
            if not raw_measures:
                _LOGGER.info(
                    f"Aucune donnée trouvée pour {api_name} sur cette période, fichier non créé."
                )
                continue
            if api_name == "production":
                hourly_agg = {
                    m["start"].strftime("%Y-%m-%d %H:00:00"): 0.0 for m in raw_measures
                }
                for m in raw_measures:
                    hourly_agg[m["start"].strftime("%Y-%m-%d %H:00:00")] += m["value"]
                processed_measures = [
                    {
                        "start": datetime.fromisoformat(k).replace(tzinfo=timezone.utc),
                        "value": v,
                    }
                    for k, v in hourly_agg.items()
                ]
            else:
                processed_measures = raw_measures

            processed_measures.sort(key=lambda x: x["start"])
            all_rows_for_import, cumulative_sum_kwh = [], 0.0
            entry_title = _account_slug(hass, entry_id)
            statistic_id = f"beem_energy:{api_name}_{entry_title}"

            for measure in processed_measures:
                cumulative_sum_kwh += measure["value"] / 1000.0
                dt_paris = measure["start"].astimezone(ZoneInfo("Europe/Paris"))
                all_rows_for_import.append(
                    {
                        "statistic_id": statistic_id,
                        "unit": "kWh",
                        "start": dt_paris.strftime("%d.%m.%Y %H:%M"),
                        "state": "",
                        "sum": round(cumulative_sum_kwh, 6),
                    }
                )

            filename = (
                f"{api_name}_import_format_{entry_title}_{start_date}_to_{end_date}.csv"
            )
            file_path = os.path.join(CSV_DIR, filename)
            await hass.async_add_executor_job(
                _write_csv_sync,
                file_path,
                all_rows_for_import,
                ["statistic_id", "unit", "start", "state", "sum"],
            )
            _LOGGER.info(f"✅ Fichier (format import) exporté : {file_path}")

    await hass.services.async_call(
        "persistent_notification",
        "create",
        {
            "title": "Beem Energy Export",
            "message": f"Exportation (format import) terminée. Fichiers dans {export_dir(hass)}.",
        },
    )


async def async_export_for_ha_import(service_call: ServiceCall):
    """Exporte les données en utilisant les entity_id des capteurs existants."""
    hass = service_call.hass
    start_date, end_date = (
        service_call.data["start_date"],
        service_call.data["end_date"],
    )
    device_ids = service_call.data.get("device", [])
    if not isinstance(device_ids, list):
        device_ids = [device_ids]
    if not device_ids:
        raise ServiceValidationError("Aucun appareil n'a été ciblé.")

    ent_reg = er.async_get(hass)

    for device_id in device_ids:
        entry = loaded_entry_for_device(hass, device_id)
        check_export_request(entry, start_date, end_date)
        entry_id = entry.entry_id
        _LOGGER.info(
            "Export (format HA) pour le compte %s de %s à %s",
            entry_id,
            start_date,
            end_date,
        )

        coordinator = entry.runtime_data.coordinator
        if not coordinator.data:
            continue

        battery_id = coordinator.data.get("battery", {}).get("id")
        main_serial_lower = coordinator.data.get("main_battery_serial", "").lower()
        if not main_serial_lower:
            _LOGGER.error(
                "Impossible de trouver le numéro de série principal pour le compte %s.",
                entry_id,
            )
            continue

        API_TO_SENSOR_MAP = {
            "production": ("solarPower", "production"),
            "house_returned": ("meterPower", "injection"),
            "house_active": ("meterPower", "consumption"),
            "battery_discharged": ("batteryPower", "discharging"),
            "battery_charged": ("batteryPower", "charging"),
        }
        CSV_DIR = export_dir(hass)

        start_dt = dt_util.as_local(datetime.combine(start_date, datetime.min.time()))
        end_dt = dt_util.as_local(
            datetime.combine(end_date + timedelta(days=1), datetime.min.time())
        )

        for api_name, (source_key, mode) in API_TO_SENSOR_MAP.items():
            if api_name.startswith("battery_") and not battery_id:
                continue

            ckey = f"{source_key.lower()}_{mode}_kwh"
            unique_id = f"beem_{main_serial_lower}_{ckey}"
            entity_id = ent_reg.async_get_entity_id("sensor", DOMAIN, unique_id)

            if not entity_id:
                _LOGGER.warning(
                    f"Capteur avec unique_id '{unique_id}' non trouvé, export ignoré."
                )
                continue

            statistic_id = entity_id
            _LOGGER.info(f"Traitement (format HA) de : {api_name} -> {statistic_id}")

            raw_measures = await _fetch_measures(
                coordinator, api_name, battery_id, start_dt, end_dt
            )
            if not raw_measures:
                _LOGGER.info(
                    f"Aucune donnée trouvée pour {api_name} sur cette période, fichier non créé."
                )
                continue

            if api_name == "production":
                hourly_agg = {
                    m["start"].strftime("%Y-%m-%d %H:00:00"): 0.0 for m in raw_measures
                }
                for m in raw_measures:
                    hourly_agg[m["start"].strftime("%Y-%m-%d %H:00:00")] += m["value"]
                processed_measures = [
                    {
                        "start": datetime.fromisoformat(k).replace(tzinfo=timezone.utc),
                        "value": v,
                    }
                    for k, v in hourly_agg.items()
                ]
            else:
                processed_measures = raw_measures

            processed_measures.sort(key=lambda x: x["start"])
            all_rows, cumulative_sum_kwh = [], 0.0
            for measure in processed_measures:
                cumulative_sum_kwh += measure["value"] / 1000.0
                dt_paris = measure["start"].astimezone(ZoneInfo("Europe/Paris"))
                all_rows.append(
                    {
                        "statistic_id": statistic_id,
                        "unit": "kWh",
                        "start": dt_paris.strftime("%d.%m.%Y %H:%M"),
                        "state": "",
                        "sum": round(cumulative_sum_kwh, 6),
                    }
                )

            filename = f"{statistic_id.replace('sensor.', '')}_import_ha_{start_date}_to_{end_date}.csv"
            file_path = os.path.join(CSV_DIR, filename)
            await hass.async_add_executor_job(
                _write_csv_sync,
                file_path,
                all_rows,
                ["statistic_id", "unit", "start", "state", "sum"],
            )
            _LOGGER.info(f"✅ Fichier (format HA) exporté : {file_path}")

    await hass.services.async_call(
        "persistent_notification",
        "create",
        {
            "title": "Beem Energy Export",
            "message": f"Exportation (format HA) terminée. Fichiers dans {export_dir(hass)}.",
        },
    )


# --- Fonctions d'enregistrement et de déchargement ---
def async_register_export_services(hass: HomeAssistant):
    """Enregistre les services d'export, réservés aux administrateurs.

    Un export interroge longuement l'API Beem : il ne doit pas pouvoir être
    lancé par n'importe quel utilisateur.
    """
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_EXPORT_CSV,
        async_export_to_csv,
        schema=BASE_SERVICE_SCHEMA,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_EXPORT_FOR_IMPORT,
        async_export_for_import,
        schema=BASE_SERVICE_SCHEMA,
    )
    async_register_admin_service(
        hass,
        DOMAIN,
        SERVICE_EXPORT_FOR_HA_IMPORT,
        async_export_for_ha_import,
        schema=BASE_SERVICE_SCHEMA,
    )
