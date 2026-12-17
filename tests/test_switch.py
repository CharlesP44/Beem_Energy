from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant

from .conftest import SERIAL
from .helpers import entity_id

UID = SERIAL.lower()


async def test_switches_state_and_actions(
    hass: HomeAssistant, setup_integration, mock_client
):
    charge = entity_id(hass, "switch", f"beem_{UID}_allow_charge_from_grid")
    prevent = entity_id(hass, "switch", f"beem_{UID}_prevent_discharge")

    assert hass.states.get(charge).state == STATE_OFF
    assert hass.states.get(prevent).state == STATE_ON

    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": charge}, blocking=True
    )
    mock_client.update_battery_control_parameters.assert_awaited_once_with(
        42, allowChargeFromGrid=True
    )

    mock_client.update_battery_control_parameters.reset_mock()
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": prevent}, blocking=True
    )
    mock_client.update_battery_control_parameters.assert_awaited_once_with(
        42, preventDischarge=False
    )
