"""Capteurs kWh internes (BeemEnergySensor) : pas d'énergie fantôme après une coupure."""

from datetime import datetime, timedelta, timezone

from homeassistant.core import HomeAssistant

from custom_components.beem_energy.sensor import BeemEnergySensor

POWER = "sensor.fake_battery_charging"


def _sensor(hass: HomeAssistant) -> BeemEnergySensor:
    sensor = BeemEnergySensor("x", "batteryPower", "charging", "charging_kwh")
    sensor.hass = hass
    sensor._power_entity_id = POWER
    sensor.async_write_ha_state = lambda: None
    return sensor


async def test_normal_interval_is_integrated(hass: HomeAssistant):
    sensor = _sensor(hass)
    sensor._last_updated = datetime.now(timezone.utc) - timedelta(seconds=60)
    hass.states.async_set(POWER, "3600")
    await sensor._handle_update(None)
    # 3 600 W pendant 60 s = 0,06 kWh.
    assert abs(sensor.native_value - 0.06) < 0.001


async def test_long_gap_is_not_integrated(hass: HomeAssistant):
    """5 h sans mise à jour à 2 kW : ne doit pas ajouter 10 kWh."""
    sensor = _sensor(hass)
    sensor._last_updated = datetime.now(timezone.utc) - timedelta(hours=5)
    hass.states.async_set(POWER, "2000")
    await sensor._handle_update(None)
    assert sensor.native_value == 0


async def test_unavailable_power_moves_clock_forward(hass: HomeAssistant):
    """Une puissance indisponible fait avancer l'horodatage : la coupure n'est pas intégrée."""
    sensor = _sensor(hass)
    sensor._last_updated = datetime.now(timezone.utc) - timedelta(hours=5)
    hass.states.async_set(POWER, "unavailable")
    await sensor._handle_update(None)
    assert datetime.now(timezone.utc) - sensor._last_updated < timedelta(seconds=5)

    hass.states.async_set(POWER, "2000")
    sensor._last_updated -= timedelta(seconds=60)
    await sensor._handle_update(None)
    # Seule la dernière minute compte : 2 000 W × 60 s ≈ 0,033 kWh.
    assert abs(sensor.native_value - 0.033) < 0.002
