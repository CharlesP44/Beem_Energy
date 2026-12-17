"""Respect des limites de l'API Beem (nouvel audit du 16/12/2026).

N1 : exports arrêtés sur HTTP 429. N2 : délai de nouvel essai après un 429.
N3 : flux fermés à l'arrêt de Home Assistant.
"""

from datetime import date
from unittest.mock import patch

import pytest
from beem_energy import BeemConnectionError, BeemRateLimitError
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import (
    HomeAssistantError,
    ServiceValidationError,
    Unauthorized,
)
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.setup import async_setup_component

from custom_components.beem_energy.const import DOMAIN

from .conftest import SERIAL
from .helpers import device_by_identifier

# retry_after sur UpdateFailed : absent de Home Assistant 2025.11.
SUPPORTS_RETRY_AFTER = hasattr(UpdateFailed("x"), "retry_after")

ROW = {
    "start": "2026-12-01T10:00:00Z",
    "end": None,
    "value": 500.0,
    "unit": "Wh",
    "device_id": 1,
}


async def _export(hass, start, end, service="export_to_csv", context=None):
    device = device_by_identifier(hass, SERIAL.lower())
    await hass.services.async_call(
        DOMAIN,
        service,
        {"device": device.id, "start_date": start, "end_date": end},
        blocking=True,
        context=context,
    )


# --- N1 : exports ----------------------------------------------------------------


async def test_export_stops_and_pauses_on_rate_limit(
    hass: HomeAssistant, setup_integration, mock_client
):
    assert await async_setup_component(hass, "persistent_notification", {})
    mock_client.get_history.side_effect = BeemRateLimitError("429", retry_after=60)
    with (
        patch("custom_components.beem_energy.services.export_csv.asyncio.sleep"),
        pytest.raises(HomeAssistantError, match="429"),
    ):
        await _export(hass, date(2026, 1, 1), date(2026, 3, 31))
    # Premier morceau refusé : rien d'autre n'est demandé.
    assert mock_client.get_history.await_count == 1
    assert setup_integration.runtime_data.coordinator.paused


async def test_export_skips_failed_chunks_and_requests_weekly_chunks(
    hass: HomeAssistant, setup_integration, mock_client
):
    assert await async_setup_component(hass, "persistent_notification", {})
    # 3 semaines × 5 historiques ; le premier morceau échoue (HTTP 503).
    mock_client.get_history.side_effect = [BeemConnectionError("503")] + [[ROW]] * 14
    with (
        patch("custom_components.beem_energy.services.export_csv.asyncio.sleep"),
        patch("custom_components.beem_energy.services.export_csv._write_csv_sync"),
    ):
        await _export(hass, date(2026, 12, 1), date(2026, 12, 21))
    assert mock_client.get_history.await_count == 15


@pytest.mark.parametrize(
    ("start", "end", "message"),
    [
        (date(2026, 12, 2), date(2026, 12, 1), "date de fin"),
        (date(2024, 12, 31), date(2026, 1, 1), "366 jours"),
    ],
)
async def test_export_rejects_bad_periods(
    hass: HomeAssistant, setup_integration, mock_client, start, end, message
):
    with pytest.raises(ServiceValidationError, match=message):
        await _export(hass, start, end)
    mock_client.get_history.assert_not_awaited()


async def test_export_refused_during_rate_limit_pause(
    hass: HomeAssistant, setup_integration, mock_client
):
    coordinator = setup_integration.runtime_data.coordinator
    coordinator.pause_after_rate_limit(BeemRateLimitError("429"))
    with pytest.raises(HomeAssistantError, match="429"):
        await _export(hass, date(2026, 12, 1), date(2026, 12, 1))
    mock_client.get_history.assert_not_awaited()


async def test_export_services_are_admin_only(
    hass: HomeAssistant, setup_integration, hass_read_only_user
):
    for service in ("export_to_csv", "export_for_import", "export_for_ha_import"):
        with pytest.raises(Unauthorized):
            await _export(
                hass,
                date(2026, 12, 1),
                date(2026, 12, 1),
                service=service,
                context=Context(user_id=hass_read_only_user.id),
            )


# --- N2 : délai de nouvel essai après un 429 --------------------------------------


async def test_rate_limit_sets_retry_after_on_update_failed(
    hass: HomeAssistant, setup_integration, mock_client
):
    coordinator = setup_integration.runtime_data.coordinator
    mock_client.get_snapshot.side_effect = BeemRateLimitError("429", retry_after=60)
    with pytest.raises(UpdateFailed) as err:
        await coordinator._async_update_data()
    if not SUPPORTS_RETRY_AFTER:
        # Home Assistant 2025.11 : pas de retry_after, mais pas d'erreur non plus.
        return
    # Pause d'au moins 15 min, transmise à Home Assistant.
    assert err.value.retry_after == pytest.approx(900, abs=5)

    # Pendant la pause : aucun appel, et le délai restant est transmis.
    mock_client.get_snapshot.reset_mock()
    with pytest.raises(UpdateFailed) as err:
        await coordinator._async_update_data()
    mock_client.get_snapshot.assert_not_awaited()
    assert 0 < err.value.retry_after <= 900


async def test_setup_rate_limit_in_first_refresh_notifies(
    hass: HomeAssistant, mock_config_entry, mock_client
):
    mock_client.get_snapshot.side_effect = BeemRateLimitError("429", retry_after=60)
    mock_config_entry.add_to_hass(hass)
    with patch(
        "custom_components.beem_energy.persistent_notification.async_create"
    ) as notify:
        await hass.config_entries.async_setup(mock_config_entry.entry_id)
        await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    notify.assert_called_once()
    assert "15 min" in notify.call_args.args[1]


# --- N3 : arrêt de Home Assistant -------------------------------------------------


async def test_streams_closed_when_home_assistant_stops(
    hass: HomeAssistant, setup_integration, mock_client
):
    runtime = setup_integration.runtime_data
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
    await hass.async_block_till_done()
    mock_client.stop_battery_streaming.assert_awaited()
    mock_client.stop_energy_switch_streaming.assert_awaited()
    mock_client.session.stop.assert_awaited()
    assert runtime.unloading and not runtime.unsubs


async def test_failed_platform_unload_keeps_streams_open(
    hass: HomeAssistant, setup_integration, mock_client
):
    from custom_components.beem_energy import async_unload_entry

    with patch.object(
        hass.config_entries, "async_unload_platforms", return_value=False
    ):
        assert not await async_unload_entry(hass, setup_integration)
    mock_client.stop_battery_streaming.assert_not_awaited()
    assert not setup_integration.runtime_data.unloading
