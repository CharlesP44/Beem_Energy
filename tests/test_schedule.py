"""Plannings de la batterie : service set_schedule et capteurs."""

import pytest
from beem_energy import BeemAPIError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.beem_energy.const import DOMAIN
from custom_components.beem_energy.schedules import (
    Period,
    check_conflicts,
    parse_periods,
)

from .conftest import ES_SERIAL, SERIAL
from .helpers import device_by_identifier, entity_id

UID = SERIAL.lower()
CHARGE = "chargeFromGridSchedules"
BLOCK = "preventDischargeSchedules"


# --- Contrôles locaux ---------------------------------------------------


def test_touching_periods_are_accepted():
    # Accepté par Beem (capture de l'app) : 00:20–00:30 puis 00:30–06:05.
    check_conflicts(CHARGE, [Period("00:30", "06:05")], [Period("00:20", "00:30")])


def test_overlap_with_the_other_schedule_is_refused():
    # Refusé par Beem (capture de l'app) : charge 00:20–00:25, blocage 00:20–00:30.
    with pytest.raises(ServiceValidationError, match="blocage de décharge 00:20–00:30"):
        check_conflicts(CHARGE, [Period("00:20", "00:25")], [Period("00:20", "00:30")])


def test_overlap_inside_a_schedule_is_refused():
    with pytest.raises(ServiceValidationError, match="se chevauchent"):
        check_conflicts(BLOCK, [Period("10:00", "12:00"), Period("11:00", "13:00")], [])


def test_midnight():
    # stop 00:00 = minuit : 23:05–00:00 ne touche pas 00:05–00:10.
    check_conflicts(CHARGE, [Period("00:05", "00:10"), Period("23:05", "00:00")], [])
    # 22:00–02:00 passe minuit et chevauche 01:00–03:00.
    with pytest.raises(ServiceValidationError):
        check_conflicts(CHARGE, [Period("22:00", "02:00")], [Period("01:00", "03:00")])
    check_conflicts(CHARGE, [Period("22:00", "02:00")], [Period("02:00", "03:00")])


def test_parse_periods():
    assert parse_periods([{"start": "6:05", "stop": "07:30:00"}]) == [
        Period("06:05", "07:30")
    ]
    assert parse_periods([]) == []
    for bad in ({"start": "25:00", "stop": "01:00"}, {"start": "01:00"}, "x"):
        with pytest.raises(ServiceValidationError):
            parse_periods([bad])
    with pytest.raises(ServiceValidationError, match="vide"):
        parse_periods([{"start": "01:00", "stop": "01:00"}])


# --- Capteurs -----------------------------------------------------------


async def test_schedule_sensors(hass: HomeAssistant, setup_integration):
    charge = hass.states.get(
        entity_id(hass, "sensor", f"beem_{UID}_charge_from_grid_schedule")
    )
    assert charge.state == "1"
    assert charge.attributes["periods"] == ["00:30–06:05"]
    assert charge.attributes["enabled"] is False
    block = hass.states.get(
        entity_id(hass, "sensor", f"beem_{UID}_prevent_discharge_schedule")
    )
    assert block.attributes["periods"] == ["14:20–16:20"]
    assert block.attributes["enabled"] is True


# --- Service ------------------------------------------------------------


async def _call(hass, periods, kind="charge_from_grid", device=None):
    device = device or device_by_identifier(hass, UID)
    await hass.services.async_call(
        DOMAIN,
        "set_schedule",
        {"device": device.id, "type": kind, "periods": periods},
        blocking=True,
    )


async def test_set_schedule_replaces_only_that_schedule(
    hass: HomeAssistant, setup_integration, mock_client
):
    await _call(
        hass, [{"start": "02:00", "stop": "06:00"}, {"start": "23:00", "stop": "00:00"}]
    )
    battery_id, body = mock_client.set_battery_control_parameters.await_args.args
    assert battery_id == 42
    assert body[CHARGE] == [
        {"start": "02:00", "stop": "06:00"},
        {"start": "23:00", "stop": "00:00"},
    ]
    assert body[BLOCK] == [{"start": "14:20", "stop": "16:20"}]
    assert body["minSoc"] == 15
    assert "isOverridden" not in body and "overriddenBy" not in body


async def test_empty_list_clears_the_schedule(
    hass: HomeAssistant, setup_integration, mock_client
):
    await _call(hass, [], kind="prevent_discharge")
    body = mock_client.set_battery_control_parameters.await_args.args[1]
    assert body[BLOCK] == []
    assert body[CHARGE] == [{"start": "00:30", "stop": "06:05"}]


async def test_conflict_is_refused_without_writing(
    hass: HomeAssistant, setup_integration, mock_client
):
    with pytest.raises(ServiceValidationError, match="14:20–16:20"):
        await _call(hass, [{"start": "15:00", "stop": "17:00"}])
    mock_client.set_battery_control_parameters.assert_not_called()


async def test_beem_refusal_is_readable(
    hass: HomeAssistant, setup_integration, mock_client
):
    mock_client.set_battery_control_parameters.side_effect = BeemAPIError(
        "Beem API request failed (HTTP 400): ...",
        status=400,
        api_message="Certaines périodes se chevauchent : détail",
    )
    with pytest.raises(HomeAssistantError, match="Certaines périodes se chevauchent"):
        await _call(hass, [{"start": "02:00", "stop": "03:00"}])


async def test_device_must_be_a_battery(
    hass: HomeAssistant, setup_integration, mock_client
):
    es_device = device_by_identifier(hass, f"energyswitch_{ES_SERIAL.lower()}")
    with pytest.raises(ServiceValidationError, match="pas une batterie"):
        await _call(hass, [], device=es_device)
