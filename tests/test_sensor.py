from homeassistant.const import PERCENTAGE, UnitOfPower
from homeassistant.core import HomeAssistant


from .conftest import ES_SERIAL, SERIAL
from .helpers import entity_id

UID = SERIAL.lower()
ES_UID = ES_SERIAL.lower()


async def test_battery_sensors_rest_state(hass: HomeAssistant, setup_integration):
    soc = hass.states.get(entity_id(hass, "sensor", f"beem_{UID}_soc"))
    assert float(soc.state) == 88
    assert soc.attributes["unit_of_measurement"] == PERCENTAGE

    solar = hass.states.get(entity_id(hass, "sensor", f"beem_{UID}_solarpower"))
    assert float(solar.state) == 1200
    assert solar.attributes["unit_of_measurement"] == UnitOfPower.WATT


async def test_rest_values_follow_coordinator_refresh(
    hass: HomeAssistant, setup_integration, mock_client
):
    """Les valeurs REST suivent les rafraîchissements du coordinator."""
    coordinator = setup_integration.runtime_data.coordinator
    snapshot = await mock_client.get_snapshot()
    snapshot["batteries_by_serial"][SERIAL.upper()]["numberOfCycles"] = 321
    mock_client.get_snapshot.side_effect = None
    mock_client.get_snapshot.return_value = snapshot
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    sensor = entity_id(hass, "sensor", f"beem_{UID}_numberofcycles")
    # Le capteur relit coordinator.data, sans garder le dict du démarrage.
    ent = hass.data["entity_components"]["sensor"].get_entity(sensor)
    assert ent.native_value == 321


async def test_battery_mqtt_message_updates_sensor(
    hass: HomeAssistant, setup_integration, mock_client
):
    callback = mock_client.session.callback
    callback(
        f"battery/{SERIAL}/sys/streaming",
        {"soc": 55, "solar_power": 900, "date": "2026-12-14T10:00:00Z"},
    )
    await hass.async_block_till_done()
    soc = hass.states.get(entity_id(hass, "sensor", f"beem_{UID}_soc"))
    assert float(soc.state) == 55


async def test_energy_switch_minute_record_keeps_meter_total(
    hass: HomeAssistant, setup_integration, mock_client
):
    """Les lignes EM1Data (énergie de la minute) n'écrasent pas le compteur total."""
    callback = mock_client.session.callback
    topic = f"brain/{ES_UID}/events/rpc"
    callback(
        topic,
        {
            "method": "NotifyStatus",
            "params": {
                "ts": 1765706400,
                "em1:0": {"act_power": 1234.5, "voltage": 231.2},
                "em1data:0": {
                    "total_act_energy": 100000.0,
                    "total_act_ret_energy": 2000.0,
                },
            },
        },
    )
    callback(
        topic,
        {
            "method": "NotifyEvent",
            "params": {
                "ts": 1765706460,
                "events": [
                    {
                        "component": "em1data:0",
                        "event": "data",
                        "data": {
                            "ts": 1765706400,
                            "period": 60,
                            "values": [[20.5, 0.0]],
                        },
                    }
                ],
            },
        },
    )
    await hass.async_block_till_done()

    power = entity_id(hass, "sensor", f"beem_es_{ES_UID}_ch0_power")
    total = entity_id(hass, "sensor", f"beem_es_{ES_UID}_ch0_energy_active_total")
    assert float(hass.states.get(power).state) == 1234.5
    assert float(hass.states.get(total).state) == 100000.0
