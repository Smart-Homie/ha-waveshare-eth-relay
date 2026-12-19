# SPEC – Home-Assistant-Integration „Waveshare ETH Relay“

Version 1.1 · Stand 19.12.2026 · verbindliche Vorgabe für die Implementierung

- Repository: `ha-waveshare-eth-relay` (öffentlich, GitHub, Installation über HACS)
- Integrations-Domain: `waveshare_eth_relay`
- Ursprung: abgeleitet von `InnovoDeveloper/innovo-ha-waveshare-modbus` (MIT); Lizenzhinweis bleibt erhalten
- Zielhardware: Waveshare **Modbus POE ETH Relay (C)** (8 Relais, 8 Digitaleingänge, Dual-Ethernet, PoE)

---

## 1. Zweck und Leitprinzipien

Die Integration steuert die 8 Relais und liest die 8 Eingänge des Moduls. Primärer Anwendungsfall sind **elektrische Türöffner**, die nur kurz bestromt werden dürfen. Daraus folgen diese Prinzipien, **in dieser Rangfolge**:

1. **Kein Dauer-Ein für Impuls- und Türöffner-Kanäle.** Die Zeitbegrenzung erfolgt ausschließlich im Modul (Flash-on-Befehl). Die Integration darf an solche Kanäle niemals einen normalen Ein-, Umschalt- oder Sammelbefehl senden. Das wird **in der Protokollschicht erzwungen**, nicht nur in den Entitäten.
2. **Konfiguration ist nicht über Entitäten änderbar.** Nutzungsart, Dauer, Sperrgruppen usw. liegen ausschließlich in den Optionen des Konfigurationseintrags. Automationen und Dashboards können sie nicht verändern.
3. **Fehler sind sichtbar.** Fehlgeschlagene Befehle lösen eine Fehlermeldung aus (`HomeAssistantError`), Abweichungen einen Reparaturhinweis. Nichts schlägt still fehl.
4. **Home Assistant wird nicht belastet.** Vollständig asynchron, keine blockierende Ein-/Ausgabe in der Ereignisschleife, eine dauerhafte Verbindung, gebündelte Abfrage.

---

## 2. Protokoll-Referenz (Modul)

### 2.1 Transport
- Modbus **RTU über TCP** (Rohframes inkl. CRC16 im TCP-Strom), Modul im Modus *TCP Server*, Port **4196** (Standard), Geräteadresse fest **0x01**.
- Serielle Parameter des Moduls (115200 8N1) nicht anfassen.
- Pro Verbindung immer **nur eine Anfrage gleichzeitig** (Request → Response, dann nächste Anfrage).

### 2.2 Register und Befehle

| Adresse | FC | Bedeutung | Werte |
|---|---|---|---|
| 0x0000–0x0007 | 01 / 05 / 0F | Relais 1–8 | 0xFF00 an, 0x0000 aus, 0x5500 umschalten |
| 0x00FF | 05 | alle Relais | **wird von der Integration nie verwendet** |
| 0x0100–0x0107 | 05 / 0F | Relais 1–8 umschalten | **wird nie verwendet** |
| 0x01FF | 05 | alle umschalten | **wird nie verwendet** |
| 0x0200–0x0207 | 05 | Flash on (Impuls) | Wert = Dauer in 100 ms, 1–0x7FFF |
| 0x0400–0x0407 | 05 | Flash off | wird in v1 nicht verwendet |
| 0x0000–0x0007 | 02 | Eingänge 1–8 | Bit je Eingang |
| 0x1000–0x1007 | 03 / 06 / 10 | Steuermodus Relais 1–8 | 0 normal, 1 Kopplung, 2 Umschalten, 3 Flanke |
| 0x4000 | 03 | Geräteadresse | |
| 0x8000 | 03 | Firmware | Wert/100 → „V1.00“ |

Wichtig: Der Steuermodus koppelt Relais X **nur an Eingang X** (gleicher Index).

### 2.3 Antwortprüfung (verbindlich)
Jede Antwort wird geprüft auf:
- CRC16 korrekt
- Geräteadresse = 0x01
- Funktionscode = Anfrage oder Anfrage | 0x80 (Ausnahme → Fehler mit Ausnahmecode)
- FC 05/06: Antwort ist exaktes Echo der Anfrage
- FC 01/02/03: Bytezahl passt zur angefragten Anzahl
- Frame vollständig (Länge aus Header ableiten, Teilempfang puffern, Timeout pro Anfrage: 2 s)

Das Echo-Verhalten bei FC 05/06 (insbesondere Flash-on an 0x0200+) wird bei der Inbetriebnahme am echten Modul geprüft (Abschnitt 10, Punkt 7). Bis dahin gilt die Prüfung wie oben beschrieben.

---

## 3. Architektur

```
custom_components/waveshare_eth_relay/
  __init__.py          Setup/Unload, Plattformen, Start-Sicherung
  manifest.json
  const.py
  protocol.py          Frames, CRC, Antwortprüfung (rein, ohne I/O, voll testbar)
  client.py            asyncio-TCP-Client: dauerhafte Verbindung, Reconnect, Request-Lock
  guard.py             Sicherheitsfilter: verbietet unzulässige Befehle je Kanal-Konfiguration
  coordinator.py       DataUpdateCoordinator: Relais + Eingänge + (zyklisch) Steuermodi
  interlock.py         Sperrgruppen
  watchdog.py          Überwachung Impuls-/Türöffner-Kanäle
  config_flow.py       Einrichtung + Optionsdialog
  entity.py            Basisklasse (device_info, availability)
  button.py lock.py switch.py binary_sensor.py event.py sensor.py
  diagnostics.py       Diagnose-Download (ohne sensible Daten)
  repairs.py
  strings.json
  translations/de.json translations/en.json
tests/ ...
```

### 3.1 Client (`client.py`)
- Eine dauerhafte TCP-Verbindung je Konfigurationseintrag, `asyncio.open_connection`.
- `asyncio.Lock` serialisiert alle Anfragen.
- Bei Verbindungsfehler: Verbindung schließen, Reconnect mit Backoff (1 s, 2 s, 5 s, 10 s, max 30 s).
- **Alle Schreibbefehle laufen durch `guard.py`.** Der Client bietet nach außen nur fachliche Methoden an (`pulse(channel, ticks)`, `set_switch(channel, on)`, `set_control_mode(channel, mode)`, `force_off(channel)`), keine generische Methode „schreibe beliebigen Coil“.

### 3.2 Sicherheitsfilter (`guard.py`)
- Kennt die aktuelle Kanal-Konfiguration.
- **Erlaubt** für Impuls/Türöffner-Kanäle: FC05 an 0x0200+ch mit 1 ≤ Wert ≤ 0x7FFF; FC05 0x0000 an 0x0000+ch (Aus); FC06 Wert 0 an 0x1000+ch (Modus normal).
- **Erlaubt** für Schalter-Kanäle: FC05 0xFF00/0x0000 an 0x0000+ch; FC06 Wert 0–3 an 0x1000+ch.
- **Verboten immer:** 0x00FF, 0x0100–0x01FF, 0x0400+, FC0F, FC10, 0x5500.
- **Verboten** für deaktivierte Kanäle: jeder Schreibbefehl außer Aus.
- Verstoß → `SafetyViolation` (Programmierfehler, wird geloggt und als Fehler gemeldet, Befehl wird nicht gesendet).

### 3.3 Coordinator
- Abfrageintervall einstellbar 0,25–10 s, Standard 1 s.
- Pro Durchlauf: FC01 (8 Coils) + FC02 (8 Eingänge). Alle 30 s zusätzlich FC03 0x1000 (8 Register).
- Während ein Impuls läuft: Intervall temporär 0,25 s bis zum Ende des Impulses + 1 s, höchstens jedoch 30 s ab Senden des Impulses; danach gilt das normale Intervall.
- Nach 3 fehlgeschlagenen Durchläufen → Entitäten `unavailable`.

---

## 4. Konfiguration

### 4.1 Einrichtung (Config Flow)
- Felder: Host/IP, Port (4196), Gerätename.
- Prüfung: Verbindung + Lesen von 0x8000 (Firmware). Fehler → Formularfehler `cannot_connect` / `invalid_response`.
- `unique_id`: MAC-Adresse ist über Modbus nicht lesbar → Host als `unique_id`; Reconfigure-Flow zum Ändern der IP anbieten. Reconfigure setzt die `unique_id` auf den neuen Host; ist dieser Host bereits in einem anderen Eintrag konfiguriert, wird der Flow abgebrochen (`already_configured`).

### 4.2 Optionsdialog (Menü)
1. **Allgemein:** Abfrageintervall
2. **Relaiskanäle 1–8** (je Kanal ein Unterformular)
3. **Eingänge 1–8** (je Eingang ein Unterformular)
4. **Sperrgruppen 1–4:** Pause nach Impuls (0–10 s, Standard 1 s)

**Relaiskanal:**

| Feld | Werte | Standard |
|---|---|---|
| Name | Text | „Relais X“ |
| Nutzungsart | deaktiviert / Impuls / Türöffner / Schalter | deaktiviert |
| Impulsdauer (Impuls/Türöffner) | 0,1–3276,7 s, Schritt 0,1 | 1,0 s |
| Sperrgruppe | keine / 1 / 2 / 3 / 4 | keine |
| Auslösung durch Eingang (Impuls/Türöffner) | keiner / Eingang 1–8 + Flanke steigend/fallend | keiner |
| Kopplung im Modul (nur Schalter) | normal / Kopplung / Umschalten / Flanke (immer mit Eingang gleicher Nummer) | normal |

Validierungen:
- Wechsel auf **Schalter**: Warnseite „Dieser Kanal hat keine Zeitbegrenzung“ mit Pflicht-Bestätigung.
- **Türöffner** mit Dauer > 5 s: Warnseite mit Pflicht-Bestätigung.
- Auslösung durch einen Eingang, der deaktiviert ist → Fehler.
- Schalter mit Kopplung im Modul = **Kopplung** (1): Hinweis im Formular, dass das Relais dann nur vom Eingang gesteuert wird und keine Schalt-Entität angelegt wird (nur Zustandsanzeige).
- Schalter in einer Sperrgruppe: Kopplung im Modul muss **normal** sein, sonst Fehler.
- Dauer → Ticks: `round(s * 10)`, geklemmt auf 1–32767.

**Eingang:**

| Feld | Werte | Standard |
|---|---|---|
| aktiv | ja/nein | nein |
| Name | Text | „Eingang X“ |
| Gerätetyp | keiner / Tür / Fenster / Öffnung / Bewegung / Taster | keiner |
| invertiert | ja/nein | nein |

Optionsänderungen → Integration wird neu geladen (inkl. Start-Sicherung, Abschnitt 6).

---

## 5. Entitäten

Alle mit `has_entity_name = True`, `translation_key`, stabiler `unique_id` = `{entry_id}_{typ}_{index}`.

| Entität | Plattform | Bedingung | Verhalten |
|---|---|---|---|
| Kanal X | `button` | Impuls oder Türöffner | `press` → Impuls (Abschnitt 6.1) |
| Kanal X | `lock` | Türöffner | Zustand stets `locked`, während des Impulses `open`; `open` → Impuls; `lock`/`unlock` → `HomeAssistantError` „nicht unterstützt“ (`supported_features = OPEN`). Kein Code. |
| Kanal X | `switch` | Schalter, Kopplung im Modul ≠ Kopplung (1) | Ein/Aus, Zustand aus Coil-Abfrage |
| Kanal X Zustand | `binary_sensor` | Kanal aktiv | Relais angezogen ja/nein (Coil) |
| Eingang X | `binary_sensor` | Eingang aktiv | Gerätetyp und Invertierung laut Option |
| Eingang X | `event` | Eingang aktiv | Ereignistypen `pressed` (aktiv) / `released` (inaktiv), nach Invertierung |
| Verbindung | `binary_sensor` (Diagnose, `connectivity`) | immer | |
| Firmware | `sensor` (Diagnose) | immer | |
| Kanal X Steuermodus | `sensor` (Diagnose, standardmäßig deaktiviert) | Kanal aktiv | normal/Kopplung/Umschalten/Flanke |
| Kommunikationsfehler | `sensor` (Diagnose) | immer | Zähler seit Start, Attribut `last_error` + Zeitpunkt |

`device_info`: Hersteller Waveshare, Modell „Modbus POE ETH Relay (C)“, `sw_version` = Firmware, `configuration_url` = `http://<host>`.

Keine Dienste (`services.yaml`) in v1.

---

## 6. Verhalten

### 6.1 Impuls (Impuls- und Türöffner-Kanäle)
1. Kanalsperre und ggf. Sperrgruppe belegen (6.2). Timeout 10 s → `HomeAssistantError` „Kanal oder Sperrgruppe belegt“.
2. `client.pulse(ch, ticks)` → FC05 an 0x0200+ch.
3. Antwort ungültig oder Timeout → `HomeAssistantError`, Sperre freigeben.
4. Erfolgreich: Coordinator auf schnelles Intervall; Sperre bleibt bis Impulsdauer + Gruppenpause belegt.
5. Ein erneuter Impuls auf demselben Kanal während eines laufenden Impulses wartet über Button oder Lock wie jeder andere Aufruf auf die Sperre (kein Nachtriggern, keine Verlängerung). Bei Auslösung durch einen Eingang wird er dagegen verworfen (6.5).

### 6.2 Sperrgruppen
- Je Gruppe ein Belegt-Zustand.
- Impuls belegt die Gruppe für Dauer + Pause.
- Schalter-Kanal in einer Gruppe: belegt die Gruppe, solange er an ist; Einschalten wartet (max. 10 s) auf eine freie Gruppe.
- Jeder Impuls- und Türöffner-Kanal hat zusätzlich eine implizite eigene **Kanalsperre**, auch ohne Sperrgruppe. Ein Impuls belegt sie für die Impulsdauer (ohne Pause).
- Schalter-Kanäle ohne Gruppe: keine Sperre.
- Schalter-Kanäle in einer Gruppe dürfen nur den Steuermodus normal haben (4.2), weil das Modul in den anderen Modi an der Sperre vorbei schaltet.

### 6.3 Überwachung (Watchdog)
- Gilt für Impuls- und Türöffner-Kanäle.
- Ein Impuls der Integration gilt als laufend vom Senden des Befehls bis Impulsdauer + Abfrageintervall + 1 s.
- Kanal „an“, ohne dass ein Impuls der Integration läuft, **oder** länger an als Impulsdauer + Abfrageintervall + 1 s → sofort `force_off(ch)`.
- Zusätzlich: Reparaturhinweis (`issue_id = watchdog_{entry}_{ch}`, Schweregrad *error*, behebbar durch Bestätigen) und Ereignis auf dem Bus `waveshare_eth_relay_watchdog` mit `entry_id`, `channel`, `name`, `on_duration`.

### 6.4 Start-Sicherung
Beim Laden der Integration, **bevor** Entitäten verfügbar werden:
1. Coils lesen. Impuls-/Türöffner-Kanäle, die an sind → `force_off`, Warnung im Log.
2. Steuermodi lesen. Impuls-/Türöffner-Kanäle ≠ normal → auf normal setzen und zurücklesen. Schalter-Kanäle auf den konfigurierten Modus setzen und zurücklesen.
3. Sind mehrere Schalter-Kanäle derselben Sperrgruppe an → alle per `force_off` aus, Reparaturhinweis `group_conflict_{entry}_{group}` (Schweregrad *warning*).
4. Deaktivierte Kanäle werden nicht angefasst. Ist ein deaktivierter Kanal an oder hat er Steuermodus ≠ normal → Reparaturhinweis `disabled_channel_{entry}_{ch}` (Schweregrad *warning*), kein Schreibbefehl.
5. Alle 30 s erneut prüfen. Abweichung → korrigieren + Reparaturhinweis `mode_drift_{entry}_{ch}`; für deaktivierte Kanäle gilt Punkt 4.

### 6.5 Auslösung durch Eingänge (Impuls/Türöffner)
- Konfigurierte Flanke am Eingang (nach Coordinator-Abfrage erkannt) → Impuls wie 6.1.
- Flanken während eines laufenden Impulses desselben Kanals werden verworfen (nicht gepuffert).
- Funktioniert nur, solange Home Assistant läuft (in README dokumentieren).

---

## 7. Nicht-funktionale Anforderungen
- HA-Mindestversion **2026.12.0** in `hacs.json` und `manifest.json`; getestet wird mit HA 2026.12.2 und Python 3.14.
- Keine zusätzlichen Python-Abhängigkeiten (`requirements: []`).
- `ruff` (Format + Lint), `mypy --strict` für `protocol.py`, `guard.py`, `interlock.py`, `watchdog.py`.
- Diagnose-Download: Host/IP wird maskiert. Namen aus den Optionen müssen nicht maskiert werden.
- Übersetzungen vollständig in Deutsch und Englisch.

---

## 8. Tests (Pflicht)
Framework: `pytest-homeassistant-custom-component`, simuliertes Modul (asyncio-TCP-Server im Test, der das Protokoll inkl. Flash-Timer nachbildet).

Mindestens:
- CRC/Frames: bekannte Vektoren, z. B. `01 05 02 00 00 07` → CRC `8D B0`.
- Antwortprüfung: falsche CRC, Teilframes, Ausnahmeantworten, fehlendes Echo.
- **Guard:** jeder verbotene Befehl je Nutzungsart wird abgelehnt und nicht gesendet (parametrisiert über alle Adressen/Werte).
- Impuls: richtige Ticks, Fehler bei Timeout, keine Verlängerung bei Doppelauslösung.
- Sperrgruppen: niemals zwei Kanäle einer Gruppe gleichzeitig an, Timeout-Fehler.
- Watchdog: Fremd-Ein wird abgeschaltet, Reparaturhinweis + Ereignis.
- Start-Sicherung: Kanäle an → aus, Modus-Drift → korrigiert.
- Config/Options Flow inkl. Warnseiten.
- Reconnect nach Verbindungsabbruch.

Abdeckung: ≥ 95 % für `protocol.py`, `guard.py`, `interlock.py`, `watchdog.py`; ≥ 85 % gesamt.

---

## 9. Repository und Auslieferung
- `hacs.json`, `README.md` (DE + EN, inkl. Sicherheitshinweisen und Hinweis auf fehlende Authentifizierung von Port 4196), `CHANGELOG.md`, `LICENSE` (MIT, Ursprung genannt).
- GitHub Actions: `hassfest`, HACS-Validierung, `pytest`, `ruff`, `mypy` (Umfang laut Abschnitt 7).
- Diese Spezifikation liegt im Repository unter `docs/SPEC.md`.
- Versionierung SemVer, Releases als GitHub-Tags (HACS nutzt Releases).

---

## 10. Am echten Modul zu prüfen (Inbetriebnahme)
Vor Release 1.0 empirisch klären und Ergebnis im README dokumentieren.
Vorbedingung: Kein anderer Client (z. B. ein anderes Home Assistant) spricht mit dem Modul; das bestätigt der Nutzer vor den Prüfungen.
1. Hält das Modul eine **dauerhafte** TCP-Verbindung stabil? Was passiert bei zwei gleichzeitigen Clients?
2. Was passiert mit einem laufenden Impuls, wenn währenddessen „Aus“ gesendet wird?
3. Relaiszustand nach Stromausfall / PoE-Neustart?
4. Bleibt der Steuermodus (0x1000+) über einen Neustart erhalten?
5. Tatsächliche Impulsdauer messen (Abweichung zur Vorgabe).
6. Antwortzeiten, damit Timeout und Abfrageintervall passen.
7. Antwortet das Modul auf FC 05 (inkl. Flash-on 0x0200+) und FC 06 mit exaktem Echo der Anfrage (Abschnitt 2.3)?

---

## 11. Bewusste Grenzen
- Port 4196 hat keine Authentifizierung. Andere Geräte im Netz können Befehle senden. Die Überwachung (6.3) erkennt und beendet Fremd-Ein, verhindert es aber nicht. Echte Ausfallsicherheit für Türöffner gibt nur eine **Zeitbegrenzung in der Hardware** (Zeitrelais, einschaltwischend).
- Auslösung von Impuls-Kanälen durch Eingänge benötigt laufendes Home Assistant.

---

## 12. Änderungshistorie

| Version | Datum | Änderung |
|---|---|---|
| 1.0 | 19.12.2026 | Erstfassung |
| 1.1 | 19.12.2026 | Klärungen F1–F15 eingearbeitet (siehe unten) |

Änderungen in 1.1:
- F1: Schalter mit Steuermodus Kopplung (1) → keine `switch`-Entität, nur Zustandsanzeige; Hinweis im Optionsdialog (4.2, 5).
- F2: Schalter in einer Sperrgruppe nur mit Steuermodus normal, sonst Validierungsfehler (4.2, 6.2).
- F3: Implizite Kanalsperre je Impuls-/Türöffner-Kanal für die Impulsdauer, auch ohne Sperrgruppe (6.1, 6.2).
- F4: Eingangsauslösung verwirft Flanken während eines laufenden Impulses desselben Kanals; Button/Lock warten (6.1, 6.5).
- F5: Deaktivierte Kanäle werden nicht angefasst; an oder Modus ≠ normal → Reparaturhinweis `disabled_channel_{entry}_{ch}` (*warning*) (6.4).
- F6: Mehrere Schalter derselben Sperrgruppe beim Start an → alle aus + Reparaturhinweis `group_conflict_{entry}_{group}` (*warning*) (6.4).
- F7: Definition „Impuls läuft“: vom Senden bis Dauer + Abfrageintervall + 1 s (6.3).
- F8: Reconfigure aktualisiert die `unique_id`; Abbruch bei bereits konfiguriertem Host (4.1).
- F9: Diagnose: nur Host maskieren; Formulierung korrigiert (7).
- F10: `mypy` in der CI (9).
- F11: HA-Mindestversion 2026.12.0, getestet mit 2026.12.2 (7).
- F12: Schnelles Abfrageintervall während eines Impulses höchstens 30 s (3.3).
- F13: Inbetriebnahme-Prüfungen erst nach Bestätigung, dass kein anderer Client verbunden ist (10).
- F14: Spezifikation liegt unter `docs/SPEC.md` (9).
- F15: Echo-Verhalten FC 05/06 wird am echten Modul geprüft, bis dahin gilt 2.3 (2.3, 10).
