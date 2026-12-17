"""Noms traduits, entity_id historiques, appareils et diagnostics (lot 5)."""

from copy import deepcopy

import pytest
from homeassistant.core import HomeAssistant

from custom_components.beem_energy.diagnostics import async_get_config_entry_diagnostics
from custom_components.beem_energy.entity import SUPPORTS_VIA_DEVICE_ID

from .conftest import BATTERY, SERIAL, SNAPSHOT
from .helpers import device_by_identifier, entity_id

UID = SERIAL.lower()
BOX_ID = "77"


def _full_snapshot() -> dict:
    snapshot = deepcopy(SNAPSHOT)
    battery = {
        **deepcopy(BATTERY),
        "lastKnownMeasureDate": "2026-12-14T17:10:14.000Z",
        "macAddress": "AA:BB:CC:DD:EE:FF",
        "address": "1 rue de la Paix",
        "solarEquipments": [
            {"mpptId": "1", "peakPower": 3000, "tilt": 30, "serialNumber": "S-1"}
        ],
    }
    snapshot["batteries_by_serial"][SERIAL.upper()] = battery
    snapshot["battery"] = battery
    snapshot["beemboxes_by_id"] = {
        BOX_ID: {"id": 77, "name": "Garage", "macAddress": "11:22:33:44:55:66"}
    }
    snapshot["beemboxes_summary_by_id"] = {
        BOX_ID: {
            "boxId": 77,
            "wattHour": 250,
            "totalDay": 1200,
            "totalMonth": 45000,
            "lastDbm": -61,
            "lastProduction": "2026-12-14T15:00:00Z",
        }
    }
    return snapshot


@pytest.fixture
async def full_setup(hass: HomeAssistant, mock_config_entry, mock_client):
    snapshot = _full_snapshot()
    mock_client.get_snapshot.side_effect = lambda **_: deepcopy(snapshot)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry


@pytest.mark.parametrize(
    ("unique_id", "expected_entity_id", "expected_name"),
    [
        (
            f"beem_{UID}_batterypower",
            f"sensor.batterie_beem_{UID}_batterypower",
            "Battery power",
        ),
        (
            f"beem_{UID}_batterypower_charging_kwh",
            f"sensor.batterie_beem_{UID}_batterypower_charging_kwh",
            "Energy charged",
        ),
        (
            f"beem_{UID}_solar_autoconsumption",
            f"sensor.batterie_beem_{UID}_autoconsumption",
            "Solar self-consumption",
        ),
        (
            f"beem_{UID}_mqtt_last_update",
            f"sensor.batterie_beem_{UID}_mqtt_last_update",
            "Last MQTT update",
        ),
        (
            "beem_es_a1b2c3d4e5f6_ch1_pf",
            "sensor.es_a1b2c3d4e5f6_ch_1_power_factor",
            "Channel 1 power factor",
        ),
        (
            f"beem_solar_{UID}_1_peakpower",
            f"sensor.beem_solar_equipment_{UID}_1_peakpower",
            "Peak power",
        ),
        (
            f"beembox_{BOX_ID}_today",
            "sensor.garage_production_aujourd_hui",
            "Production today",
        ),
    ],
)
async def test_entity_ids_kept_and_names_translated(
    hass: HomeAssistant, full_setup, unique_id, expected_entity_id, expected_name
):
    """Les noms sont traduits, les entity_id restent ceux des versions précédentes."""
    found = entity_id(hass, "sensor", unique_id)
    assert found == expected_entity_id
    friendly = hass.states.get(found).attributes["friendly_name"]
    assert friendly.endswith(expected_name)


async def test_solar_equipment_linked_to_battery(hass: HomeAssistant, full_setup):
    battery = device_by_identifier(hass, UID)
    solar = device_by_identifier(hass, f"solar_{UID}_1")
    assert solar.via_device_id == battery.id


def test_via_device_id_supported_on_recent_ha():
    from homeassistant.const import MAJOR_VERSION, MINOR_VERSION

    if (MAJOR_VERSION, MINOR_VERSION) >= (2026, 8):
        assert SUPPORTS_VIA_DEVICE_ID


def test_no_dict_style_device_info():
    """HA 2026.12 : DeviceInfo est une dataclass, l'usage façon dict est déprécié.

    Interdit ``device_info[...] = ...`` et le dépaquetage ``**`` d'un DeviceInfo
    (cassés en HA 2027.12). Les dict ordinaires (``battery_device_fields``) restent
    autorisés.
    """
    import ast
    from pathlib import Path

    import custom_components.beem_energy as pkg

    offenders = []
    for path in Path(pkg.__file__).parent.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Subscript) and "device_info" in ast.unparse(
                node.value
            ):
                offenders.append(f"{path.name}:{node.lineno} {ast.unparse(node)}")
            if isinstance(node, ast.Call):
                for kw in node.keywords:
                    if (
                        kw.arg is None
                        and isinstance(kw.value, ast.Call)
                        and ast.unparse(kw.value.func).endswith("device_info")
                    ):
                        offenders.append(
                            f"{path.name}:{node.lineno} **{ast.unparse(kw.value)}"
                        )
    assert not offenders, offenders


async def test_timestamps(hass: HomeAssistant, full_setup, mock_client):
    measure = hass.states.get(
        entity_id(hass, "sensor", f"beem_{UID}_lastknownmeasuredate")
    )
    assert measure.state == "2026-12-14T17:10:14+00:00"
    assert measure.attributes["device_class"] == "timestamp"

    last_update = entity_id(hass, "sensor", f"beem_{UID}_mqtt_last_update")
    assert hass.states.get(last_update).state == "unknown"
    mock_client.session.callback(
        f"battery/{SERIAL}/sys/streaming", {"soc": 50, "date": "2026-12-15T07:00:00Z"}
    )
    await hass.async_block_till_done()
    state = hass.states.get(last_update)
    assert state.state == "2026-12-15T07:00:00+00:00"
    assert state.attributes["device_class"] == "timestamp"


async def test_beembox_sensors(hass: HomeAssistant, full_setup):
    power = hass.states.get(entity_id(hass, "sensor", f"beembox_{BOX_ID}_power"))
    assert float(power.state) == 250
    last = hass.states.get(
        entity_id(hass, "sensor", f"beembox_{BOX_ID}_last_production")
    )
    assert last.state == "2026-12-14T15:00:00+00:00"
    wifi = hass.states.get(entity_id(hass, "sensor", f"beembox_{BOX_ID}_wifi"))
    assert float(wifi.state) == -61


async def test_diagnostics_allowlist(hass: HomeAssistant, full_setup):
    diag = await async_get_config_entry_diagnostics(hass, full_setup)
    battery = diag["batteries"]["device_1"]
    assert battery["soc"] == 88
    assert battery["control_parameters"]["minSoc"] == 15
    assert battery["solar_equipments"] == [
        {"mpptId": "1", "peakPower": 3000, "tilt": 30}
    ]
    # Les clés non listées n'apparaissent que par leur nom.
    assert "macAddress" in battery["received_keys"]
    text = str(diag)
    for secret in ("AA:BB:CC:DD:EE:FF", "1 rue de la Paix", "11:22:33:44:55:66", "S-1"):
        assert secret not in text
    assert SERIAL.lower() not in text.lower()
    assert diag["beemboxes"][BOX_ID]["summary"]["wattHour"] == 250
