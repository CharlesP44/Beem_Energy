"""Bilan « consommation de la maison » avec BeemOn et capteurs externes.

Valeurs tirées d'un relevé réel (batterie + 2 BeemOn, 16/12/2026) : la
batterie se charge avec son PV et une partie de la production des BeemOn,
l'ancien calcul affichait alors 0 W.
"""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.beem_energy.const import DOMAIN
from custom_components.beem_energy.house_balance import (
    BeemBoxPowerTracker,
    assign_beemboxes,
)

from .conftest import SERIAL, SNAPSHOT
from .helpers import entity_id

UID = SERIAL.lower()
T0 = datetime(2026, 12, 16, 13, 7, tzinfo=UTC)


def _summary(total_day: float, produced_at: datetime, watt_hour: float = 180):
    return {
        "boxId": 22091,
        "totalDay": total_day,
        "wattHour": watt_hour,
        "lastProduction": produced_at.isoformat(),
    }


# --- Puissance des BeemOn -------------------------------------------------


def test_box_power_from_total_day_variation():
    tracker = BeemBoxPowerTracker()
    tracker.update({"1": _summary(2912, T0)})
    # Premier relevé : wattHour en secours.
    assert tracker.power("1", now=T0) == 180
    # 18 Wh en 2 min = 540 W.
    tracker.update({"1": _summary(2930, T0 + timedelta(minutes=2))})
    assert tracker.power("1", now=T0 + timedelta(minutes=3)) == pytest.approx(540)
    # Même relevé relu : puissance inchangée.
    tracker.update({"1": _summary(2930, T0 + timedelta(minutes=2))})
    assert tracker.power("1", now=T0 + timedelta(minutes=3)) == pytest.approx(540)


def test_box_power_midnight_reset_uses_watt_hour():
    tracker = BeemBoxPowerTracker()
    tracker.update({"1": _summary(2912, T0)})
    tracker.update({"1": _summary(3, T0 + timedelta(minutes=1), watt_hour=60)})
    assert tracker.power("1", now=T0 + timedelta(minutes=1)) == 60


def test_box_power_stale_counts_as_zero():
    tracker = BeemBoxPowerTracker()
    tracker.update({"1": _summary(2912, T0)})
    assert tracker.power("1", now=T0 + timedelta(minutes=16)) == 0
    assert tracker.power("unknown") is None


def test_assign_beemboxes_one_battery_per_box():
    data = {
        "batteries_by_serial": {
            "A": {"houseId": 1},
            "B": {"houseId": 2, "beemboxes": [{"id": 30}]},
            "C": {"houseId": 2},
        },
        "beemboxes_by_id": {
            "10": {"houseId": 2},  # première batterie de la maison 2
            "20": {},  # maison inconnue : première batterie
            "30": {"houseId": 1},  # rattachée à B par l'API
        },
    }
    assert assign_beemboxes(["A", "B", "C"], data) == {
        "a": ["20"],
        "b": ["10", "30"],
        "c": [],
    }


# --- Capteurs de l'intégration --------------------------------------------


def _snapshot() -> dict:
    """Batterie qui charge (1227 W) avec son PV (1008 W), injection 33 W."""
    snapshot = deepcopy(SNAPSHOT)
    battery = snapshot["batteries_by_serial"][SERIAL.upper()]
    battery.update(solarPower=1008, batteryPower=1227, meterPower=33)
    snapshot["beemboxes_by_id"] = {"22091": {"id": 22091, "name": "BeemOn Sud"}}
    snapshot["beemboxes_summary_by_id"] = {"22091": _summary(2912, _recent(3))}
    return snapshot


def _recent(minutes: int) -> datetime:
    now = datetime.now(UTC).replace(second=0, microsecond=0)
    return now - timedelta(minutes=minutes)


async def _setup(hass, mock_client, options=None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Beem Energy (test@example.com)",
        data={"email": "test@example.com", "password": "ok"},
        options=options or {},
        unique_id="beem_123",
    )
    snapshot = _snapshot()
    mock_client.get_snapshot = AsyncMock(side_effect=lambda **_: deepcopy(snapshot))
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    return entry


async def _next_box_sample(hass, entry, mock_client, total_day: float) -> None:
    snapshot = _snapshot()
    snapshot["beemboxes_summary_by_id"]["22091"] = _summary(total_day, _recent(1))
    mock_client.get_snapshot = AsyncMock(side_effect=lambda **_: deepcopy(snapshot))
    await entry.runtime_data.coordinator.async_refresh()
    await hass.async_block_till_done()


def _state(hass, mode: str):
    return hass.states.get(entity_id(hass, "sensor", f"beem_{UID}_{mode}"))


async def test_home_consumption_counts_beemon(hass: HomeAssistant, mock_client):
    entry = await _setup(hass, mock_client)
    # 18 Wh en 2 min : 540 W. 1008 + 540 - 1227 - 33 = 288 W.
    await _next_box_sample(hass, entry, mock_client, 2930)

    home = _state(hass, "home_total_consumption")
    assert float(home.state) == 288
    assert home.attributes["beembox_power"] == 540
    assert home.attributes["battery_solar_power"] == 1008
    assert home.attributes["unavailable_sources"] == []
    assert float(_state(hass, "solar_autoconsumption").state) == 288


async def test_home_consumption_without_beemon(hass: HomeAssistant, mock_client):
    """Option désactivée : ancien bilan (0 W ici), sans attributs de détail."""
    await _setup(hass, mock_client, {"include_beemboxes_in_balance": False})
    home = _state(hass, "home_total_consumption")
    assert float(home.state) == 0
    assert "beembox_power" not in home.attributes


async def test_home_consumption_counts_external_sensor(
    hass: HomeAssistant, mock_client
):
    hass.states.async_set("sensor.enphase_power", "0.5", {"unit_of_measurement": "kW"})
    entry = await _setup(
        hass,
        mock_client,
        {
            "include_beemboxes_in_balance": False,
            "extra_production_sensors": ["sensor.enphase_power", "sensor.missing"],
        },
    )
    home = _state(hass, "home_total_consumption")
    # 1008 + 500 - 1227 - 33 = 248 W.
    assert float(home.state) == 248
    assert home.attributes["external_power"] == 500
    assert home.attributes["unavailable_sources"] == ["sensor.missing"]

    # Le capteur suit les changements du capteur externe.
    hass.states.async_set("sensor.enphase_power", "800", {"unit_of_measurement": "W"})
    await hass.async_block_till_done()
    assert float(_state(hass, "home_total_consumption").state) == 548
    assert entry.state is ConfigEntryState.LOADED
