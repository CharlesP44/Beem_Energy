# Copyright (c) 2025 CharlesP44
# SPDX-License-Identifier: MIT
DOMAIN = "beem_energy"

PLATFORMS = ["sensor", "select", "switch", "number"]

# === Options (flux d'options) ===
CONF_FRESHNESS_WINDOW = "freshness_window"
CONF_REST_POLL_INTERVAL = "rest_poll_interval"
CONF_KEEPALIVE_ENABLED = "enable_backend_keepalive"
CONF_KEEPALIVE_INTERVAL = "backend_keepalive_interval"
CONF_INCLUDE_BEEMBOXES = "include_beemboxes_in_balance"
CONF_EXTRA_PRODUCTION = "extra_production_sensors"

# Fenêtre (s) pendant laquelle une donnée MQTT est considérée comme fraîche.
DEFAULT_FRESHNESS_WINDOW = 120
DEFAULT_REST_POLL_INTERVAL = 120
DEFAULT_KEEPALIVE_ENABLED = True
# Bilan « consommation de la maison » : production BeemOn (PnP) comptée par
# défaut, aucun capteur de production externe.
DEFAULT_INCLUDE_BEEMBOXES = True
# Intervalle (s) des keep-alive qui maintiennent les flux MQTT ouverts.
# Un POST data-stream ouvre le flux pour 30 min (willExpireAt) : 10 min laisse
# deux essais de marge. Plafond à 25 min pour rester sous l'expiration.
DEFAULT_KEEPALIVE_INTERVAL = 600
MIN_KEEPALIVE_INTERVAL = 120
MAX_KEEPALIVE_INTERVAL = 1500

# Polling RPC de secours de l'EnergySwitch, quand ses mesures poussées sont figées.
ENABLE_ES_POLLING = True
