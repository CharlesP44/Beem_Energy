# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
"""Données en mémoire partagées par les capteurs : buffers MQTT et vue REST."""

from __future__ import annotations

import math
from datetime import UTC, datetime
from typing import Any


def serial_for_uid(serial: Any) -> str:
    """Numéro de série tel qu'utilisé dans les unique_id (minuscules)."""
    return "" if serial is None else str(serial).strip().lower()


def to_float(value: Any) -> float | None:
    """Convertit en float, ou None (valeur absente, invalide, NaN ou infinie)."""
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    if math.isnan(number) or math.isinf(number):
        return None
    return number


class MqttBuffer:
    """Dernières valeurs reçues en MQTT pour un appareil, avec leur heure."""

    def __init__(self, availability_window: int = 120) -> None:
        self._data: dict[str, tuple[Any, datetime]] = {}
        self._availability_window = int(availability_window)

    def update(self, key: str, value: Any) -> None:
        self._data[str(key)] = (value, datetime.now(UTC))

    def get(self, key: str) -> tuple[Any, datetime | None]:
        return self._data.get(str(key), (None, None))

    def value(self, key: str) -> Any:
        return self.get(key)[0]

    def keys(self) -> list[str]:
        return list(self._data)

    def items(self) -> list[tuple[str, tuple[Any, datetime]]]:
        return list(self._data.items())

    def __len__(self) -> int:
        return len(self._data)

    def last_ts(self) -> datetime | None:
        return max((ts for _, ts in self._data.values() if ts), default=None)

    def is_fresh(self, now: datetime | None = None) -> bool:
        """Des données ont été reçues dans la fenêtre de fraîcheur."""
        ts = self.last_ts()
        if ts is None:
            return False
        now = now or datetime.now(UTC)
        return (now - ts).total_seconds() <= self._availability_window


def fresh(buffer: MqttBuffer | None) -> bool:
    """Buffer MQTT ayant reçu des données dans la fenêtre de fraîcheur."""
    return buffer is not None and buffer.is_fresh()


class LiveBatteryView(dict):
    """Vue toujours à jour des données REST d'une batterie.

    Le coordinator remplace ses dictionnaires à chaque rafraîchissement : un
    capteur qui garderait le dict reçu au démarrage afficherait des valeurs
    REST figées. Cette vue relit coordinator.data à chaque accès.
    """

    def __init__(self, coordinator, serial: str) -> None:
        super().__init__()
        self._coordinator = coordinator
        self._serial_upper = str(serial).upper()

    @property
    def healthy(self) -> bool:
        """Dernier rafraîchissement REST réussi (sinon les valeurs sont figées)."""
        return bool(getattr(self._coordinator, "last_update_success", True))

    def _current(self) -> dict:
        data = getattr(self._coordinator, "data", None) or {}
        battery = (data.get("batteries_by_serial") or {}).get(self._serial_upper)
        return battery if isinstance(battery, dict) else {}

    def __contains__(self, key) -> bool:
        return key in self._current()

    def __getitem__(self, key):
        return self._current()[key]

    def __iter__(self):
        return iter(self._current())

    def __len__(self) -> int:
        return len(self._current())

    def __bool__(self) -> bool:
        return bool(self._current())

    # Sans ces deux méthodes, dict comparerait son propre contenu, toujours vide.
    def __eq__(self, other: object) -> bool:
        if isinstance(other, LiveBatteryView):
            other = other._current()
        return self._current() == other

    def __ne__(self, other: object) -> bool:
        return not self == other

    def get(self, key, default=None):
        return self._current().get(key, default)

    def keys(self):
        return self._current().keys()

    def items(self):
        return self._current().items()

    def values(self):
        return self._current().values()


def rest_usable(rest_battery: Any) -> bool:
    """Données REST exploitables : un dict, et un coordinator en bonne santé."""
    return isinstance(rest_battery, dict) and getattr(rest_battery, "healthy", True)
