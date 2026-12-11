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

## Anwendungsfälle

- Zustände eines Gebäudes oder einer Anlage aus Home Assistant in einem
  vorhandenen Leitsystem anzeigen: Türen, Alarme, Zähler, Temperaturen.
- Geräte in Home Assistant von einer Leitstelle aus schalten und stellen:
  Pumpen, Licht, Rollos, Heizungssollwerte, Szenen.
- Einen Standort mit Home Assistant ohne zusätzliches Hardware-Gateway an
  das Leitsystem eines Versorgers oder Facility-Managers anbinden.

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
3. Über **Konfigurieren** an der Integration öffnest du das Menü. Es zeigt,
   wie viele Datenpunkte es gibt und welche IOAs belegt sind.

### Entitäten hinzufügen

Unter **Entitäten hinzufügen** wählst du Entitäten, ganze Geräte oder
Bereiche. Jede Entität erhält automatisch passende Datenpunkte; Befehle
werden mit ihrer Meldung verknüpft (Rückmeldung). Eine Vorschau zeigt jeden
vorgeschlagenen Datenpunkt mit Typ und IOA, bevor etwas gespeichert wird.
Wähle **Übernehmen** oder **Einzeln anpassen**, um Seite für Seite durch
die Datenpunkte zu gehen.

| Entität | Überwachung | Befehl / Sollwert |
|---|---|---|
| `binary_sensor`, `device_tracker`, `person` | Einzelmeldung | – |
| `switch`, `light`, `fan`, `input_boolean`, `siren`, `automation` | Einzelmeldung | Einzelbefehl (turn_on/off) |
| `cover`, `valve` | Doppelmeldung | Doppelbefehl (open/close) |
| `button`, `input_button`, `scene`, `script` | – | Einzelbefehl |
| `sensor` mit Zahlen | Messwert | – |
| `number`, `input_number` | Messwert | Sollwert (set_value) |
| `climate`, `water_heater` | Messwerte der Ist- und der Solltemperatur | Sollwert (set_temperature) |
| dimmbares `light` (optional) | + Helligkeit in % | + Sollwert (brightness_pct) |

Andere Entitäten (zum Beispiel Text-Sensoren oder Schlösser) werden als
nicht unterstützt angezeigt. Mit **Einzelnen Datenpunkt hinzufügen
(Experte)** ordnest du jede Entität mit jedem Typ zu, zum Beispiel einen
Stufenstellbefehl oder ein Attribut.

Die IOAs kommen aus den **Adress- und Standardeinstellungen**: Neue
Meldungen beginnen bei 1, Messwerte bei 10001, Befehle bei 20001 und
Sollwerte bei 30001; jeder Datenpunkt erhält die nächste freie Adresse
seines Bereichs. Dort wählst du auch das Format der Messwerte (Standard
Gleitkomma; skaliert oder normiert) und ob Änderungen mit Zeitstempel
gesendet werden (Standard: an). Ist ein Bereich voll, markiert die Vorschau
die IOA mit ⚠️.

### Bearbeiten und entfernen

**Entität oder Datenpunkt bearbeiten** zeigt die Seiten aller Datenpunkte
einer Entität oder eines einzelnen Datenpunkts. Jede Seite zeigt IOA, Typ
und die wichtigsten Optionen; Übertragung, Skalierung, Ausführung, Dienste
und Erweitertes liegen in aufklappbaren Abschnitten. Dienste werden als
Liste der Dienste der Domäne angeboten und beim Speichern geprüft. Legst du
eine Meldung auf eine neue IOA, folgen die Befehle, die darauf
zurückmelden.

**Entitäten oder Datenpunkte entfernen** entfernt alle Datenpunkte von
Entitäten oder einzelne Datenpunkte.

### Weitere Menüpunkte

- **Verbindungseinstellungen:** Bind-Adresse, k, w, t1–t3, erlaubte
  Clients (IPs oder CIDR-Netze), maximale Verbindungen, Zeitstempel in
  Ortszeit, Initialisierungsende, Offset der Uhrzeitsynchronisation,
  Ablehnung von Befehlen mit Qualifier, Anwahl-Timeout.
- **Datenpunktliste anzeigen:** eine Tabelle aller Datenpunkte mit Typ,
  Entität, Rückmeldung und einer Markierung für fehlende Entitäten (bis zu
  200 Zeilen; für die vollständige Liste exportieren).
- **Datenpunkte importieren / exportieren** (YAML oder CSV, siehe unten).

### Serveradresse ändern

**Neu konfigurieren** an der Integration (Drei-Punkte-Menü) ändert TCP-Port,
gemeinsame Adresse und Bind-Adresse. Ein neuer Port wird vor der Übernahme
geprüft. Der Server startet neu; verbundene Leitsysteme verbinden sich neu.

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

Im Menü lädst du eine Datei hoch oder gibst eine im Konfigurationsverzeichnis
von Home Assistant an; Exporte werden dort geschrieben. Das Format ergibt
sich aus der Endung (`.yaml`, `.yml`, `.csv`). Ein Import wird zuerst
vollständig geprüft: Ist eine Zeile fehlerhaft, werden die ersten Fehler
angezeigt und nichts geändert. Sonst zeigt eine Vorschau, wie viele
Datenpunkte neu, geändert und entfernt sind, und gespeichert wird erst mit
**Übernehmen**. Die Dienste `iec104.import_datapoints` und
`iec104.export_datapoints` arbeiten mit Pfaden im Konfigurationsverzeichnis
und übernehmen den Import direkt.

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

## Wie Daten aktualisiert werden

Die Integration arbeitet ereignisgesteuert. Eine Zustandsänderung einer
zugeordneten Entität wird sofort an verbundene Leitsysteme gesendet (spontan,
Ursache 3), unter Beachtung des Totbands; zyklische Datenpunkte zusätzlich
in ihrem Intervall. Solange kein Leitsystem verbunden ist, werden Ereignisse
gepuffert. Befehle des Leitsystems rufen den eingestellten Dienst direkt
auf. Die Diagnose-Entitäten lesen den Serverzustand alle 30 Sekunden; sie
erzeugen keinen Netzwerkverkehr.

## Diagnose

Die Integration legt je Server ein Gerät mit Diagnose-Entitäten an: SCADA
verbunden, Clients, empfangene/gesendete I-Frames, gepufferte Ereignisse,
Pufferüberläufe, ausgeführte/fehlgeschlagene Befehle, letzter Fehler
(Verbindung oder fehlgeschlagener Befehl) und
Uhrzeitabweichung (aus der Uhrzeitsynchronisation). Die I-Frame-Zähler und
die Uhrzeitabweichung sind standardmäßig deaktiviert; aktiviere sie bei
Bedarf auf der Geräteseite. *Diagnose herunterladen* an der Integration
liefert die Konfiguration (Adressen geschwärzt) und die Protokollzähler.

## Fehlerbehebung

- **„Der Port kann nicht verwendet werden“ bei der Einrichtung:** Ein
  anderes Programm (oder ein anderer Server-Eintrag) lauscht auf dem Port,
  oder Ports unter 1024 sind nicht erlaubt. Wähle einen anderen Port, zum
  Beispiel 2404 oder 2405.
- **Die Integration zeigt „Einrichtung wird wiederholt“:** Der Port war
  nach einem Neustart nicht verfügbar. Gib den Port frei oder ändere ihn
  mit *Neu konfigurieren*.
- **Das Leitsystem kann sich nicht verbinden:** Prüfe die Firewall des
  Rechners und in den Verbindungseinstellungen die erlaubten Clients und
  die maximale Zahl der Verbindungen. *Letzter Fehler* zeigt abgewiesene
  Verbindungen.
- **Werte kommen als ungültig (IV) an:** Die Entität ist nicht verfügbar,
  fehlt oder liefert keine Zahl. Eine fehlende Entität erzeugt außerdem eine
  Reparaturmeldung.
- **Befehle werden negativ beantwortet:** *Letzter Fehler* nennt die
  Ursache, zum Beispiel einen nicht vorhandenen Dienst oder eine
  abgelaufene Anwahl. Prüfe die Dienste auf der Datenpunkt-Seite.
- Für Details aktiviere das Debug-Logging für `custom_components.iec104`
  und lade die Diagnose herunter.

## Entfernen

1. Einstellungen → Geräte & Dienste → *IEC 60870-5-104* → Drei-Punkte-Menü
   des Servers → **Löschen**. Der Server stoppt, und seine gespeicherten
   Datenpunkte werden gelöscht. Exportiere sie vorher, wenn du sie behalten
   möchtest.
2. Um die Integration selbst zu entfernen, entferne sie in HACS (oder
   lösche `custom_components/iec104`) und starte Home Assistant neu.

## Bekannte Einschränkungen

Nicht unterstützt: Client-Modus (Leitstelle), TLS (IEC 62351-3),
Zählwerte, Bitmuster, Stufenstellungsmeldungen, Gruppenabfrage,
Lesebefehl, Dateiübertragung, Speicherung des Ereignispuffers über
Neustarts. Redundanzgruppen sind noch nicht in der Oberfläche einstellbar
(eine Gruppe). Der Messwert der Helligkeit eines Lichts ist ungültig,
solange das Licht aus ist.

## Entwicklung

Siehe [CONTRIBUTING.md](CONTRIBUTING.md); `dev/docker-compose.yml` startet
ein lokales Home Assistant mit Test-Entitäten. Entwurf und Entscheidungen:
[docs/PLAN.md](docs/PLAN.md), [docs/DECISIONS.md](docs/DECISIONS.md).

## Lizenz

MIT
