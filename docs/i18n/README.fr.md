![Une personne munie d’une radio portative lève les yeux vers une tour qui domine la ville au crépuscule](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/esp-sideband.jpg)

# ESP-Sideband

Transformez un ordinateur portable ou un terminal Linux de poche en laboratoire radio. Commencez par un signal Wi-Fi simulé.

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](https://github.com/vincentkoc/esp-sideband/blob/main/pyproject.toml) [![Check](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml) [![Sponsor vincentkoc](https://img.shields.io/badge/Sponsor-vincentkoc-b03b70)](https://github.com/sponsors/vincentkoc)

[English](https://github.com/vincentkoc/esp-sideband/blob/main/README.md) · [简体中文](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.zh-CN.md) · [日本語](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ja.md) · [한국어](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ko.md) · [Español](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.es.md) · **Français** · [Deutsch](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.de.md) · [Русский](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ru.md)

Comment un pas se traduit-il sur une liaison Wi-Fi ? La démo simule le passage d’une personne dans le champ du signal toutes les huit secondes. La console trace les variations de la liaison pour chaque fréquence et signale les pics d’activité. En branchant un récepteur, vous pouvez comparer les canaux de la bande des 2,4 GHz, examiner des signaux à 433 MHz ou relever les données de capteurs météo.

## Faites un essai sans radio

Utilisez Python 3.12 ou une version plus récente. La première installation télécharge les dépendances Python. La démo s’exécute en local sans ouvrir de périphérique radio.

```sh
git clone https://github.com/vincentkoc/esp-sideband.git
cd esp-sideband
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
esp-sideband serve --demo --port 8765
```

Ouvrez la [vue des informations sur l’état du canal Wi-Fi (CSI)](http://127.0.0.1:8765/?band=csi). Comptez environ 11 secondes pour l’étalonnage. Observez la courbe franchir la ligne pointillée du milieu et devenir orange au moment où l’indicateur passe de **QUIET** à **MOTION**. Appuyez sur **M** pour marquer un pic d’activité.

![Activité Wi-Fi simulée : la courbe dépasse la ligne du milieu et devient orange tandis que la carte de chaleur s’illumine en dessous](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/screens/console-csi.png)

Arrêtez le serveur avec **Ctrl-C**. Si le port `8765` est occupé, choisissez-en un autre avec `--port` et modifiez l’URL en conséquence.

### Autres vues

Pour utiliser la vue en mode texte, laissez le serveur tourner et ouvrez un second terminal dans le même répertoire.

```sh
.venv/bin/esp-sideband tui --url http://127.0.0.1:8765 --band csi
```

Pour ouvrir une fenêtre de navigateur distincte, exécutez `esp-sideband app --demo --band csi`. Ajoutez `--pocket` pour une résolution de 480 × 270. Le lanceur maintient le serveur en marche jusqu’à ce que vous appuyiez sur Ctrl-C, même si une instance du navigateur déjà ouverte prend en charge la fenêtre.

### Générez un signal de test

Utilisez un nouveau répertoire `build/` pour ces fichiers. Les deux premières commandes après `mkdir` génèrent un enregistrement à deux tonalités et en tracent le spectre dans `build/tone.png`. Les deux dernières génèrent et décodent une trame synthétique en mode S. Recherchez `"crc": "ok"` dans le résultat.

```sh
mkdir -p build
esp-sideband tone build/tone.cap20
esp-sideband spectrum build/tone.cap20 --rate 16000000 --output build/tone.png
esp-sideband adsb-demo build/frame.cap20
esp-sideband adsb-iq build/frame.cap20
```

Exécutez `esp-sideband capabilities` pour afficher les modes pris en charge. Cette commande ne vérifie pas le matériel. Utilisez `esp-sideband <command> --help` pour consulter les arguments. Depuis une copie locale du code source, `python -m esp_sideband` lance la même interface en ligne de commande.

## Choisissez un récepteur

Décidez d’abord de ce que vous voulez mesurer. Les outils Python se chargent de l’analyse et du tracé des graphiques. Chaque image du micrologiciel prend en charge un seul profil de récepteur.

| Tâche | Matériel et logiciels | Pour commencer |
| --- | --- | --- |
| Comparer l’énergie à 16 fréquences centrales réparties sur la bande des 2,4 GHz | XIAO ESP32-C6 avec l’image ESP-SDR distincte dédiée aux salves | [Balayage, comparaison et tracé](https://github.com/vincentkoc/esp-sideband/blob/main/docs/field.md) |
| Mesurer les variations d’une liaison Wi-Fi | XIAO ESP32-C6 avec l’image de capture passive des données CSI | [Compiler le micrologiciel et transmettre les données CSI en continu](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md) |
| Explorer la bande des 433 MHz ou relever les données de capteurs météo | Terminal Linux de poche avec un CC1101 sur SPI0.1 | [Balayages de bande et relecture des impulsions](https://github.com/vincentkoc/esp-sideband/blob/main/docs/weather.md) |
| Compter les messages ADS-B et AIS | Sortie texte d’un décodeur externe comme dump1090 ou rtl_ais | [Flux de données aériennes et maritimes](https://github.com/vincentkoc/esp-sideband/blob/main/docs/airsea.md) |
| Vérifier la réception d’un paquet de laboratoire prédéfini à 915 MHz | XIAO nRF52840 Sense avec un SX1262 externe | [Micrologiciel pour Nordic](#micrologiciel-pour-nordic) |

L’image de capture CSI passive peut aussi afficher **QUIET** ou **MOTION** sur un [petit écran OLED](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md#optional-oled), sans ordinateur. Les deux images pour le C6 utilisent des protocoles différents. Choisissez une seule image à la fois. Pour détecter les ports série et envoyer des commandes en direct au C6 sous macOS, installez les dépendances avec `python -m pip install '.[usb]'`, puis exécutez `esp-sideband probe`. L’inventaire répertorie les ports série possibles et les chemins des périphériques SPI sans les ouvrir. Vérifiez la carte physique avant de la sélectionner. Pour accéder au CC1101 en local sous Linux, installez les dépendances avec `python -m pip install '.[spi]'`.

## Enregistrez une session

Dans la console, appuyez sur **H** pour afficher la page d’accueil, sur **1–5** pour changer de bande, sur **R** pour demander un balayage configuré, sur **M** pour ajouter un repère et sur **0** pour ouvrir le menu. Sélectionnez **SAVE SESSION**, puis arrêtez la démo. Pour rouvrir le résumé, une fois l’environnement activé, exécutez la commande suivante depuis le répertoire qui contient le fichier téléchargé :

```sh
esp-sideband serve --bundle esp-sideband.bundle.json
```

Le fichier de session est un résumé, pas un enregistrement de la forme d’onde. Il peut contenir des rapports sur l’énergie de référence et l’énergie mesurée en période d’activité, le dernier balayage sous 1 GHz, le décompte des messages aériens et maritimes ainsi que les repères. La page « Air-Sea » compte les messages par type. Elle ne suit ni les avions ni les navires. Le fichier ne contient ni les données CSI brutes, ni les données d’identification USB, ni le flux complet des événements. En revanche, il inclut les libellés des repères : veillez à ce qu’ils restent anonymes.

**Gardez la console sur localhost.** Par défaut, le serveur écoute sur l’interface de bouclage. Toute personne ayant accès à la console peut consulter son état et déclencher les actions configurées. Gardez confidentiels les fichiers CSV de données CSI brutes, les associations de périphériques, l’inventaire USB, les journaux du récepteur et les sauvegardes de la mémoire flash. Le fichier CSV du C6 contient les adresses MAC de la liaison.

## Micrologiciel pour Nordic

`make firmware` compile l’image de contrôle par USB. `make firmware-lora` ajoute le profil de réception fixe du SX1262 pour un module équipé d’un quartz de 32 MHz et d’une commutation RF pilotée par DIO2. L’[affectation des broches](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/sx1262_board.rs) et le [profil de réception](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/lora.rs) sont intégrés à l’image à la compilation. Les deux cibles vérifient l’emplacement réservé à l’application ARM avant de copier le fichier ELF dans `build/firmware/`. L’image LoRa peut afficher les résultats sur un écran SSD1306 facultatif (128 × 64, SDA sur D4, SCL sur D5). Sa compilation nécessite `arm-none-eabi-gcc` avec newlib.

### Vérifiez la carte sous macOS

Pour utiliser l’utilitaire USB natif, travaillez à partir d’une copie locale du code source sous macOS. Exécutez `make usb-helper`, puis utilisez un fichier JSON situé en dehors de cette copie, accessible uniquement à son propriétaire et contenant exactement quatre champs de type chaîne de caractères. Attribuez à `vid` la valeur `2886`, à `pid` la valeur `8045`, à `port` le chemin vérifié du port série sortant (callout) et à `location` l’identifiant de l’emplacement physique USB au format `0x` suivi de huit chiffres hexadécimaux en minuscules. L’identifiant d’emplacement doit être différent de zéro. Affectez à `BINDING` le chemin du fichier et à `PORT` le même port vérifié.

```sh
python -m esp_sideband device select --binding "$BINDING" --port "$PORT"
python -m esp_sideband device caps --binding "$BINDING" --port "$PORT"
```

`select` vérifie la propriété et l’identité sans ouvrir le périphérique série. `caps` ouvre le périphérique vérifié et interroge le micrologiciel en cours d’exécution. Avec le profil de radio externe, `device lora-rx` recherche le marqueur de huit octets `SIDEBAND` pendant une seule fenêtre de réception.

## Compilation et tests

Partez d’une copie locale du code source sans modifications, avec l’environnement virtuel activé. Les étapes d’installation et de configuration de la chaîne d’outils téléchargent des dépendances. Les cibles Rust nécessitent rustup. La compilation pour l’ESP32-C6 utilise [ESP-IDF dans Docker](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md).

```sh
python -m pip install '.[dev]'
make check-python test-host
make toolchain
make test-firmware firmware firmware-lora
make dist
```

`make dist` crée l’archive du code source et le paquet Python au format wheel dans `dist/`. L’archive des sources comprend les projets de micrologiciels, les tests, les guides et le code source de l’utilitaire pour macOS. Le paquet wheel contient les outils Python. Ces commandes ne publient aucun paquet et n’écrivent aucun micrologiciel sur le matériel.
