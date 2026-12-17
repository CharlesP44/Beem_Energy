import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from beem_energy import BeemDeviceTimeoutError

from .conftest import SERIAL
from .helpers import entity_id

UID = SERIAL.lower()


async def test_selects_state_and_actions(
    hass: HomeAssistant, setup_integration, mock_client
):
    mode = entity_id(hass, "select", f"beem_{UID}_mode")
    power = entity_id(hass, "select", f"beem_{UID}_charge_power")

    assert hass.states.get(mode).state == "advanced"
    assert hass.states.get(power).state == "1000"

    await hass.services.async_call(
        "select", "select_option", {"entity_id": mode, "option": "auto"}, blocking=True
    )
    mock_client.update_battery_control_parameters.assert_awaited_once_with(
        42, mode="auto"
    )

    mock_client.update_battery_control_parameters.reset_mock()
    await hass.services.async_call(
        "select", "select_option", {"entity_id": power, "option": "2500"}, blocking=True
    )
    mock_client.update_battery_control_parameters.assert_awaited_once_with(
        42, chargeFromGridMaxPower=2500
    )


async def test_select_device_timeout_is_reported(
    hass: HomeAssistant, setup_integration, mock_client
):
    """Un HTTP 424 (batterie injoignable) remonte une erreur lisible."""
    mode = entity_id(hass, "select", f"beem_{UID}_mode")
    mock_client.update_battery_control_parameters.side_effect = BeemDeviceTimeoutError(
        "424"
    )
    with pytest.raises(HomeAssistantError, match="pas répondu"):
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": mode, "option": "pause"},
            blocking=True,
        )
