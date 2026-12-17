# Instructions pour GitHub Copilot

## Contexte du projet
Intégration Home Assistant non officielle pour Beem Energy (batteries, BeemBox, EnergySwitch). L'API et le MQTT Beem sont entièrement gérés par la bibliothèque PyPI `beem-energy` (pybeem) : l'intégration ne fait aucun appel HTTP ni MQTT direct.

## Structure
- `custom_components/beem_energy/` : l'intégration.
  - `__init__.py` : setup de l'entrée, `entry.runtime_data` (`BeemRuntimeData`, défini dans `coordinator.py`).
  - `coordinator.py` : `BeemCoordinator`, polling REST via `BeemClient.get_snapshot`.
  - `mqtt_listener.py` : session MQTT, buffers par appareil, fraîcheur et keep-alive.
  - `buffers.py`, `entity.py` : buffers MQTT, vue REST, bases d'entités.
  - `sensor.py` (batteries), `sensor_energyswitch.py`, `sensor_equipment.py` (panneaux, BeemBox), `select.py`, `switch.py`, `number.py`.
  - `services/` : export et import CSV.
- `tests/` : tests avec `pytest-homeassistant-custom-component`, `BeemClient` simulé dans `conftest.py`.

## Conventions
- Python 3.13 minimum (Home Assistant 2025.11, clé `homeassistant` de `hacs.json`).
- Ruff : `ruff check .` et `ruff format .` (configuration dans `pyproject.toml`).
- Commentaires, docstrings et messages de log en français.
- Noms d'entités par `_attr_translation_key` et `translations/*.json` (garder `strings.json` aligné sur `en.json`).
- Ne jamais changer un `unique_id` existant. Les `entity_id` historiques sont conservés avec `legacy_entity_id` (`entity.py`).

## Tests
`pip install -r requirements_test.txt` puis `pytest`. Pour la version minimale : `pip install -r tests/requirements_min.txt`.
