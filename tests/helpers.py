from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.beem_energy.const import DOMAIN


def entity_id(hass: HomeAssistant, platform: str, unique_id: str) -> str:
    """entity_id d'une entité à partir de son unique_id (stable)."""
    found = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    assert found, f"{platform} {unique_id} introuvable"
    return found


def device_by_identifier(hass: HomeAssistant, identifier: str):
    """Appareil Beem par identifiant.

    N'utilise pas device_registry.async_get_device, refusé depuis
    Home Assistant 2026.10 (identifiants non uniques entre entrées).
    """
    from homeassistant.helpers import device_registry as dr

    registry = dr.async_get(hass)
    for entry in hass.config_entries.async_entries(DOMAIN):
        for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
            if (DOMAIN, identifier) in device.identifiers:
                return device
    return None
