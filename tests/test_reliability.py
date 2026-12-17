"""Lot 3 : options, état de l'entrée, services, disponibilité des capteurs."""

from datetime import timedelta
from unittest.mock import patch

import pytest
from beem_energy import BeemConnectionError, BeemError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.beem_energy.const import DOMAIN

from .conftest import SERIAL, _make_client
from .helpers import device_by_identifier, entity_id

UID = SERIAL.lower()

OPTIONS = {
    "freshness_window": 300,
    "rest_poll_interval": 600,
    "enable_backend_keepalive": True,
    "backend_keepalive_interval": 300,
}


async def test_options_flow_saves_and_reloads(
    hass: HomeAssistant, setup_integration, mock_client
):
    entry = setup_integration
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "init"

    starts = mock_client.mqtt_session.call_count
    result2 = await hass.config_entries.options.async_configure(
        result["flow_id"], user_input=OPTIONS
    )
    await hass.async_block_till_done()

    assert result2["type"] == FlowResultType.CREATE_ENTRY
    assert dict(entry.options) == {
        **OPTIONS,
        "include_beemboxes_in_balance": True,
        "extra_production_sensors": [],
    }
    # Rechargée : nouvelle session MQTT et intervalle REST appliqué.
    assert entry.state is ConfigEntryState.LOADED
    assert mock_client.mqtt_session.call_count == starts + 1
    coordinator = entry.runtime_data.coordinator
    assert coordinator.update_interval == timedelta(seconds=600)


async def test_saving_tokens_does_not_reload(
    hass: HomeAssistant, setup_integration, mock_client
):
    """Le renouvellement des tokens met à jour l'entrée sans la recharger."""
    entry = setup_integration
    starts = mock_client.mqtt_session.call_count
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, "access_token": "renewed"}
    )
    await hass.async_block_till_done()
    assert mock_client.mqtt_session.call_count == starts


async def test_keepalive_disabled_by_option(
    hass: HomeAssistant, mock_config_entry, mock_client
):
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={**OPTIONS, "enable_backend_keepalive": False}
    )
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=10))
    await hass.async_block_till_done()
    mock_client.keep_alive.assert_not_awaited()


async def test_keepalive_uses_interval_option(
    hass: HomeAssistant, mock_config_entry, mock_client
):
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(mock_config_entry, options=OPTIONS)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    # Keep-alive EnergySwitch immédiat au démarrage.
    calls = mock_client.keep_alive.await_count
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=150))
    await hass.async_block_till_done()
    assert mock_client.keep_alive.await_count == calls
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=310))
    await hass.async_block_till_done()
    assert mock_client.keep_alive.await_count > calls


async def test_retry_after_failed_setup_uses_new_client(
    hass: HomeAssistant, mock_config_entry
):
    """Un échec après le premier refresh ne laisse pas de coordinator en cache."""
    first, second = _make_client(), _make_client()
    first.get_mqtt_client_id.side_effect = BeemConnectionError("down")
    with patch("custom_components.beem_energy.BeemClient", side_effect=[first, second]):
        mock_config_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
        assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY

        await hass.config_entries.async_reload(mock_config_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert mock_config_entry.runtime_data.client is second
    assert mock_config_entry.runtime_data.coordinator.client is second


async def test_services_survive_unloading_another_account(
    hass: HomeAssistant, setup_integration, mock_client
):
    other = MockConfigEntry(
        domain=DOMAIN,
        title="Beem Energy (autre)",
        data={"email": "autre@example.invalid", "password": "ok"},
        unique_id="beem_456",
    )
    other.add_to_hass(hass)
    await hass.config_entries.async_setup(other.entry_id)
    await hass.async_block_till_done()

    assert await hass.config_entries.async_unload(other.entry_id)
    await hass.async_block_till_done()
    for service in (
        "export_to_csv",
        "export_for_import",
        "export_for_ha_import",
        "import_statistic",
        "import_ha_statistics_files",
    ):
        assert hass.services.has_service(DOMAIN, service), service


async def test_export_rejects_unknown_device(hass: HomeAssistant, setup_integration):
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "export_to_csv",
            {"device": "inconnu", "start_date": "2026-12-01", "end_date": "2026-12-02"},
            blocking=True,
        )


async def test_export_rejects_unloaded_account(hass: HomeAssistant, setup_integration):
    device = device_by_identifier(hass, UID)
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "export_to_csv",
            {"device": device.id, "start_date": "2026-12-01", "end_date": "2026-12-02"},
            blocking=True,
        )


async def test_sensor_unavailable_without_fresh_data(
    hass: HomeAssistant, setup_integration, mock_client
):
    """Ni MQTT frais ni REST à jour : le capteur est indisponible, pas figé."""
    soc = entity_id(hass, "sensor", f"beem_{UID}_soc")
    assert float(hass.states.get(soc).state) == 88

    coordinator = setup_integration.runtime_data.coordinator
    mock_client.get_snapshot.side_effect = BeemError("down")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(soc).state == "unavailable"

    # Un message MQTT frais rend la valeur, même sans REST.
    mock_client.session.callback(f"battery/{SERIAL}/sys/streaming", {"soc": 61})
    await hass.async_block_till_done()
    assert float(hass.states.get(soc).state) == 61


async def test_stale_mqtt_falls_back_to_rest(
    hass: HomeAssistant, setup_integration, mock_client
):
    soc = entity_id(hass, "sensor", f"beem_{UID}_soc")
    mock_client.session.callback(f"battery/{SERIAL}/sys/streaming", {"soc": 61})
    await hass.async_block_till_done()
    assert float(hass.states.get(soc).state) == 61

    # Au-delà de la fenêtre de fraîcheur (120 s), retour à la valeur REST.
    future = dt_util.utcnow() + timedelta(seconds=200)
    with patch(
        "custom_components.beem_energy.buffers.datetime", wraps=dt_util.dt.datetime
    ) as fake_datetime:
        fake_datetime.now.return_value = future
        async_fire_time_changed(hass, future)
        await hass.async_block_till_done()
    assert float(hass.states.get(soc).state) == 88


async def test_debug_sensor_disabled_and_not_recorded(
    hass: HomeAssistant, setup_integration
):
    from custom_components.beem_energy.sensor import BeemMqttDebugSensor

    registry = er.async_get(hass)
    entry_id = registry.async_get_entity_id("sensor", DOMAIN, f"beem_{UID}_mqtt_debug")
    assert (
        registry.async_get(entry_id).disabled_by is er.RegistryEntryDisabler.INTEGRATION
    )
    assert "*" in BeemMqttDebugSensor._unrecorded_attributes


async def test_keepalive_defaults_to_ten_minutes(
    hass: HomeAssistant, setup_integration, mock_client
):
    calls = mock_client.keep_alive.await_count
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=310))
    await hass.async_block_till_done()
    assert mock_client.keep_alive.await_count == calls
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=610))
    await hass.async_block_till_done()
    assert mock_client.keep_alive.await_count > calls


async def test_old_keepalive_option_is_capped(
    hass: HomeAssistant, mock_config_entry, mock_client
):
    """Une option enregistrée à 1800 s laisserait expirer le flux (30 min)."""
    mock_config_entry.add_to_hass(hass)
    hass.config_entries.async_update_entry(
        mock_config_entry, options={**OPTIONS, "backend_keepalive_interval": 1800}
    )
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    calls = mock_client.keep_alive.await_count
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=1510))
    await hass.async_block_till_done()
    assert mock_client.keep_alive.await_count > calls
