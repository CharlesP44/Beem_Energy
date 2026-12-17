"""Compte avec deux maisons : chaque batterie et chaque EnergySwitch est exposé."""

from copy import deepcopy

from homeassistant.core import HomeAssistant


from .conftest import SNAPSHOT, BATTERY
from .helpers import entity_id

SECOND_SERIAL = "BtOther456"
SECOND_ES = "F6E5D4C3B2A1"


def _two_houses() -> dict:
    snapshot = deepcopy(SNAPSHOT)
    second = {
        **deepcopy(BATTERY),
        "serialNumber": SECOND_SERIAL,
        "id": 43,
        "houseId": 2,
        "solarEquipments": [{"mpptId": "1", "peakPower": 3000}],
    }
    snapshot["batteries"].append({"serialNumber": SECOND_SERIAL, "id": 43})
    snapshot["batteries_by_serial"][SECOND_SERIAL.upper()] = second
    snapshot["energyswitches"].append({"serialNumber": SECOND_ES, "id": 8})
    return snapshot


async def test_two_houses(hass: HomeAssistant, mock_config_entry, mock_client):
    snapshot = _two_houses()
    mock_client.get_snapshot.side_effect = lambda **_: deepcopy(snapshot)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    for serial in ("bttest123", SECOND_SERIAL.lower()):
        entity_id(hass, "select", f"beem_{serial}_mode")
        entity_id(hass, "sensor", f"beem_{serial}_soc")
    entity_id(hass, "sensor", f"beem_solar_{SECOND_SERIAL.lower()}_1_peakpower")
    for es in ("a1b2c3d4e5f6", SECOND_ES.lower()):
        entity_id(hass, "sensor", f"beem_es_{es}_ch0_power")
        assert f"brain/{es}/events/rpc" in mock_client.session.topics
    assert f"battery/{SECOND_SERIAL}/sys/streaming" in mock_client.session.topics

    coordinator = mock_config_entry.runtime_data.coordinator
    assert coordinator.es_ids == [7, 8]
    await coordinator.async_keepalive_es()
    mock_client.keep_alive.assert_awaited_with(energy_switch_ids=[7, 8])
