# <img src="https://beem.energy/splash/img/dark-1x.png" alt="Beem Energy" width="25" height="auto"/> Beem Energy - Intégration Home Assistant
 
Intégration non officielle permettant de connecter l'ensemble de vos équipements Beem Energy à Home Assistant. 

Suivez votre production solaire, l'état de votre batterie et votre consommation en temps réel.

[![GitHub Sponsors](https://img.shields.io/badge/GitHub-Sponsor-ea4aaa?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/CharlesP44) [![HACS Validation](https://github.com/CharlesP44/Beem_Energy/actions/workflows/hacs.yml/badge.svg)](https://github.com/CharlesP44/Beem_Energy/actions/workflows/hacs.yml) [![HassFest Validation](https://github.com/CharlesP44/Beem_Energy/actions/workflows/hassfest.yml/badge.svg)](https://github.com/CharlesP44/Beem_Energy/actions/workflows/hassfest.yml)


## ✨ Fonctionnalités Principales

-   **Suivi en Temps Réel** : Données de puissance (W) pour la production solaire, la batterie, et le réseau, mises à jour via MQTT.
-   **Tableau de Bord Énergie** : Toutes les entités d'énergie (kWh) nécessaires pour une intégration avec le tableau de bord Énergie de Home Assistant.
-   **Pilotage de la batterie** : plannings de charge depuis le réseau et de blocage de décharge (service `set_schedule`, interrupteurs et capteurs de planning).
-   **Versions firmware** : capteurs de diagnostic des versions firmware de la batterie (désactivés par défaut).
-   **Services d'Historique** : Exportez vos données historiques depuis l'API Beem et importez-les pour remplir les statistiques de Home Assistant.
-   **Bibliothèque dédiée** : la communication avec l'API Beem passe par [`beem-energy`](https://pypi.org/project/beem-energy/) (pybeem), publiée sur PyPI.

### Compatibilité des Appareils

| Appareil | Statut |
| :--- | :--- |
| ✅ **Beem Battery** | Entièrement supportée. |
| ✅ **BeemBox / BeemOn** | Entièrement supportée. |
| 🛠️ **Beem EnergySwitch** | Partiellement supporté. |

---

## 🛠️ Installation

<!-- ha-marketplace:exclude-start -->
**Prérequis** : Home Assistant **2026.12** ou plus récent.

### Via la Marketplace

Depuis Home Assistant 2026.11, la Marketplace intégrée (`Paramètres > Marketplace`) remplace HACS. L'intégration fait partie de son catalogue, et les mises à jour y sont proposées automatiquement.

[![Ouvrir dans la Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=CharlesP44&repository=Beem_Energy&category=integration)

1.  Cliquez sur le bouton ci-dessus, ou ouvrez `Paramètres > Marketplace` et recherchez `Beem Energy`.
2.  Cliquez sur `Installer` : la configuration de l'intégration s'ouvre directement.
3.  Saisissez l'e-mail et le mot de passe de votre compte Beem.

### 🔑 Mot de passe modifié

Si vous changez le mot de passe de votre compte Beem, Home Assistant affiche une demande de reconnexion : il suffit de saisir le nouveau mot de passe. Pour changer d'e-mail ou de mot de passe à tout moment, utilisez `Reconfigurer` dans le menu de l'intégration.

### ⚙️ Options

Dans `Paramètres > Appareils et services > Beem Energy > Configurer` :

| Option | Défaut | Rôle |
| :--- | :--- | :--- |
| Fenêtre de fraîcheur MQTT | 120 s | Au-delà, les capteurs passent sur les données REST, puis deviennent indisponibles. |
| Intervalle de rafraîchissement REST | 120 s | Fréquence d'interrogation de l'API Beem. |
| Maintenir les flux temps réel ouverts | Oui | Keep-alive envoyé à Beem pour recevoir les mesures en MQTT. |
| Intervalle des keep-alive | 600 s | Fréquence de ces keep-alive (120 à 1500 s). Un keep-alive ouvre le flux pour 30 minutes. |
| Inclure les BeemOn (Plug & Play) dans le bilan maison | Oui | Ajoute la production des BeemOn du compte au calcul de la consommation de la maison. |
| Capteurs de production externes | Aucun | Capteurs de puissance Home Assistant (W ou kW) de panneaux d'une autre marque, branchés côté maison. |

L'intégration se recharge automatiquement quand les options sont enregistrées.

### 🧰 Services

| Service | Rôle |
| :--- | :--- |
| `beem_energy.export_to_csv` | Exporte l'historique brut de l'API Beem entre deux dates (fichiers CSV). |
| `beem_energy.export_for_import` | Exporte un CSV cumulatif avec un identifiant de statistique générique (`beem_energy:…`), pour des outils externes. |
| `beem_energy.export_for_ha_import` | Exporte un CSV prêt à être réimporté dans les statistiques de Home Assistant. |
| `beem_energy.import_statistic` | Importe un fichier `.csv` de `/config` dans les statistiques d'un capteur (administrateurs uniquement). |
| `beem_energy.import_ha_statistics_files` | Importe en une fois tous les fichiers exportés pour Home Assistant. |
| `beem_energy.set_schedule` | Remplace les plages de charge depuis le réseau ou de blocage de décharge d'une batterie. |

Exemple de planning (les plages ne doivent se chevaucher ni entre elles, ni avec celles de l'autre planning ; `stop: "00:00"` = minuit ; une liste vide supprime toutes les plages) :

```yaml
action: beem_energy.set_schedule
data:
  device: <id de l'appareil batterie>
  type: charge_from_grid  # ou prevent_discharge
  periods:
    - start: "02:00"
      stop: "06:00"
```

Les interrupteurs « Autoriser la charge depuis le réseau » et « Bloquer la décharge de la batterie » activent ou désactivent chaque planning. Les capteurs « Planning charge réseau » et « Planning blocage décharge » donnent le nombre de plages, avec leur liste dans l'attribut `periods`.

Les services d'export prennent l'appareil Beem concerné : le compte utilisé est celui auquel cet appareil appartient. Un appareil inconnu ou un compte déchargé renvoie une erreur explicite.

### 🏷️ Noms et identifiants des entités

Les noms des capteurs sont traduits (français, anglais, italien) selon la langue de Home Assistant. Les `entity_id` ne changent pas : ceux des installations existantes sont conservés, et une nouvelle installation reçoit les mêmes `entity_id` que les versions précédentes (par exemple `sensor.batterie_beem_<numéro>_batterypower`). Vos tableaux de bord, automatisations et réglages du tableau de bord Énergie restent valables.

### ⚡ Capteurs d'énergie (kWh)

Les capteurs `…_kwh` (énergie chargée, déchargée, produite, consommée, injectée, autoconsommée, consommation de la maison) sont calculés par l'intégration à partir des puissances, sans configuration : ils sont prêts pour le tableau de bord Énergie. Une coupure (Home Assistant arrêté, données indisponibles) n'est pas comptée.

### 🏠 Consommation de la maison avec plusieurs installations solaires

« Consommation de la maison » et « Autoconsommation solaire » sont calculées par bilan de puissance :

`production totale − charge − injection + décharge + import`, où la production totale = PV de la batterie + BeemOn + capteurs externes.

La batterie ne mesure que son propre PV. Sans les autres productions (BeemOn, panneaux d'une autre marque), le bilan tombe à 0 W quand la batterie se charge avec ce surplus. Les BeemOn du compte sont comptées automatiquement ; pour une autre marque, choisissez son capteur de puissance dans les options. Une production qui n'est mesurée ni par Beem ni dans Home Assistant ne peut pas être comptée : la consommation reste alors sous-estimée.

Limites :

- La puissance des BeemOn est déduite de leur production du jour, que l'API publie une fois par minute avec 1 à 2 minutes de retard : le bilan réagit moins vite aux passages nuageux.
- Avec plusieurs batteries, les capteurs externes ne sont comptés que pour la première, et chaque BeemOn pour la première batterie de sa maison.
- Les attributs `battery_solar_power`, `beembox_power`, `external_power` et `unavailable_sources` de ces capteurs détaillent la production comptée.

### 🔒 Données stockées

Comme la plupart des intégrations Home Assistant, Beem Energy conserve l'e-mail et le mot de passe du compte dans la configuration de Home Assistant (`/config/.storage/core.config_entries`, non chiffré). Ils servent à se reconnecter quand la session Beem expire. Protégez l'accès à ce dossier et à vos sauvegardes. Les diagnostics téléchargeables ne contiennent ni l'e-mail, ni les identifiants, ni les numéros de série (remplacés par `device_1`, `device_2`…).

### 📁 Emplacement des exports CSV

Les services d'export écrivent leurs fichiers dans `/config/beem_exports`. Les versions précédentes les écrivaient dans `/config/www/beem_exports`, un dossier publié **sans authentification** sous `/local/` : supprimez les anciens fichiers de ce dossier. Le service `import_ha_statistics_files` lit encore l'ancien dossier pour vos exports existants.

## 📚 Documentation Complète (Wiki)

Toute la documentation détaillée de l'intégration se trouve sur le **[Wiki du projet](https://github.com/CharlesP44/Beem_Energy/wiki)**. Vous y trouverez des guides pas à pas pour :

-   **[Configurer le Tableau de Bord Énergie](https://github.com/CharlesP44/Beem_Energy/wiki/2.-Intégration-au-Tableau-de-Bord-Énergie.md)**
-   **[Utiliser la carte Power Flow Card Plus](https://github.com/CharlesP44/Beem_Energy/wiki/3.-Utilisation-avec-Power-Flow-Card-Plus.md)**
-   **[Comprendre toutes les entités fournies](https://github.com/CharlesP44/Beem_Energy/wiki/4.-Entités-Fournies-par-l'Intégration.md)**
-   **[Exporter et Importer vos données historiques](https://github.com/CharlesP44/Beem_Energy/wiki/5.-Services-:-Export-et-Import-de-Données.md)**
-   **[Résoudre les problèmes courants (FAQ)](https://github.com/CharlesP44/Beem_Energy/wiki/6.-Dépannage-et-FAQ.md)**

---

### 👨‍💻 Contribution et Support

🧑‍💻 Auteur : @CharlesP44

Cette intégration est un projet personnel maintenu sur mon temps libre. Si vous rencontrez un bug ou avez une suggestion d'amélioration, n'hésitez pas à **[ouvrir une Issue sur GitHub](https://github.com/CharlesP44/Beem_Energy/issues/new/choose)**.

---

## 🙏 Remerciements

Un grand merci à la communauté **HACF** (Home Assistant Communauté Francophone) pour les échanges fructueux et en particulier à **@jrvrcd** pour son aide précieuse sur la phase d'authentification.

---

## ☕ Soutien

Si vous appréciez cette intégration et souhaitez soutenir son développement, vous pouvez me sponsoriser sur GitHub (bouton « Sponsor » en haut de la page du dépôt). Votre soutien est grandement apprécié.

[![GitHub Sponsors](https://img.shields.io/badge/GitHub-Sponsor-ea4aaa?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/CharlesP44)

Merci ! 🙏

---

## 📄 Licence

Ce projet est distribué sous la licence MIT. Voir le fichier [LICENCE](LICENCE) pour plus d’informations.

**Avertissement :** Cette intégration n'est pas officiellement affiliée, maintenue ou sponsorisée par Beem Energy.
