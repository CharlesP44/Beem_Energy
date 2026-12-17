from datetime import date
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component

from custom_components.beem_energy.const import DOMAIN

from .conftest import SERIAL
from .helpers import device_by_identifier


async def test_export_csv_uses_get_history(
    hass: HomeAssistant, setup_integration, mock_client
):
    assert await async_setup_component(hass, "persistent_notification", {})
    mock_client.get_history.return_value = [
        {
            "start": "2026-12-01T10:00:00Z",
            "end": None,
            "value": 500.0,
            "unit": "Wh",
            "device_id": 1,
        }
    ]
    device = device_by_identifier(hass, SERIAL.lower())
    assert device is not None
    with patch(
        "custom_components.beem_energy.services.export_csv._write_csv_sync"
    ) as write_csv:
        await hass.services.async_call(
            DOMAIN,
            "export_to_csv",
            {
                "device": device.id,
                "start_date": date(2026, 12, 1),
                "end_date": date(2026, 12, 2),
            },
            blocking=True,
        )
        await hass.async_block_till_done()

    kinds = [c.args[0] for c in mock_client.get_history.await_args_list]
    assert kinds == [
        "production",
        "house_active",
        "house_returned",
        "battery_charged",
        "battery_discharged",
    ]
    assert mock_client.get_history.await_args_list[3].kwargs["battery_id"] == 42
    # Un morceau de 7 jours par appel : l'intégration gère elle-même les 429.
    assert mock_client.get_history.await_args_list[0].kwargs["chunk_delay"] == 0
    path = write_csv.call_args_list[0].args[0]
    # Hors de www/ (servi sans authentification) et sans l'e-mail du compte.
    assert path.startswith(hass.config.path("beem_exports") + "/")
    assert "www" not in path
    assert "example.com" not in path
    rows = write_csv.call_args_list[0].args[1]
    assert rows[0]["value_Wh"] == 500.0
    assert rows[0]["startDate_utc"].startswith("2026-12-01T10:00:00")


async def test_export_for_import_uses_valid_statistic_id(
    hass: HomeAssistant, setup_integration, mock_client
):
    from homeassistant.components.recorder.statistics import valid_statistic_id

    assert await async_setup_component(hass, "persistent_notification", {})
    mock_client.get_history.return_value = [
        {
            "start": "2026-12-01T10:00:00Z",
            "end": None,
            "value": 500.0,
            "unit": "Wh",
            "device_id": 1,
        }
    ]
    device = device_by_identifier(hass, SERIAL.lower())
    with patch(
        "custom_components.beem_energy.services.export_csv._write_csv_sync"
    ) as write_csv:
        await hass.services.async_call(
            DOMAIN,
            "export_for_import",
            {
                "device": device.id,
                "start_date": date(2026, 12, 1),
                "end_date": date(2026, 12, 1),
            },
            blocking=True,
        )
    for call in write_csv.call_args_list:
        path, rows = call.args[0], call.args[1]
        assert "www" not in path and "example.com" not in path
        assert valid_statistic_id(rows[0]["statistic_id"]), rows[0]["statistic_id"]
