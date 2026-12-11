<picture>
  <source media="(prefers-color-scheme: dark)" srcset="custom_components/iec104/brand/dark_logo@2x.png">
  <img alt="IEC 104" src="custom_components/iec104/brand/logo@2x.png" height="96">
</picture>

# IEC 60870-5-104 für Home Assistant

[English](README.md)

Diese Custom Integration macht Home Assistant zu einer **IEC-60870-5-104-
Unterstation** (Server). Ein SCADA-System oder eine Leitstelle verbindet sich
per TCP, liest Entity-Zustände als Einzelmeldungen, Doppelmeldungen und
Messwerte und sendet Befehle und Sollwerte, die Home-Assistant-Services
aufrufen.

- Reines Python auf asyncio, keine nativen Abhängigkeiten: läuft auf jeder
  Home-Assistant-Installationsart und -Architektur.
- Melderichtung: Generalabfrage, spontane Übertragung mit Totzone,
  zyklische Übertragung, Zeitstempel (CP56Time2a, UTC oder Ortszeit),
  Ereignispuffer, solange kein SCADA verbunden ist.
- Befehlsrichtung: Einzel-, Doppel- und Stufenstellbefehle, Sollwerte
  (normiert, skaliert, Gleitkomma), Direktausführung oder Anwählen vor
  Ausführen (SbO), Rückmeldung (Ursache 11).
- Redundante Verbindungen (eine aktive Verbindung je Redundanzgruppe),
  Client-Whitelist, Verbindungslimit.
- Tausende Datenpunkte, gepflegt in der Oberfläche oder importiert aus
  YAML/CSV.

Unterstützte Typkennungen, Übertragungsursachen und Parameter:
[docs/INTEROPERABILITY.md](docs/INTEROPERABILITY.md).

## Voraussetzungen

- Home Assistant 2026.9 oder neuer.
- Ein freier TCP-Port (Standard 2404), den das SCADA-System erreicht.

## Installation

**HACS (benutzerdefiniertes Repository):** HACS → ⋮ → Benutzerdefinierte
Repositories → `https://github.com/NSW785/ha-iec104` mit Typ *Integration*
hinzufügen, *IEC 60870-5-104* installieren, Home Assistant neu starten.

**Manuell:** `custom_components/iec104` nach
`<config>/custom_components/` kopieren und Home Assistant neu starten.

## Einrichtung

1. Einstellungen → Geräte & Dienste → Integration hinzufügen →
   *IEC 60870-5-104*.
2. TCP-Port und gemeinsame Adresse (CA, 1–65534) eingeben.
3. Über **Konfigurieren** an der Integration öffnet sich das Menü:
   - **Verbindungseinstellungen:** Bind-Adresse, k, w, t1–t3, erlaubte
     Clients (IPs oder CIDR-Netze), maximale Verbindungen, Zeitstempel in
     Ortszeit, Initialisierungsende, Offset der Uhrzeitsynchronisation,
     Ablehnung von Befehlen mit Qualifier, Anwahl-Timeout.
   - **Datenpunkte hinzufügen / bearbeiten / löschen.**
   - **Datenpunkte importieren / exportieren** (YAML oder CSV, siehe unten).

Änderungen an Datenpunkten wirken sofort, ohne die Integration neu zu
laden: verbundene Leitsysteme bleiben verbunden. Neue Datenpunkte meldet die
nächste Generalabfrage. Nur Verbindungseinstellungen laden die Integration neu.

Umbenannte Entitäten werden automatisch nachgeführt. Wird eine zugeordnete
Entität gelöscht, erscheint eine Reparaturmeldung (Einstellungen → System →
Reparaturen), mit der du eine Ersatz-Entität wählst oder die Datenpunkte
entfernst.

## Datenpunkte

Jeder Datenpunkt ordnet eine Entität (ihren Zustand oder ein Attribut) einer
Informationsobjektadresse (IOA) zu. IOAs sind je Server eindeutig.

| Feld | Gilt für | Bedeutung |
|---|---|---|
| `ioa` | alle | 1 … 16 777 215 |
| `type_id` | alle | `M_SP_NA_1`, `M_DP_NA_1`, `M_ME_NA_1`, `M_ME_NB_1`, `M_ME_NC_1` (Melden) oder `C_SC_NA_1`, `C_DC_NA_1`, `C_RC_NA_1`, `C_SE_NA_1`, `C_SE_NB_1`, `C_SE_NC_1` (Befehle) |
| `entity_id` | alle | Quell- bzw. Ziel-Entität |
| `attribute` | Melden | dieses Attribut statt des Zustands verwenden |
| `timestamp` | Melden | spontane Änderungen mit Zeitstempel senden (Typ TB/TD/TE/TF) |
| `scale`, `offset` | Messwerte, Sollwerte | IEC-Wert = HA-Wert × Skalierung + Offset; Sollwerte rechnen umgekehrt |
| `invert` | Einzel-/Doppelmeldungen, Befehle | EIN und AUS tauschen |
| `deadband_abs`, `deadband_pct`, `range_min`, `range_max` | Messwerte | Änderung nur senden, wenn sie die Totzone erreicht (in übertragenen Einheiten; Prozent des Bereichs) |
| `cyclic_s` | Messwerte | Intervall der zyklischen Übertragung, 0 = aus |
| `select_before_operate` | Befehle | Anwahl vor Ausführung erforderlich |
| `act_term` | Befehle | Aktivierungsende nach der Bestätigung senden |
| `feedback_ioa` | Befehle | Meldepunkt, dessen nächste Änderung mit Ursache 11 gesendet wird |
| `service_on`, `service_off` | Befehle | Service für EIN/HÖHER und AUS/TIEFER; leer = Standard der Domain |
| `service`, `value_key` | Sollwerte | Service und Schlüssel des Werts in den Service-Daten; leer = `set_value` / `set_temperature` |
| `service_data` | Befehle | zusätzliche Service-Daten |

**Zustandsumsetzung:** `on`, `open`, `home`, `true` sind EIN; `off`,
`closed`, `not_home`, `false` sind AUS. Cover und Ventile werden zu
Doppelmeldungen: offen = EIN, geschlossen = AUS, öffnet/schließt =
Zwischenstellung, alles andere = gestört + ungültig. `unavailable` oder eine
fehlende Entität wird als ungültig (IV) gesendet, `unknown` als nicht
aktuell (NT).

**Standard-Services:** `turn_on`/`turn_off`; Cover `open_cover`/`close_cover`;
Ventile `open_valve`/`close_valve`; Buttons `press`; Szenen und Skripte
`turn_on`; Stufenstellbefehl auf `input_number`/`counter`:
`increment`/`decrement`; Sollwerte auf `number`/`input_number`: `set_value`,
auf `climate`/`water_heater`: `set_temperature`.

Die Bestätigung (ACT_CON) wird gesendet, wenn der Service-Aufruf
zurückkehrt; sie ist negativ, wenn der Service fehlschlägt, nicht existiert
oder länger als 30 s braucht.

### Import und Export

Dateien werden im Konfigurationsverzeichnis von Home Assistant gelesen und
geschrieben. Das Format ergibt sich aus der Endung (`.yaml`, `.yml`, `.csv`).
Ein Import wird nur übernommen, wenn alle Zeilen gültig sind; sonst werden
alle fehlerhaften Zeilen gemeldet und nichts geändert.

```yaml
datapoints:
  - ioa: 100
    type_id: M_SP_NA_1
    entity_id: binary_sensor.tuer
    timestamp: true
  - ioa: 200
    type_id: M_ME_NC_1
    entity_id: sensor.trafo_leistung
    scale: 0.001
    deadband_abs: 0.5
  - ioa: 500
    type_id: C_DC_NA_1
    entity_id: cover.tor
    select_before_operate: true
    feedback_ioa: 201
```

In CSV enthält die Kopfzeile die Feldnamen; leere Zellen bedeuten
„Standard“, `service_data` ist ein JSON-Objekt.

Services (auch in Automationen nutzbar):

```yaml
action: iec104.import_datapoints
data:
  config_entry_id: <eintrag>
  path: iec104/datapoints.yaml
  replace: true   # false: nach IOA zusammenführen
```

```yaml
action: iec104.export_datapoints
data:
  config_entry_id: <eintrag>
  path: iec104/datapoints.csv
```

## Hinweise zur SCADA-Konfiguration

- Generalabfrage und zyklische Daten verwenden die Typen **ohne**
  Zeitstempel (1, 3, 9, 11, 13). Punkte mit `timestamp: true` senden
  spontane Änderungen mit dem Typ mit Zeitstempel (30, 31, 34, 35, 36).
  Manche SCADA-Systeme ordnen Punkte nach Typ zu; solche Punkte dort mit
  dem Typ mit Zeitstempel anlegen.
- Das Initialisierungsende (M_EI_NA_1, Ursache 0) wird nach dem ersten
  STARTDT jeder Verbindung gesendet.
- Ereignisse, die das SCADA beim Verbindungsabbruch noch nicht quittiert
  hat, werden bei der nächsten Verbindung mit ihrem ursprünglichen
  Zeitstempel erneut gesendet. Doppelte Ereignisse sind möglich.
- Befehle mit gesetztem Test-Bit werden nie ausgeführt und negativ
  bestätigt.

## Diagnose

Die Integration legt je Server ein Gerät mit Diagnose-Entitäten an: SCADA
verbunden, Clients, empfangene/gesendete I-Frames, gepufferte Ereignisse,
Pufferüberläufe, ausgeführte/fehlgeschlagene Befehle, letzter Fehler
(Verbindung oder fehlgeschlagener Befehl) und
Uhrzeitabweichung (aus der Uhrzeitsynchronisation). *Diagnose
herunterladen* an der Integration liefert die Konfiguration (Adressen
geschwärzt) und die Protokollzähler.

## Einschränkungen (v0.1)

Nicht unterstützt: Client-Modus (Leitstelle), TLS (IEC 62351-3),
Zählwerte, Bitmuster, Stufenstellungsmeldungen, Gruppenabfrage,
Lesebefehl, Dateiübertragung, Speicherung des Ereignispuffers über
Neustarts. Redundanzgruppen sind noch nicht in der Oberfläche einstellbar
(eine Gruppe).

## Entwicklung

Siehe [CONTRIBUTING.md](CONTRIBUTING.md); `dev/docker-compose.yml` startet
ein lokales Home Assistant mit Test-Entitäten. Entwurf und Entscheidungen:
[docs/PLAN.md](docs/PLAN.md), [docs/DECISIONS.md](docs/DECISIONS.md).

## Lizenz

MIT
