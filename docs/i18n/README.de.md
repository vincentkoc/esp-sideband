![Eine Person mit einem Handfunkgerät blickt in der Abenddämmerung zu einem Turm über der Stadt hinauf](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/esp-sideband.jpg)

# ESP-Sideband

Mach aus deinem Laptop oder deinem Linux-Terminal im Taschenformat ein Funklabor. Den Anfang macht ein simuliertes WLAN-Signal.

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB)](https://github.com/vincentkoc/esp-sideband/blob/main/pyproject.toml) [![Check](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml/badge.svg?branch=main)](https://github.com/vincentkoc/esp-sideband/actions/workflows/check.yml) [![Sponsor vincentkoc](https://img.shields.io/badge/Sponsor-vincentkoc-b03b70)](https://github.com/sponsors/vincentkoc)

[English](https://github.com/vincentkoc/esp-sideband/blob/main/README.md) · [简体中文](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.zh-CN.md) · [日本語](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ja.md) · [한국어](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ko.md) · [Español](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.es.md) · [Français](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.fr.md) · **Deutsch** · [Русский](https://github.com/vincentkoc/esp-sideband/blob/main/docs/i18n/README.ru.md)

Wie macht sich ein Schritt in einer WLAN-Verbindung bemerkbar? Die Demo simuliert, wie alle acht Sekunden jemand die Funkstrecke durchquert. Die Konsole zeigt für jede einzelne Frequenz, wie sich die Verbindung verändert, und hebt kurze Phasen erhöhter Aktivität hervor. Mit einem angeschlossenen Empfänger kannst du Kanäle im 2,4-GHz-Band vergleichen, 433-MHz-Signale untersuchen oder Wettersensoren auslesen.

## Ohne Funkgerät ausprobieren

Verwende Python 3.12 oder neuer. Bei der ersten Installation werden die Python-Abhängigkeiten heruntergeladen. Die Demo läuft lokal, ohne auf ein Funkgerät zuzugreifen.

```sh
git clone https://github.com/vincentkoc/esp-sideband.git
cd esp-sideband
python3 -m venv .venv
. .venv/bin/activate
python -m pip install .
esp-sideband serve --demo --port 8765
```

Öffne die [Ansicht für WLAN-Kanalzustandsdaten (CSI)](http://127.0.0.1:8765/?band=csi). Die Kalibrierung dauert etwa 11 Sekunden. Beobachte, wie die Kurve die mittlere gepunktete Linie überschreitet und orange wird, während die Anzeige von **QUIET** auf **MOTION** wechselt. Drücke **M**, um eine Aktivitätsphase zu markieren.

![Simulierte WLAN-Aktivität: Die Kurve steigt über die mittlere Linie und wird orange, während die Heatmap darunter aufleuchtet](https://raw.githubusercontent.com/vincentkoc/esp-sideband/main/docs/screens/console-csi.png)

Stoppe den Server mit **Ctrl-C**. Falls Port `8765` belegt ist, wähle mit `--port` einen anderen und passe die URL entsprechend an.

### Weitere Ansichten

Für die Terminalansicht lässt du den Server laufen und führst diesen Befehl in einem zweiten Terminal im selben Verzeichnis aus.

```sh
.venv/bin/esp-sideband tui --url http://127.0.0.1:8765 --band csi
```

Für ein separates Browserfenster führe `esp-sideband app --demo --band csi` aus. Mit `--pocket` erhältst du eine Fenstergröße von 480 × 270 Pixeln. Das Startprogramm lässt den Server bis zum Drücken von Ctrl-C weiterlaufen, auch wenn eine bereits laufende Browserinstanz das Fenster übernimmt.

### Ein Testsignal erzeugen

Verwende für diese Dateien ein neues Verzeichnis `build/`. Die ersten beiden Befehle nach `mkdir` erzeugen eine Aufnahme mit zwei Tönen und speichern das Spektrum als Grafik in `build/tone.png`. Die letzten beiden erzeugen und dekodieren einen synthetischen Mode-S-Frame. Achte in der Ausgabe auf `"crc": "ok"`.

```sh
mkdir -p build
esp-sideband tone build/tone.cap20
esp-sideband spectrum build/tone.cap20 --rate 16000000 --output build/tone.png
esp-sideband adsb-demo build/frame.cap20
esp-sideband adsb-iq build/frame.cap20
```

Mit `esp-sideband capabilities` listest du die unterstützten Modi auf. Der Befehl prüft keine Hardware. Die verfügbaren Argumente zeigt `esp-sideband <command> --help` an. In einer lokalen Arbeitskopie des Quellcodes startet `python -m esp_sideband` dieselbe Befehlszeilenschnittstelle.

## Einen Empfänger auswählen

Entscheide zuerst, was du messen möchtest. Die Python-Werkzeuge übernehmen die Analyse und die grafische Darstellung. Jedes Firmware-Image unterstützt jeweils ein Empfängerprofil.

| Aufgabe | Hardware und Software | Einstieg |
| --- | --- | --- |
| Signalenergie bei 16 Mittenfrequenzen im 2,4-GHz-Band vergleichen | XIAO ESP32-C6 mit dem separaten ESP-SDR-Burst-Image | [Frequenzbereich durchlaufen, Messwerte vergleichen und grafisch darstellen](https://github.com/vincentkoc/esp-sideband/blob/main/docs/field.md) |
| Veränderungen einer WLAN-Verbindung messen | XIAO ESP32-C6 mit dem Image für die passive CSI-Erfassung | [CSI-Firmware kompilieren und CSI-Daten streamen](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md) |
| Das 433-MHz-Band untersuchen oder Wettersensoren auslesen | Linux-Handheld mit einem CC1101 an SPI0.1 | [Bandscans und Impulswiedergabe](https://github.com/vincentkoc/esp-sideband/blob/main/docs/weather.md) |
| ADS-B- und AIS-Meldungen zählen | Textausgabe eines externen Dekoders wie dump1090 oder rtl_ais | [Datenströme aus Luft- und Schifffahrt](https://github.com/vincentkoc/esp-sideband/blob/main/docs/airsea.md) |
| Prüfen, ob ein fest vorgegebenes Laborpaket bei 915 MHz ankommt | XIAO nRF52840 Sense mit einem externen SX1262 | [Firmware für Nordic](#firmware-für-nordic) |

Das Image für die passive CSI-Erfassung kann **QUIET** oder **MOTION** auch ohne Computer auf einem [kleinen OLED-Display](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md#optional-oled) anzeigen. Die beiden C6-Images verwenden unterschiedliche Protokolle. Verwende immer nur ein Image auf einmal. Für die Erkennung serieller Anschlüsse und den Live-Betrieb des C6 unter macOS installiere die USB-Unterstützung mit `python -m pip install '.[usb]'` und führe `esp-sideband probe` aus. Die Bestandsaufnahme listet mögliche serielle Anschlüsse und SPI-Gerätepfade auf, ohne sie zu öffnen. Prüfe vor der Auswahl, ob du das richtige Board vor dir hast. Für den lokalen Zugriff auf den CC1101 unter Linux installiere die SPI-Unterstützung mit `python -m pip install '.[spi]'`.

## Eine Sitzung speichern

In der Konsole öffnest du mit **H** die Startseite, mit den Tasten **1–5** wechselst du das Frequenzband, mit **R** forderst du einen konfigurierten Scan an, mit **M** setzt du eine Markierung und mit **0** öffnest du das Menü. Wähle **SAVE SESSION** und beende dann die Demo. Um die Zusammenfassung wieder zu öffnen, führe bei aktivierter virtueller Umgebung im Verzeichnis mit der heruntergeladenen Datei folgenden Befehl aus:

```sh
esp-sideband serve --bundle esp-sideband.bundle.json
```

Ein Sitzungspaket enthält eine Zusammenfassung, keine Aufzeichnung des Signalverlaufs. Es kann Berichte zur Signalenergie bei der Referenzmessung und während der Aktivität, den letzten Scan unterhalb von 1 GHz, die Anzahl der Meldungen aus Luft- und Schifffahrt sowie Markierungen enthalten. Die Seite „Air-Sea“ zählt die Meldungen nach Typ. Sie verfolgt weder Flugzeuge noch Schiffe. CSI-Rohdaten, USB-Identifikationsdaten und der vollständige Ereignisstrom sind nicht im Paket enthalten. Die Beschriftungen der Markierungen sind dagegen enthalten. Halte sie deshalb anonym.

**Betreibe die Konsole nur auf localhost.** Der Server lauscht standardmäßig auf der Loopback-Schnittstelle. Wer Zugriff auf die Konsole hat, kann ihren Zustand einsehen und konfigurierte Aktionen auslösen. Halte CSV-Dateien mit CSI-Rohdaten, Gerätebindungen, das USB-Inventar, Empfängerprotokolle und Flash-Sicherungskopien vertraulich. Die CSV-Datei des C6 enthält die MAC-Adressen der Verbindung.

## Firmware für Nordic

`make firmware` erstellt das Image für die USB-Steuerung. `make firmware-lora` fügt das fest vorgegebene SX1262-Empfangsprofil für ein Modul mit 32-MHz-Quarz und HF-Umschaltung über DIO2 hinzu. Die [Pinbelegung](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/sx1262_board.rs) und das [Empfangsprofil](https://github.com/vincentkoc/esp-sideband/blob/main/firmware/src/lora.rs) werden beim Kompilieren fest ins Image eingebunden. Beide Build-Ziele prüfen den für die ARM-Anwendung reservierten Speicherbereich, bevor sie die ELF-Datei nach `build/firmware/` kopieren. Das LoRa-Image kann Ergebnisse auf einem optionalen SSD1306-Display (128 × 64, SDA an D4, SCL an D5) anzeigen. Für den Build benötigst du `arm-none-eabi-gcc` mit newlib.

### Das Board unter macOS überprüfen

Für das native USB-Hilfsprogramm benötigst du unter macOS eine lokale Arbeitskopie des Quellcodes. Führe `make usb-helper` aus. Verwende anschließend außerhalb der Arbeitskopie eine JSON-Datei mit genau vier Zeichenkettenfeldern, auf die nur der Eigentümer Zugriff hat. Setze `vid` auf `2886`, `pid` auf `8045`, `port` auf den geprüften Callout-Pfad und `location` auf die Standort-ID des physischen USB-Anschlusses. Gib diese ID als `0x` gefolgt von acht Hexadezimalziffern mit Kleinbuchstaben an. Die Standort-ID darf nicht null sein. Setze `BINDING` auf den Dateipfad und `PORT` auf denselben geprüften Anschluss.

```sh
python -m esp_sideband device select --binding "$BINDING" --port "$PORT"
python -m esp_sideband device caps --binding "$BINDING" --port "$PORT"
```

`select` prüft Eigentümer und Identität, ohne das serielle Gerät zu öffnen. `caps` öffnet das überprüfte Gerät und fragt die darauf laufende Firmware ab. Mit dem Profil für das externe Funkmodul prüft `device lora-rx` während eines einzelnen Empfangsfensters, ob die acht Byte lange Kennung `SIDEBAND` eintrifft.

## Kompilieren und testen

Beginne mit einer unveränderten Arbeitskopie und aktivierter virtueller Umgebung. Bei der Installation und beim Einrichten der Toolchain werden Abhängigkeiten heruntergeladen. Für die Rust-Build-Ziele benötigst du rustup. Der Build für den ESP32-C6 verwendet [ESP-IDF in Docker](https://github.com/vincentkoc/esp-sideband/blob/main/firmware-c6-csi/README.md).

```sh
python -m pip install '.[dev]'
make check-python test-host
make toolchain
make test-firmware firmware firmware-lora
make dist
```

`make dist` erstellt in `dist/` das Quellarchiv und das Python-Wheel. Das Quellarchiv enthält die Firmware-Projekte, Tests, Anleitungen und den Quellcode des macOS-Hilfsprogramms. Das Wheel enthält die Python-Werkzeuge. Diese Befehle veröffentlichen keine Pakete und flashen keine Hardware.
