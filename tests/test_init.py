from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState

from homeassistant.core import HomeAssistant

from beem_energy import BeemAuthError, BeemConnectionError, BeemRateLimitError

from custom_components.beem_energy.const import DOMAIN

from .conftest import ES_SERIAL, SERIAL


async def test_setup_and_unload_entry(
    hass: HomeAssistant, setup_integration, mock_client
):
    entry = setup_integration
    assert entry.state is ConfigEntryState.LOADED
    assert entry.runtime_data.client is mock_client

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    mock_client.session.stop.assert_awaited()
    # Les flux ouverts sont fermés, comme le fait l'app Beem.
    mock_client.stop_battery_streaming.assert_awaited()
    mock_client.stop_energy_switch_streaming.assert_awaited()


async def test_unload_survives_stream_stop_errors(
    hass: HomeAssistant, setup_integration, mock_client
):
    mock_client.stop_battery_streaming.side_effect = BeemConnectionError("503")
    assert await hass.config_entries.async_unload(setup_integration.entry_id)
    await hass.async_block_till_done()
    assert setup_integration.state is ConfigEntryState.NOT_LOADED


async def test_mqtt_topics_keep_serial_case(
    hass: HomeAssistant, setup_integration, mock_client
):
    """Les topics MQTT sont sensibles à la casse : jamais de mise en majuscules."""
    session = mock_client.session
    session.start.assert_called_once()
    assert f"battery/{SERIAL}/sys/streaming" in session.topics
    assert f"brain/{ES_SERIAL.lower()}/events/rpc" in session.topics
    assert session.kwargs["client_id"] == "beemapp-123-1"


async def test_tokens_saved_in_entry(
    hass: HomeAssistant, mock_config_entry, mock_client
):
    """Les tokens renouvelés par BeemClient sont réécrits dans la config entry."""
    from custom_components.beem_energy import create_client

    mock_config_entry.add_to_hass(hass)
    with patch("custom_components.beem_energy.BeemClient") as client_cls:
        create_client(hass, mock_config_entry)
        callback = client_cls.call_args.kwargs["on_tokens_updated"]
    callback(
        {"access_token": "new", "user_id": "123", "mqtt_client_id": "beemapp-123-1"}
    )
    assert mock_config_entry.data["access_token"] == "new"
    assert mock_config_entry.data["client_id"] == "beemapp-123-1"
    assert mock_config_entry.data["password"] == "ok"


async def test_setup_retry_on_connection_error(
    hass: HomeAssistant, mock_config_entry, mock_client
):
    mock_client.ensure_access_token.side_effect = BeemConnectionError("down")
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_retry_and_notify_on_rate_limit(
    hass: HomeAssistant, mock_config_entry, mock_client
):
    mock_client.ensure_access_token.side_effect = BeemRateLimitError(
        "429", retry_after=600
    )
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_error_on_auth_error(
    hass: HomeAssistant, mock_config_entry, mock_client
):
    mock_client.ensure_access_token.side_effect = BeemAuthError("bad")
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    # Identifiants refusés : Home Assistant propose de se reconnecter.
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_stream_client_id_identifies_home_assistant(
    hass: HomeAssistant, mock_config_entry
):
    """Demande de Beem : les data-stream de HA ont un clientId « ha-stream-… »."""
    from custom_components.beem_energy import create_client

    mock_config_entry.add_to_hass(hass)
    with patch("custom_components.beem_energy.BeemClient") as client_cls:
        create_client(hass, mock_config_entry)
    stream_id = client_cls.call_args.kwargs["stream_client_id"]
    assert stream_id.startswith(f"ha-stream-{mock_config_entry.entry_id}-")


async def test_user_agent_identifies_home_assistant(
    hass: HomeAssistant, mock_config_entry
):
    """Demande de Beem : le User-Agent annonce Home Assistant et l'intégration."""
    from homeassistant.const import __version__ as ha_version

    from custom_components.beem_energy import create_client

    mock_config_entry.add_to_hass(hass)
    with patch("custom_components.beem_energy.BeemClient") as client_cls:
        create_client(hass, mock_config_entry)
    agent = client_cls.call_args.kwargs["user_agent"]
    assert agent.startswith(f"HomeAssistant/{ha_version} beem_energy/")
