import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from beem_energy import BeemAuthError, BeemConnectionError, BeemRateLimitError

from custom_components.beem_energy.const import DOMAIN


async def test_config_flow_success(hass: HomeAssistant, mock_client):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "user"

    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"email": "test@example.com", "password": "ok"}
    )
    await hass.async_block_till_done()

    assert result2["type"] == FlowResultType.CREATE_ENTRY
    assert result2["title"] == "Beem Energy (test@example.com)"
    data = result2["data"]
    assert data["email"] == "test@example.com"
    assert data["password"] == "ok"
    # Les tokens du login sont conservés : pas de second login au démarrage.
    assert data["access_token"] == "fake_token"
    assert data["client_id"] == "beemapp-123-1"


@pytest.mark.parametrize(
    ("side_effect", "error_base"),
    [
        (BeemAuthError("bad"), "invalid_auth"),
        (BeemConnectionError("down"), "cannot_connect"),
        (BeemRateLimitError("429"), "rate_limited"),
        (Exception("boom"), "unknown"),
    ],
)
async def test_config_flow_failures(
    hass: HomeAssistant, mock_client, side_effect, error_base
):
    mock_client.login.side_effect = side_effect
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"email": "fail@example.com", "password": "bad"}
    )
    assert result2["type"] == FlowResultType.FORM
    assert result2["errors"]["base"] == error_base


async def test_config_flow_no_devices(hass: HomeAssistant, mock_client):
    mock_client.get_devices.return_value = {}
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"email": "test@example.com", "password": "ok"}
    )
    assert result2["errors"]["base"] == "no_devices_found"


def _reauth_entry():
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    return MockConfigEntry(
        domain=DOMAIN,
        title="Beem Energy (test@example.com)",
        data={
            "email": "test@example.com",
            "password": "old",
            "access_token": "expired",
            "mqtt_token": "old_mqtt",
        },
        unique_id="beem_123",
    )


async def test_reauth_updates_password_and_tokens(hass: HomeAssistant, mock_client):
    entry = _reauth_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["description_placeholders"]["email"] == "test@example.com"

    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"password": "new"}
    )
    await hass.async_block_till_done()

    assert result2["type"] == FlowResultType.ABORT
    assert result2["reason"] == "reauth_successful"
    assert entry.data["password"] == "new"
    assert entry.data["email"] == "test@example.com"
    assert entry.data["access_token"] == "fake_token"
    # L'ancien token MQTT n'est pas conservé avec les nouveaux identifiants.
    assert "mqtt_token" not in entry.data


async def test_reauth_wrong_password_shows_error(hass: HomeAssistant, mock_client):
    entry = _reauth_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    mock_client.login.side_effect = BeemAuthError("bad")
    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"password": "still_wrong"}
    )
    assert result2["type"] == FlowResultType.FORM
    assert result2["errors"] == {"base": "invalid_auth"}
    assert entry.data["password"] == "old"


async def test_reauth_other_account_aborts(hass: HomeAssistant, mock_client):
    entry = _reauth_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reauth_flow(hass)
    mock_client.login.return_value = {"access_token": "t", "user_id": "999"}
    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input={"password": "new"}
    )
    assert result2["type"] == FlowResultType.ABORT
    assert result2["reason"] == "wrong_account"
    assert entry.data["password"] == "old"


async def test_reconfigure_updates_email_and_title(hass: HomeAssistant, mock_client):
    entry = _reauth_entry()
    entry.add_to_hass(hass)
    result = await entry.start_reconfigure_flow(hass)
    assert result["type"] == FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    result2 = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        user_input={"email": " nouveau@example.com ", "password": "new"},
    )
    await hass.async_block_till_done()

    assert result2["type"] == FlowResultType.ABORT
    assert result2["reason"] == "reconfigure_successful"
    assert entry.data["email"] == "nouveau@example.com"
    assert entry.data["password"] == "new"
    assert entry.title == "Beem Energy (nouveau@example.com)"
