# Changelog

Les versions suivent le calendrier (`AAAA.MM.N`).

## 2026.12.18

Première version issue de l'audit de décembre 2026, avec un code réécrit autour de la bibliothèque [pybeem](https://github.com/CharlesP44/pybeem) (`beem-energy` sur PyPI).

### Mise à jour depuis 2026.11.01

- La mise à jour se fait sur place : mêmes entités, mêmes identifiants, historique et automatisations conservés. Aucune entité n'est supprimée.
- Nouveautés : capteurs de version firmware (désactivés par défaut), capteurs « Planning charge réseau » et « Planning blocage décharge », service `beem_energy.set_schedule`.
- Les options existantes sont reprises. L'option « Énergie interne », qui n'était plus utilisée, est retirée. Un keep-alive resté à 240 s (ancienne valeur par défaut, que l'ancien code ignorait) passe à 600 s ; au-delà de 1 500 s, il est ramené à 1 500 s.
- L'intégration ne dépend plus de l'intégration MQTT de Home Assistant.
- Un ancien fichier de mots de passe inutilisé (`.storage/Beem_Energy_passwords`) est supprimé.
- Corrige les issues #90, #93 et #96.

### Publication

- Chaque release GitHub contient `beem_energy.zip`, que la Marketplace installe (`zip_release`) et dont elle affiche le nombre de téléchargements. Les releases sont publiées par le workflow « Release » (lancement manuel), qui joint le zip avant la publication : une release publiée est immuable.

### Corrections importantes

- Réauthentification : un mot de passe modifié déclenche une demande de reconnexion au lieu d'une erreur. Nouveau menu « Reconfigurer » pour changer d'e-mail ou de mot de passe.
- Les exports CSV sont écrits dans `/config/beem_exports` et ne sont plus publiés sous `/local/`. Supprimez les anciens fichiers de `/config/www/beem_exports`.
- Les capteurs kWh internes n'ajoutent plus d'énergie fantôme après une coupure.
- « Consommation de la maison » ne tombe plus à 0 W avec des panneaux Plug & Play : la production des BeemOn du compte est ajoutée au bilan (option, activée par défaut), ainsi que celle de capteurs de puissance Home Assistant choisis dans les options (panneaux d'une autre marque). « Autoconsommation solaire » suit le même calcul. Attributs de détail : PV batterie, BeemOn, externe, sources indisponibles.

### Sécurité et respect de l'API Beem (Beem_Energy #90, #98)

- Identification demandée par Beem : les flux de données ouverts par Home Assistant portent un clientId `ha-stream-<entrée>-<horodatage>`, et chaque requête annonce `pybeem/<version> HomeAssistant/<version> beem_energy/<version>` dans son User-Agent.
- Un HTTP 429 au démarrage ou pendant un rafraîchissement reporte le nouvel essai à la fin de la pause de 15 minutes (Home Assistant 2026.12 et suivants), au lieu de réessayer après 5 s, 10 s, 20 s… La notification « Limite API atteinte » s'affiche aussi dans ce cas.
- Les exports CSV s'arrêtent au premier HTTP 429 et suspendent les appels de l'intégration. Ils sont refusés pendant une pause, limités à 366 jours et réservés aux administrateurs.
- Les flux de données sont aussi fermés à l'arrêt de Home Assistant, pas seulement au déchargement de l'intégration.
- Au déchargement (rechargement, suppression), les flux de données ouverts sont fermés (`DELETE data-stream`), comme le fait l'app Beem.
- Keep-alive toutes les 10 minutes par défaut au lieu de 2 (un keep-alive ouvre le flux pour 30 minutes), plafonné à 25 minutes. Il se limite au `POST data-stream`, sans relire les mesures déjà fournies par le poll REST. Une option déjà enregistrée garde sa valeur.
- Pas de poll REST pendant la pause qui suit un HTTP 429.
- Quand les mesures MQTT restent figées, le flux d'une batterie est relancé au plus toutes les 2 minutes (au lieu de toutes les 30 s).
- Un HTTP 429 reçu pendant un keep-alive (batteries ou EnergySwitch) suspend tous les keep-alive 15 minutes.
- Les relances de flux qui échouent (5xx, réseau) attendent 5 s, 10 s, 20 s… jusqu'à 5 minutes, par batterie.
- `import_statistic` n'accepte qu'un fichier `.csv` situé dans `/config` (plus de `../`, de chemin absolu ni de lien vers l'extérieur).
- Les deux services d'import sont réservés aux administrateurs.
- Les diagnostics remplacent les numéros de série par `device_1`, `device_2`… (clés, topics MQTT, EnergySwitch).

### Fiabilité

- Options (fenêtre de fraîcheur MQTT, intervalle REST, keep-alive) modifiables depuis « Configurer », avec rechargement automatique.
- Les capteurs deviennent indisponibles quand ni le MQTT ni l'API ne donnent de donnée récente, au lieu d'afficher une valeur figée.
- Les services restent disponibles quand un compte est déchargé et signalent clairement un appareil inconnu.
- Moins d'écritures dans l'historique : attributs de débogage non enregistrés, capteur « MQTT debug » désactivé par défaut.

### Entités

- Noms des capteurs traduits (français, anglais, italien). Les `entity_id` ne changent pas.
- Services traduits (français, anglais, italien) : noms, descriptions, champs et choix du planning.
- « Dernière mise à jour MQTT », « Dernière mesure » et « Dernière production » (BeemBox) sont de vrais horodatages.
- Les capteurs de l'EnergySwitch ne restaurent plus une ancienne valeur au démarrage : ils attendent une mesure fraîche.
- Les panneaux solaires sont rattachés à leur batterie avec `via_device_id` (Home Assistant 2026.8 et suivants), sans avertissement de dépréciation.
- Compatible avec Home Assistant 2026.12 : plus d'utilisation de `DeviceInfo` comme un dict (déprécié).
- Plannings de la batterie : service `beem_energy.set_schedule` (plages de charge depuis le réseau ou de blocage de décharge, chevauchements refusés avant tout appel, y compris avec l'autre planning et au passage de minuit) et capteurs « Planning charge réseau » et « Planning blocage décharge » (nombre de plages, liste en attribut), sans appel API en plus.
- Quand Beem refuse un changement de réglage, son explication s'affiche en clair (par exemple « Certaines périodes se chevauchent ») au lieu du JSON brut.
- Nouveaux capteurs « Firmware » par batterie (diagnostic, désactivés par défaut) : version globale et versions des composants data-logger, monitor, DC-AC, DC-DC et BMS. Lus toutes les 12 h, et jamais tant qu'aucun n'est activé.

### Diagnostics

- Seuls les champs utiles sont exportés (liste blanche), avec le nom des autres clés reçues pour suivre les évolutions de l'API.

### Dépendances

- `pytz` retiré des dépendances (inutilisé).
- beem-energy 1.0.0 (versions firmware des batteries ; la bibliothèque passe au versionnage sémantique).

### Développement

- Tests et lint (Ruff) en CI, y compris sur Home Assistant 2025.11, la version minimale.
- `sensor.py` découpé en modules (buffers, session MQTT, entités), code mort supprimé.
