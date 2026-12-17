# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Plannings de la batterie : charge depuis le réseau et blocage de décharge.

Les plages vivent dans ``control-parameters`` (``chargeFromGridSchedules`` et
``preventDischargeSchedules``), sous la forme ``{"start": "HH:MM", "stop":
"HH:MM"}``. Beem refuse les plages qui se chevauchent, dans un même planning
comme entre les deux : l'intégration le vérifie avant tout appel.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from homeassistant.exceptions import ServiceValidationError

# Type de planning du service -> clés de control-parameters.
SCHEDULE_TYPES = {
    "charge_from_grid": "chargeFromGridSchedules",
    "prevent_discharge": "preventDischargeSchedules",
}
SCHEDULE_LABELS = {
    "chargeFromGridSchedules": "charge depuis le réseau",
    "preventDischargeSchedules": "blocage de décharge",
}
# Interrupteur qui active chaque planning.
SCHEDULE_SWITCH_KEYS = {
    "chargeFromGridSchedules": "allowChargeFromGrid",
    "preventDischargeSchedules": "preventDischarge",
}
OTHER_SCHEDULE = {
    "chargeFromGridSchedules": "preventDischargeSchedules",
    "preventDischargeSchedules": "chargeFromGridSchedules",
}

_TIME = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
DAY = 24 * 60


@dataclass(frozen=True)
class Period:
    start: str
    stop: str

    @property
    def label(self) -> str:
        return f"{self.start}–{self.stop}"

    def as_api(self) -> dict[str, str]:
        return {"start": self.start, "stop": self.stop}

    def intervals(self) -> list[tuple[int, int]]:
        """Minutes couvertes dans la journée. stop 00:00 = minuit ; une plage
        qui passe minuit (22:00–02:00) donne deux intervalles."""
        start, stop = _minutes(self.start), _minutes(self.stop)
        if stop == 0:
            stop = DAY
        if stop > start:
            return [(start, stop)]
        return [(start, DAY), (0, stop)]


def _minutes(value: str) -> int:
    hours, minutes = value.split(":")
    return int(hours) * 60 + int(minutes)


def _normalize_time(value: Any, what: str) -> str:
    text = str(value or "").strip()
    # « 6:05 » et « 06:05:00 » (sélecteur d'heure de HA) sont acceptés.
    if re.fullmatch(r"\d:\d\d", text):
        text = f"0{text}"
    if re.fullmatch(r"\d\d:\d\d:00", text):
        text = text[:5]
    if not _TIME.match(text):
        raise ServiceValidationError(
            f"Heure de {what} invalide : « {value} » (format attendu HH:MM)."
        )
    return text


def parse_periods(raw: Any) -> list[Period]:
    """Plages demandées au service, vérifiées et normalisées en HH:MM."""
    periods: list[Period] = []
    for item in raw or []:
        if not isinstance(item, dict):
            raise ServiceValidationError(
                "Chaque plage doit avoir un début (start) et une fin (stop)."
            )
        period = Period(
            _normalize_time(item.get("start"), "début"),
            _normalize_time(item.get("stop"), "fin"),
        )
        if period.start == period.stop:
            raise ServiceValidationError(
                f"La plage {period.label} est vide : début et fin identiques."
            )
        periods.append(period)
    return periods


def current_periods(raw: Any) -> list[Period]:
    """Plages renvoyées par Beem ; les entrées illisibles sont ignorées."""
    periods: list[Period] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        start, stop = str(item.get("start") or ""), str(item.get("stop") or "")
        if _TIME.match(start) and _TIME.match(stop) and start != stop:
            periods.append(Period(start, stop))
    return periods


def _overlap(first: Period, second: Period) -> bool:
    # Des plages qui se touchent (06:00 fin, 06:00 début) sont acceptées par Beem.
    return any(
        a_start < b_end and b_start < a_end
        for a_start, a_end in first.intervals()
        for b_start, b_end in second.intervals()
    )


def check_conflicts(key: str, periods: list[Period], other: list[Period]) -> None:
    """Lève ServiceValidationError si des plages se chevauchent."""
    for index, period in enumerate(periods):
        for previous in periods[:index]:
            if _overlap(period, previous):
                raise ServiceValidationError(
                    f"Les plages {previous.label} et {period.label} se chevauchent."
                )
    other_label = SCHEDULE_LABELS[OTHER_SCHEDULE[key]]
    for period in periods:
        for existing in other:
            if _overlap(period, existing):
                raise ServiceValidationError(
                    f"La plage {period.label} chevauche la plage de {other_label} "
                    f"{existing.label}."
                )


def build_schedule_body(
    current: dict[str, Any], key: str, periods: list[Period]
) -> dict[str, Any]:
    """Objet complet à renvoyer, comme l'app Beem : seul le planning visé change."""
    check_conflicts(key, periods, current_periods(current.get(OTHER_SCHEDULE[key])))
    body = {
        name: value
        for name, value in current.items()
        if name not in ("isOverridden", "overriddenBy")
    }
    body[key] = [period.as_api() for period in periods]
    return body
