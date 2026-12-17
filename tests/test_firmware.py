"""Capteurs « Firmware » : diagnostic, désactivés par défaut, lus toutes les 12 h."""

from datetime import timedelta

from beem_energy import BeemAPIError, BeemRateLimitError
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from .conftest import SERIAL
from .helpers import entity_id

UID = SERIAL.lower()
UNIQUE_IDS = {
    f"beem_{UID}_firmware": "4.4.2",
    f"beem_{UID}_firmware_data_logger": "4.1.2.5",
    f"beem_{UID}_firmware_monitor": "233.05",
    f"beem_{UID}_firmware_dc_ac": "412.37",
    f"beem_{UID}_firmware_dc_dc": "406.08",
    f"beem_{UID}_firmware_bms": "1.12",
}


async def _enable_all(hass: HomeAssistant, entry) -> None:
    registry = er.async_get(hass)
    for unique_id in UNIQUE_IDS:
        registry.async_update_entity(
            entity_id(hass, "sensor", unique_id), disabled_by=None
        )
    # Home Assistant recharge l'entrée 30 s après l'activation d'une entité.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))
    await hass.async_block_till_done()


async def test_firmware_sensors_are_disabled_diagnostics_without_api_call(
    hass: HomeAssistant, setup_integration, mock_client
):
    registry = er.async_get(hass)
    for unique_id in UNIQUE_IDS:
        entry = registry.async_get(entity_id(hass, "sensor", unique_id))
        assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert entry.entity_category is EntityCategory.DIAGNOSTIC

    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=13))
    await hass.async_block_till_done()
    mock_client.get_battery_firmwares.assert_not_called()


async def test_enabled_firmware_sensors_show_versions(
    hass: HomeAssistant, setup_integration, mock_client
):
    await _enable_all(hass, setup_integration)

    for unique_id, version in UNIQUE_IDS.items():
        assert hass.states.get(entity_id(hass, "sensor", unique_id)).state == version
    # Un seul appel pour les six capteurs de la batterie.
    mock_client.get_battery_firmwares.assert_awaited_once_with(42)

    bms = hass.states.get(entity_id(hass, "sensor", f"beem_{UID}_firmware_bms"))
    assert bms.attributes["upgrade_available"] is False

    # Rien avant 12 h, puis un nouvel appel.
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=6))
    await hass.async_block_till_done()
    assert mock_client.get_battery_firmwares.await_count == 1
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=12, minutes=1))
    await hass.async_block_till_done()
    assert mock_client.get_battery_firmwares.await_count == 2


async def test_firmware_error_keeps_last_versions(
    hass: HomeAssistant, setup_integration, mock_client
):
    await _enable_all(hass, setup_integration)
    mock_client.get_battery_firmwares.side_effect = BeemAPIError("boom", status=500)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=12, minutes=1))
    await hass.async_block_till_done()
    state = hass.states.get(entity_id(hass, "sensor", f"beem_{UID}_firmware"))
    assert state.state == "4.4.2"


async def test_firmware_rate_limit_pauses_the_integration(
    hass: HomeAssistant, setup_integration, mock_client
):
    await _enable_all(hass, setup_integration)
    coordinator = setup_integration.runtime_data.coordinator
    mock_client.get_battery_firmwares.side_effect = BeemRateLimitError(
        "slow down", retry_after=None
    )
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(hours=12, minutes=1))
    await hass.async_block_till_done()
    assert coordinator.paused
