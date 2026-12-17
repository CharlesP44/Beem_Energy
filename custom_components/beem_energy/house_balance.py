# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Sources de production ajoutées au bilan « consommation de la maison ».

La batterie ne mesure que son propre PV. Des panneaux Plug & Play (BeemOn ou
autre marque) branchés côté maison produisent une puissance que la batterie ne
voit pas : sans elle, le bilan tombe à 0 W quand la batterie se charge avec ce
surplus. Ce module fournit :

- la puissance des BeemOn, déduite de la variation de leur production du jour ;
- la puissance de capteurs Home Assistant choisis dans les options ;
- la batterie à laquelle rattacher chaque source (une seule, pour ne pas
  compter deux fois une production quand le compte a plusieurs batteries).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from beem_energy import parse_datetime
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util.unit_conversion import PowerConverter

from .buffers import serial_for_uid, to_float

# Sans nouvelle production depuis ce délai (nuit, BeemOn hors ligne), la
# puissance d'une BeemOn compte pour 0. L'API la publie avec 1 à 2 min de retard.
BOX_STALE_AFTER = timedelta(minutes=15)
# Au-delà de cet écart entre deux relevés, la variation de production du jour
# n'est plus représentative de la puissance actuelle.
BOX_MAX_SAMPLE_GAP = timedelta(minutes=30)


@dataclass
class _BoxSample:
    produced_at: datetime
    total_day: float
    power: float


class BeemBoxPowerTracker:
    """Puissance des BeemOn, mise à jour à chaque rafraîchissement REST.

    La puissance vient de la variation de ``totalDay`` (Wh) entre deux valeurs
    de ``lastProduction``. ``wattHour`` ne sert qu'en secours (premier relevé,
    remise à zéro de minuit) : dans les relevés réels, il vaut environ la
    moitié de la puissance qui équilibre le bilan.
    """

    def __init__(self) -> None:
        self._samples: dict[str, _BoxSample] = {}

    def update(self, summaries: dict[str, dict[str, Any]]) -> None:
        for box_id, summary in (summaries or {}).items():
            self._update_box(str(box_id), summary or {})

    def _update_box(self, box_id: str, summary: dict[str, Any]) -> None:
        produced_at = parse_datetime(summary.get("lastProduction"))
        total_day = to_float(summary.get("totalDay"))
        fallback = max(to_float(summary.get("wattHour")) or 0.0, 0.0)
        if produced_at is None or total_day is None:
            self._samples.pop(box_id, None)
            return

        previous = self._samples.get(box_id)
        if previous is not None and produced_at == previous.produced_at:
            return  # Pas de nouveau relevé : la puissance précédente reste.

        power = fallback
        if previous is not None and produced_at > previous.produced_at:
            elapsed = produced_at - previous.produced_at
            produced = total_day - previous.total_day
            # Production du jour en baisse : nouvelle journée, wattHour en secours.
            if produced >= 0 and elapsed <= BOX_MAX_SAMPLE_GAP:
                power = produced * 3600 / elapsed.total_seconds()
        self._samples[box_id] = _BoxSample(produced_at, total_day, power)

    def power(self, box_id: str, now: datetime | None = None) -> float | None:
        """Puissance (W) d'une BeemOn, None si elle n'a jamais été relevée."""
        sample = self._samples.get(str(box_id))
        if sample is None:
            return None
        if (now or datetime.now(UTC)) - sample.produced_at > BOX_STALE_AFTER:
            return 0.0
        return sample.power


def assign_beemboxes(
    battery_serials: list[str], data: dict[str, Any]
) -> dict[str, list[str]]:
    """BeemOn comptées dans le bilan de chaque batterie (numéro de série uid).

    Une BeemOn rattachée à une batterie par l'API lui revient ; sinon elle va à
    la première batterie de sa maison, à défaut à la première batterie.
    """
    serials = [serial_for_uid(s) for s in battery_serials if s]
    assigned: dict[str, list[str]] = {serial: [] for serial in serials}
    if not serials:
        return assigned

    batteries = {
        serial_for_uid(key): bat
        for key, bat in (data.get("batteries_by_serial") or {}).items()
        if isinstance(bat, dict)
    }
    owner_by_box: dict[str, str] = {}
    first_by_house: dict[str, str] = {}
    for serial in serials:
        battery = batteries.get(serial) or {}
        house = battery.get("houseId")
        if house is not None:
            first_by_house.setdefault(str(house), serial)
        for box in battery.get("beemboxes") or []:
            if isinstance(box, dict) and box.get("id") is not None:
                owner_by_box.setdefault(str(box["id"]), serial)

    for box_id, box in (data.get("beemboxes_by_id") or {}).items():
        box_id = str(box_id)
        house = (box or {}).get("houseId")
        owner = (
            owner_by_box.get(box_id)
            or (first_by_house.get(str(house)) if house is not None else None)
            or serials[0]
        )
        assigned[owner].append(box_id)
    return assigned


def external_power(
    hass: HomeAssistant, entity_ids: list[str]
) -> tuple[float, list[str]]:
    """Somme (W) des capteurs de production externes, et ceux indisponibles.

    Les valeurs négatives comptent pour 0 (onduleur la nuit), les capteurs
    indisponibles aussi.
    """
    total = 0.0
    unavailable: list[str] = []
    for entity_id in entity_ids:
        state = hass.states.get(entity_id)
        value = (
            to_float(state.state)
            if state is not None
            and state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            else None
        )
        if value is None:
            unavailable.append(entity_id)
            continue
        unit = state.attributes.get("unit_of_measurement") or UnitOfPower.WATT
        try:
            watts = PowerConverter.convert(value, unit, UnitOfPower.WATT)
        except HomeAssistantError:
            unavailable.append(entity_id)
            continue
        total += max(watts, 0.0)
    return total, unavailable
