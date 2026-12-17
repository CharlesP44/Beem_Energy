"""Migration des entrées créées par Beem_Energy 2026.11 et antérieures."""

from copy import deepcopy
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.beem_energy.const import DOMAIN

from .conftest import ES_SERIAL, SERIAL
from .test_entities import _full_snapshot


def _legacy_entry(options: dict) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        title="Beem Energy (test@example.com)",
        data={"email": "test@example.com", "password": "ok"},
        options=options,
        unique_id="beem_123",
        version=1,
        minor_version=1,
    )


async def _setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_legacy_options_migrated(hass: HomeAssistant, mock_client):
    entry = _legacy_entry(
        {
            "freshness_window": 90,
            "rest_poll_interval": 300,
            "enable_internal_energy": True,
            "enable_backend_keepalive": True,
            "backend_keepalive_interval": 240,
        }
    )
    with patch(
        "custom_components.beem_energy.Store.async_remove", new=AsyncMock()
    ) as remove:
        await _setup(hass, entry)

    assert entry.minor_version == 2
    assert entry.options == {
        "freshness_window": 90,
        "rest_poll_interval": 300,
        "enable_backend_keepalive": True,
        "backend_keepalive_interval": 600,
    }
    remove.assert_awaited_once()


async def test_custom_keepalive_kept_or_capped(hass: HomeAssistant, mock_client):
    kept = _legacy_entry({"backend_keepalive_interval": 900})
    await _setup(hass, kept)
    assert kept.options["backend_keepalive_interval"] == 900

    capped = _legacy_entry({"backend_keepalive_interval": 1800})
    capped.add_to_hass(hass)
    await hass.config_entries.async_setup(capped.entry_id)
    await hass.async_block_till_done()
    assert capped.options["backend_keepalive_interval"] == 1500


async def test_entry_data_untouched(hass: HomeAssistant, mock_client):
    entry = _legacy_entry({})
    await _setup(hass, entry)
    assert entry.minor_version == 2
    assert entry.data["email"] == "test@example.com"
    assert entry.data["password"] == "ok"


async def test_future_version_refused(hass: HomeAssistant, mock_client):
    entry = MockConfigEntry(domain=DOMAIN, data={}, version=2, unique_id="beem_9")
    await _setup(hass, entry)
    assert entry.state.name == "MIGRATION_ERROR"


UID = SERIAL.lower()
ES = ES_SERIAL.lower()

# unique_id créés par Beem_Energy 2026.11.01 pour une batterie, un équipement
# solaire et un EnergySwitch : ils doivent être repris tels quels pour garder
# l'historique et les automatisations des utilisateurs.
LEGACY_UNIQUE_IDS = [
    f"beem_{UID}_allow_charge_from_grid",
    f"beem_{UID}_batterypower",
    f"beem_{UID}_batterypower_charging",
    f"beem_{UID}_batterypower_charging_kwh",
    f"beem_{UID}_batterypower_discharging",
    f"beem_{UID}_batterypower_discharging_kwh",
    f"beem_{UID}_capacityinkwh",
    f"beem_{UID}_charge_power",
    f"beem_{UID}_globalsoh",
    f"beem_{UID}_home_total_consumption",
    f"beem_{UID}_home_total_consumption_kwh",
    f"beem_{UID}_inverterpower",
    f"beem_{UID}_isbatteryinbackupmode",
    f"beem_{UID}_isbatteryworkingmodeok",
    f"beem_{UID}_lastknownmeasuredate",
    f"beem_{UID}_max_soc",
    f"beem_{UID}_maxpower",
    f"beem_{UID}_meterpower",
    f"beem_{UID}_meterpower_consumption",
    f"beem_{UID}_meterpower_consumption_kwh",
    f"beem_{UID}_meterpower_injection",
    f"beem_{UID}_meterpower_injection_kwh",
    f"beem_{UID}_min_soc",
    f"beem_{UID}_mode",
    f"beem_{UID}_mppt1power",
    f"beem_{UID}_mppt2power",
    f"beem_{UID}_mppt3power",
    f"beem_{UID}_mqtt_debug",
    f"beem_{UID}_mqtt_last_update",
    f"beem_{UID}_numberofcycles",
    f"beem_{UID}_numberofmodules",
    f"beem_{UID}_prevent_discharge",
    f"beem_{UID}_soc",
    f"beem_{UID}_solar_autoconsumption",
    f"beem_{UID}_solar_autoconsumption_kwh",
    f"beem_{UID}_solarpower",
    f"beem_{UID}_solarpower_production",
    f"beem_{UID}_solarpower_production_kwh",
    f"beem_{UID}_workingmodelabel",
    f"beem_es_{ES}_ch0_apparent_power",
    f"beem_es_{ES}_ch0_current",
    f"beem_es_{ES}_ch0_energy_active_returned_total",
    f"beem_es_{ES}_ch0_energy_active_total",
    f"beem_es_{ES}_ch0_freq",
    f"beem_es_{ES}_ch0_pf",
    f"beem_es_{ES}_ch0_power",
    f"beem_es_{ES}_ch0_voltage",
    f"beem_es_{ES}_ch1_apparent_power",
    f"beem_es_{ES}_ch1_current",
    f"beem_es_{ES}_ch1_energy_active_returned_total",
    f"beem_es_{ES}_ch1_energy_active_total",
    f"beem_es_{ES}_ch1_freq",
    f"beem_es_{ES}_ch1_pf",
    f"beem_es_{ES}_ch1_power",
    f"beem_es_{ES}_ch1_voltage",
    f"beem_solar_{UID}_1_mpptid",
    f"beem_solar_{UID}_1_orientation",
    f"beem_solar_{UID}_1_peakpower",
    f"beem_solar_{UID}_1_solarpanelsinparallel",
    f"beem_solar_{UID}_1_solarpanelsinseries",
    f"beem_solar_{UID}_1_tilt",
]


async def test_legacy_unique_ids_kept(
    hass: HomeAssistant, mock_config_entry, mock_client
):
    snapshot = _full_snapshot()
    snapshot["battery"]["solarEquipments"] = [
        {
            "mpptId": "1",
            "orientation": 180,
            "tilt": 30,
            "peakPower": 3000,
            "solarPanelsInParallel": 1,
            "solarPanelsInSeries": 8,
        }
    ]
    snapshot["batteries_by_serial"][SERIAL.upper()] = snapshot["battery"]
    mock_client.get_snapshot.side_effect = lambda **_: deepcopy(snapshot)
    await _setup(hass, mock_config_entry)

    registry = er.async_get(hass)
    current = {e.unique_id for e in registry.entities.values()}
    assert set(LEGACY_UNIQUE_IDS) <= current
