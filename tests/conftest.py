"""Fixtures communes : BeemClient (pybeem) est entièrement simulé."""

from copy import deepcopy
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.beem_energy.const import DOMAIN

# Numéro de série synthétique, en casse mixte comme les vrais : les topics MQTT
# doivent garder cette casse, les unique_id sont en minuscules.
SERIAL = "BtTest123"
ES_SERIAL = "A1B2C3D4E5F6"

BATTERY = {
    "serialNumber": SERIAL,
    "id": 42,
    "soc": 88,
    "solarPower": 1200,
    "batteryPower": -500,
    "meterPower": 200,
    "inverterPower": 700,
    "control_parameters": {
        "mode": "advanced",
        "canChangeMode": True,
        "minSoc": 15,
        "maxSoc": 95,
        "allowChargeFromGrid": False,
        "preventDischarge": True,
        "chargeFromGridMaxPower": 1000,
        "chargeFromGridSchedules": [{"start": "00:30", "stop": "06:05"}],
        "preventDischargeSchedules": [{"start": "14:20", "stop": "16:20"}],
    },
}

SNAPSHOT = {
    "battery": BATTERY,
    "main_battery_serial": SERIAL.upper(),
    "batteries": [{"serialNumber": SERIAL, "id": 42}],
    "batteries_by_serial": {SERIAL.upper(): BATTERY},
    "energyswitches": [{"serialNumber": ES_SERIAL, "id": 7}],
    "energyswitch_serial": ES_SERIAL,
    "energyswitch_id": 7,
    "solar_equipments": [],
    "solar_equipments_by_serial": {},
    "solar_equipments_by_mppt": {},
    "beemboxes": [],
    "beemboxes_by_id": {},
    "beemboxes_summary_by_id": {},
}

FIRMWARES = {
    "escalationLevel": None,
    "targetFirmwareVersion": None,
    "components": [
        {
            "component": "data-logger",
            "upgradeAvailable": False,
            "targetFirmwareVersion": "4.1.2.5",
        },
        {
            "component": "monitor",
            "upgradeAvailable": False,
            "targetFirmwareVersion": "233.05",
        },
        {
            "component": "dc-ac",
            "upgradeAvailable": False,
            "targetFirmwareVersion": "412.37",
        },
        {
            "component": "dc-dc",
            "upgradeAvailable": False,
            "targetFirmwareVersion": "406.08",
        },
        {
            "component": "bms",
            "upgradeAvailable": False,
            "targetFirmwareVersion": "1.12",
        },
    ],
    "upgradeStatus": None,
    "currentFirmwareVersion": "4.4.2",
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Permet les intégrations custom automatiquement."""
    yield


@pytest.fixture
def mock_config_entry():
    return MockConfigEntry(
        domain=DOMAIN,
        title="Beem Energy (test@example.com)",
        data={"email": "test@example.com", "password": "ok"},
        unique_id="beem_123",
    )


def _make_client() -> MagicMock:
    client = MagicMock()
    client.user_id = "123"
    client.tokens = {
        "access_token": "fake_token",
        "user_id": "123",
        "rest_expires_at": 9999999999,
        "mqtt_client_id": "beemapp-123-1",
        "mqtt_token": None,
        "mqtt_token_expires_at": None,
    }
    client.mqtt_server = "mqtt.example.invalid"
    client.mqtt_port = 8084
    client.login = AsyncMock(
        return_value={"access_token": "fake_token", "user_id": "123"}
    )
    client.get_devices = AsyncMock(return_value={"batteries": [BATTERY]})
    client.ensure_access_token = AsyncMock(return_value="fake_token")
    client.get_snapshot = AsyncMock(side_effect=lambda **_: deepcopy(SNAPSHOT))
    client.get_mqtt_client_id = AsyncMock(return_value="beemapp-123-1")
    client.keep_alive = AsyncMock(return_value={})
    client.ensure_battery_streaming = AsyncMock(return_value={})
    client.stop_battery_streaming = AsyncMock(return_value=None)
    client.stop_energy_switch_streaming = AsyncMock(return_value=None)
    client.update_battery_control_parameters = AsyncMock(return_value={})
    client.set_battery_led_brightness = AsyncMock(return_value={})
    client.get_history = AsyncMock(return_value=[])
    client.get_battery_control_parameters = AsyncMock(
        side_effect=lambda _id: {
            **deepcopy(BATTERY["control_parameters"]),
            "isOverridden": False,
            "overriddenBy": None,
        }
    )
    client.set_battery_control_parameters = AsyncMock(return_value={})
    client.get_battery_firmwares = AsyncMock(return_value=deepcopy(FIRMWARES))

    session = MagicMock()
    session.connected = False
    session.topics = []
    session.stop = AsyncMock()
    session.poll_energy_switch = AsyncMock()

    def _mqtt_session(topics, callback, **kwargs):
        session.topics = list(topics)
        session.callback = callback
        session.kwargs = kwargs
        return session

    client.mqtt_session = MagicMock(side_effect=_mqtt_session)
    client.session = session
    return client


@pytest.fixture
def mock_client():
    """BeemClient simulé, utilisé par le setup et le config flow."""
    client = _make_client()
    with (
        patch("custom_components.beem_energy.BeemClient", return_value=client),
        patch(
            "custom_components.beem_energy.config_flow.BeemClient", return_value=client
        ),
    ):
        yield client


@pytest.fixture
async def setup_integration(hass: HomeAssistant, mock_config_entry, mock_client):
    """Met en place l'intégration Beem Energy et retourne l'entrée de config."""
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.LOADED
    return mock_config_entry
