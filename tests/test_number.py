from homeassistant.const import PERCENTAGE
from homeassistant.core import HomeAssistant

from .conftest import SERIAL
from .helpers import entity_id

UID = SERIAL.lower()


async def test_numbers_state_and_actions(
    hass: HomeAssistant, setup_integration, mock_client
):
    min_soc = entity_id(hass, "number", f"beem_{UID}_min_soc")
    max_soc = entity_id(hass, "number", f"beem_{UID}_max_soc")

    state = hass.states.get(min_soc)
    assert float(state.state) == 15
    assert state.attributes["unit_of_measurement"] == PERCENTAGE
    assert float(hass.states.get(max_soc).state) == 95

    await hass.services.async_call(
        "number", "set_value", {"entity_id": min_soc, "value": 20}, blocking=True
    )
    mock_client.update_battery_control_parameters.assert_awaited_once_with(
        42, minSoc=20
    )
