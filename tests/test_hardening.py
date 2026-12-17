"""Correctifs Beem_Energy #90 (429 / 5xx) et #98 (import, diagnostics)."""

from unittest.mock import patch

import pytest
from beem_energy import BeemConnectionError, BeemRateLimitError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ServiceValidationError, Unauthorized

from custom_components.beem_energy.const import DOMAIN
from custom_components.beem_energy.diagnostics import (
    SerialMasker,
    async_get_config_entry_diagnostics,
)
from custom_components.beem_energy.services.import_statistic import (
    resolve_import_path,
)

from .conftest import ES_SERIAL, SERIAL

COORD_TIME = "custom_components.beem_energy.coordinator.time.time"


# --- #90 : 429 sur les keep-alive, backoff sur les 5xx -------------------------


async def test_keepalive_rate_limit_pauses_keepalives(
    hass: HomeAssistant, setup_integration, mock_client
):
    coordinator = setup_integration.runtime_data.coordinator
    mock_client.keep_alive.side_effect = BeemRateLimitError("429", retry_after=60)
    await coordinator.async_keepalive()
    assert coordinator.paused

    mock_client.keep_alive.reset_mock()
    await coordinator.async_keepalive()
    await coordinator.async_keepalive_es()
    assert await coordinator.async_ensure_streaming(SERIAL) is False
    mock_client.keep_alive.assert_not_awaited()


async def test_energy_switch_keepalive_rate_limit_pauses(
    hass: HomeAssistant, setup_integration, mock_client
):
    coordinator = setup_integration.runtime_data.coordinator
    coordinator.es_ids = [7]
    mock_client.keep_alive.side_effect = BeemRateLimitError("429")
    await coordinator.async_keepalive_es()
    assert coordinator.paused


async def test_streaming_errors_back_off_exponentially(
    hass: HomeAssistant, setup_integration, mock_client
):
    coordinator = setup_integration.runtime_data.coordinator
    stream = mock_client.ensure_battery_streaming
    stream.reset_mock()
    stream.side_effect = BeemConnectionError("HTTP 503")
    now = 1_000_000.0

    with patch(COORD_TIME, side_effect=lambda: now):
        assert await coordinator.async_ensure_streaming(SERIAL) is False  # échec 1
        assert stream.await_count == 1
        now += 4  # attente de 5 s : pas de nouvel appel
        assert await coordinator.async_ensure_streaming(SERIAL) is False
        assert stream.await_count == 1
        now += 2
        await coordinator.async_ensure_streaming(SERIAL)  # échec 2 -> 10 s
        assert stream.await_count == 2
        now += 9
        await coordinator.async_ensure_streaming(SERIAL)
        assert stream.await_count == 2
        now += 2
        stream.side_effect = None
        assert await coordinator.async_ensure_streaming(SERIAL) is True
        assert stream.await_count == 3
        # Succès : le compteur repart de zéro, mais pas de nouvelle relance
        # avant 120 s même si les mesures restent figées.
        assert await coordinator.async_ensure_streaming(SERIAL) is False
        assert stream.await_count == 3
        now += 121
        assert await coordinator.async_ensure_streaming(SERIAL) is True
        assert stream.await_count == 4
        assert not coordinator.paused


async def test_streaming_backoff_is_capped(
    hass: HomeAssistant, setup_integration, mock_client
):
    coordinator = setup_integration.runtime_data.coordinator
    mock_client.ensure_battery_streaming.side_effect = BeemConnectionError("500")
    now = 0.0
    with patch(COORD_TIME, side_effect=lambda: now):
        for _ in range(12):
            await coordinator.async_ensure_streaming(SERIAL)
            now += 1000
        failures, retry_at = coordinator._stream_backoff[SERIAL.upper()]
    assert failures == 12
    assert retry_at - (now - 1000) == 300


async def test_rest_poll_skipped_during_rate_limit_pause(
    hass: HomeAssistant, setup_integration, mock_client
):
    coordinator = setup_integration.runtime_data.coordinator
    mock_client.keep_alive.side_effect = BeemRateLimitError("429")
    await coordinator.async_keepalive()
    assert coordinator.paused

    mock_client.get_snapshot.reset_mock()
    await coordinator.async_refresh()
    mock_client.get_snapshot.assert_not_awaited()
    assert not coordinator.last_update_success


async def test_battery_keepalive_only_extends_the_stream(
    hass: HomeAssistant, setup_integration, mock_client
):
    coordinator = setup_integration.runtime_data.coordinator
    mock_client.keep_alive.reset_mock()
    await coordinator.async_keepalive()
    args, kwargs = mock_client.keep_alive.await_args
    assert kwargs == {"fetch_live_data": False}


# --- #98 : import restreint et réservé aux administrateurs ----------------------


@pytest.mark.parametrize(
    "filename",
    [
        "../etc/passwd.csv",
        "beem_exports/../../x.csv",
        "/etc/passwd",
        "/config/x.csv",
        "secrets.yaml",
        ".storage/core.config_entries",
        "",
    ],
)
def test_import_path_rejects_escapes(tmp_path, filename):
    with pytest.raises(ServiceValidationError):
        resolve_import_path(str(tmp_path), filename)


def test_import_path_rejects_symlink_out_of_config(tmp_path):
    outside = tmp_path / "outside.csv"
    outside.write_text("x")
    config = tmp_path / "config"
    config.mkdir()
    (config / "link.csv").symlink_to(outside)
    with pytest.raises(ServiceValidationError):
        resolve_import_path(str(config), "link.csv")


def test_import_path_accepts_csv_in_config(tmp_path):
    path = resolve_import_path(str(tmp_path), "beem_exports/a.csv")
    assert path == tmp_path.resolve() / "beem_exports" / "a.csv"


async def test_import_service_rejects_traversal(hass: HomeAssistant, setup_integration):
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            DOMAIN,
            "import_statistic",
            {"filename": "../../etc/passwd"},
            blocking=True,
        )


async def test_import_services_are_admin_only(
    hass: HomeAssistant, setup_integration, hass_read_only_user
):
    from homeassistant.core import Context

    for service, data in (
        ("import_statistic", {"filename": "beem_exports/a.csv"}),
        ("import_ha_statistics_files", {}),
    ):
        with pytest.raises(Unauthorized):
            await hass.services.async_call(
                DOMAIN,
                service,
                data,
                blocking=True,
                context=Context(user_id=hass_read_only_user.id),
            )


# --- #98 : numéros de série masqués dans les diagnostics ------------------------


async def test_diagnostics_hide_serial_numbers(hass: HomeAssistant, setup_integration):
    runtime = setup_integration.runtime_data
    runtime.mqtt_session.topics = [
        f"battery/{SERIAL}/sys/streaming",
        f"brain/{ES_SERIAL}/sys/streaming",
    ]
    runtime.brain_state[ES_SERIAL.lower()] = True

    diag = await async_get_config_entry_diagnostics(hass, setup_integration)
    text = str(diag).lower()
    assert SERIAL.lower() not in text
    assert ES_SERIAL.lower() not in text
    assert list(diag["batteries"]) == ["device_1"]
    assert diag["rest_status"]["main_battery_serial"] == "device_1"
    assert diag["mqtt"]["topics"] == [
        "battery/device_1/sys/streaming",
        "brain/device_2/sys/streaming",
    ]
    assert diag["rest_status"]["energyswitch_serials"] == ["device_2"]
    assert diag["mqtt"]["energyswitch_online"] == {"device_2": True}


def test_serial_masker_keeps_other_values():
    masker = SerialMasker(["AB12", "ab12", None, "", "XY9"])
    assert masker.mask({"AB12": [1, "x/ab12/y", "XY9"], "n": 3}) == {
        "device_1": [1, "x/device_1/y", "device_2"],
        "n": 3,
    }
