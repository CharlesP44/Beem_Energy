from homeassistant.core import HomeAssistant

from custom_components.beem_energy.diagnostics import async_get_config_entry_diagnostics


async def test_diagnostics_redacts_secrets(hass: HomeAssistant, setup_integration):
    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    info = diag["entry_info"]
    assert info["email"] == "**REDACTED**"
    assert info["user_id"] == "**REDACTED**"
    assert info["client_id"] == "**REDACTED**"
    assert "test@example.com" not in str(diag)
    assert diag["mqtt"]["status"] == "disconnected"
