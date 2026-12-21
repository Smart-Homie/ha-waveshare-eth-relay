# Waveshare ETH Relay – Home Assistant

[Deutsch](#deutsch) · [English](#english)

Custom integration for the **Waveshare Modbus POE ETH Relay (C)** (8 relays, 8 digital inputs) with a focus on **electric door openers**: pulse channels can never be switched on permanently by this integration.

---

## Deutsch

### Wofür?
Die Integration steuert die 8 Relais und liest die 8 Eingänge des Moduls über Modbus RTU über TCP (Port 4196). Der Hauptanwendungsfall sind elektrische Türöffner, die nur kurz bestromt werden dürfen.

### ⚠️ Sicherheitshinweise – bitte vor der Installation lesen
- **Port 4196 hat keine Authentifizierung.** Jedes Gerät im selben Netz kann dem Modul Befehle senden, auch „Dauer-Ein“. Die Integration erkennt ein fremdes Einschalten eines Impuls-/Türöffner-Kanals bei der nächsten Abfrage, schaltet ihn ab und meldet es (Reparaturhinweis und Ereignis). Verhindern kann sie es nicht.
  - Modul in ein eigenes, abgeschottetes Netz (VLAN) legen, Zugriff per Firewall nur von Home Assistant erlauben.
- **Echte Ausfallsicherheit gibt nur Hardware.** Für Türöffner gehört ein **Zeitrelais (einschaltwischend)** oder ein Türöffner mit eigener Einschaltdauerbegrenzung zwischen Modul und Türöffner. Die Integration ist eine zusätzliche Schicht, kein Ersatz.
- **Nur ein Client je Modul.** Das Modul verteilt Antworten an alle offenen TCP-Verbindungen. Mit einem zweiten Client (zweites Home Assistant, Modbus-Werkzeug, Node-RED …) wären Antworten nicht mehr zuzuordnen. Die Integration erkennt fremde Daten und sendet dann nicht, sondern meldet Kommunikationsfehler. Entferne vorhandene `modbus:`-Konfigurationen für dieses Modul.
- **Auslösung durch Eingänge funktioniert nur, solange Home Assistant läuft.** Kurze Tastendrücke, die zwischen zwei Abfragen beginnen und enden, können verloren gehen (Standardintervall 1 s).
- **Schalter-Kanäle haben keine Zeitbegrenzung.** Verwende sie nicht für Türöffner.

### Funktionsweise
- **Impuls / Türöffner:** Es wird ausschließlich der Flash-on-Befehl des Moduls verwendet; das Modul schaltet selbst nach der eingestellten Zeit ab. Ein normaler Ein-, Umschalt- oder Sammelbefehl an diese Kanäle wird bereits in der Protokollschicht abgelehnt.
- **Sperrgruppen (1–4):** Kanäle einer Gruppe sind nie gleichzeitig an; nach einem Impuls wartet die Gruppe die eingestellte Pause ab. Jeder Impuls-Kanal ist zusätzlich für seine eigene Impulsdauer gesperrt – ein laufender Impuls wird nie verlängert oder neu gestartet. Wartezeit höchstens 10 s, danach Fehlermeldung.
- **Überwachung (Watchdog):** Ist ein Impuls-/Türöffner-Kanal an, ohne dass gerade ein Impuls der Integration läuft (Dauer + Abfrageintervall + 1 s), wird er sofort abgeschaltet. Es entstehen ein Reparaturhinweis und das Ereignis `waveshare_eth_relay_watchdog` (`entry_id`, `channel`, `name`, `on_duration`), auf das Automationen reagieren können.
- **Start-Sicherung:** Beim Start und nach jeder Optionsänderung werden eingeschaltete Impuls-Kanäle abgeschaltet und die Steuermodi des Moduls gesetzt und zurückgelesen, bevor Entitäten bedienbar sind. Gelingt das nicht, bleibt die Integration nicht verfügbar und versucht es erneut.
- **Steuermodi:** Alle 30 s werden die Steuermodi geprüft und Abweichungen korrigiert (Reparaturhinweis). Das Modul speichert sie dauerhaft; zum Schutz seines Speichers schreibt die Integration höchstens 10-mal je Kanal in 24 Stunden. Deaktivierte Kanäle werden nie angefasst, Auffälligkeiten nur gemeldet.

### Installation
1. HACS → Integrationen → ⋮ → Benutzerdefinierte Repositories → `https://github.com/Smart-Homie/ha-waveshare-eth-relay`, Kategorie *Integration*.
2. „Waveshare ETH Relay“ installieren, Home Assistant neu starten.
3. Einstellungen → Geräte & Dienste → Integration hinzufügen → „Waveshare ETH Relay“.

Voraussetzung: Home Assistant **2026.12.0** oder neuer. Das Modul muss als *TCP Server*, Protokoll *Modbus RTU* (nicht Modbus TCP), Geräteadresse 1 eingestellt sein.

### Konfiguration
Bei der Einrichtung: Host/IP, Port (Standard 4196), Gerätename. Es wird nur die Firmware gelesen; die Einrichtung schreibt nichts an das Modul. Die IP lässt sich später über „Neu konfigurieren“ ändern.

Alles Weitere steht in den **Optionen** (nicht über Entitäten änderbar):

| Bereich | Einstellungen |
|---|---|
| Allgemein | Abfrageintervall |
| Relaiskanal 1–8 | Name, Nutzungsart (deaktiviert / Impuls / Türöffner / Schalter), Impulsdauer (0,1–3276,7 s), Sperrgruppe, Auslösung durch Eingang (+ Flanke), Kopplung im Modul (nur Schalter) |
| Eingang 1–8 | aktiv, Name, Gerätetyp, invertiert |
| Sperrgruppen 1–4 | Pause nach Impuls (0–10 s) |

Hinweise:
- Wechsel auf *Schalter* und Türöffner mit mehr als 5 s verlangen eine ausdrückliche Bestätigung.
- *Kopplung* im Modul: Das Relais folgt nur dem Eingang gleicher Nummer; es gibt dann keine Schalt-Entität, nur die Zustandsanzeige.
- Schalter in einer Sperrgruppe müssen die Kopplung *normal* haben.

### Entitäten
| Entität | Wann | Verhalten |
|---|---|---|
| `button` Kanal X | Impuls, Türöffner | Drücken → Impuls |
| `lock` Kanal X | Türöffner | „Öffnen“ → Impuls; während des Impulses `open`, sonst `locked`; Ver-/Entriegeln nicht unterstützt |
| `switch` Kanal X | Schalter (Kopplung ≠ Kopplung) | Ein/Aus |
| `binary_sensor` Kanal X Zustand | Kanal aktiv | Relais angezogen |
| `binary_sensor` / `event` Eingang X | Eingang aktiv | Zustand bzw. Ereignisse `pressed`/`released` |
| Verbindung, Firmware, Kommunikationsfehler | immer | Diagnose |
| Kanal X Steuermodus | Kanal aktiv | Diagnose, standardmäßig deaktiviert |

### Reparaturhinweise
| Hinweis | Bedeutung |
|---|---|
| Watchdog (Fehler) | Ein Impuls-/Türöffner-Kanal war ohne Impuls oder zu lange an und wurde abgeschaltet. |
| Steuermodus geändert | Ein Steuermodus wich von der Konfiguration ab und wurde zurückgesetzt. |
| Deaktivierter Kanal nicht in Ruhe (Warnung) | Ein deaktivierter Kanal ist an oder hat einen Steuermodus ≠ normal. Er wird nicht verändert. |
| Sperrgruppen-Konflikt (Warnung) | Mehrere Schalter einer Gruppe waren gleichzeitig an; sie wurden abgeschaltet. |

### Ergebnisse am echten Modul
Gemessen an Firmware V1.00 (Details: [`docs/hardware-notes.md`](docs/hardware-notes.md)):
- Antwortzeit ≈ 8 ms je Anfrage, ein Abfragezyklus < 20 ms; 2 s Timeout und 1 s Intervall passen gut.
- Eine dauerhafte TCP-Verbindung bleibt stabil (10 min ohne Fehler).
- Zwei gleichzeitige Clients funktionieren **nicht** zuverlässig (siehe oben).
- „Aus“ während eines Impulses schaltet das Relais sofort ab; es geht nicht wieder an.
- Nach einem PoE-Neustart war ein vorher eingeschaltetes Relais **aus**. Der Steuermodus bleibt dagegen gespeichert.
- Impulsdauer auf etwa 5 ms genau. Bei 0,1 s kann der Impuls deutlich kürzer sein; für Türöffner mindestens 0,5 s einstellen.
- FC05 und FC06 werden mit exaktem Echo beantwortet; beim Schreiben des Steuermodus (FC06) fehlten etwa 13 % der Antworten.
- **Steuermodi nicht in schneller Folge schreiben** (auch nicht mit anderer Software): Nach einigen hundert Schreibvorgängen verlor das Testmodul Adresse und Baudrate und musste über den Bootloader wiederhergestellt werden. Anleitung in den Hardware-Notizen.

### Herkunft und Lizenz
Abgeleitet von [InnovoDeveloper/innovo-ha-waveshare-modbus](https://github.com/InnovoDeveloper/innovo-ha-waveshare-modbus) (MIT), weitgehend neu geschrieben. Lizenz: MIT, siehe [LICENSE](LICENSE). Die verbindliche Spezifikation liegt unter [`docs/SPEC.md`](docs/SPEC.md), Auslegungsentscheidungen unter [`docs/DECISIONS.md`](docs/DECISIONS.md).

---

## English

### What is it?
The integration controls the 8 relays and reads the 8 inputs of the module via Modbus RTU over TCP (port 4196). The main use case is electric door openers that must only be energised briefly.

### ⚠️ Safety notes – please read before installing
- **Port 4196 has no authentication.** Any device on the same network can send commands to the module, including "permanently on". The integration detects a foreign switch-on of a pulse/door opener channel at the next poll, switches it off and reports it (repair issue and event). It cannot prevent it.
  - Put the module on a separate network (VLAN) and allow access from Home Assistant only.
- **Only hardware gives real fail-safety.** For door openers, put a **timer relay (single-shot / on-pulse)** or a door opener with its own duty limit between the module and the door opener. The integration is an additional layer, not a replacement.
- **Only one client per module.** The module forwards responses to every open TCP connection. With a second client (another Home Assistant, a Modbus tool, Node-RED …) responses can no longer be matched. The integration detects foreign data, does not send in that case and reports communication errors. Remove any existing `modbus:` configuration for this module.
- **Triggering by inputs only works while Home Assistant is running.** Short presses that start and end between two polls can be missed (default interval 1 s).
- **Switch channels have no time limit.** Do not use them for door openers.

### How it works
- **Pulse / door opener:** only the module's flash-on command is used; the module switches off by itself after the configured time. A plain on, toggle or all-relays command to these channels is rejected in the protocol layer.
- **Interlock groups (1–4):** channels of one group are never on at the same time; after a pulse the group waits for the configured pause. Every pulse channel is also locked for its own pulse duration – a running pulse is never extended or restarted. Callers wait at most 10 s, then get an error.
- **Watchdog:** if a pulse/door opener channel is on while no pulse of the integration is running (duration + polling interval + 1 s), it is switched off immediately. A repair issue and the event `waveshare_eth_relay_watchdog` (`entry_id`, `channel`, `name`, `on_duration`) are created for automations.
- **Start-up safety:** at start and after every options change, pulse channels that are on are switched off and the module's control modes are set and read back before any entity can be used. If that fails, the integration stays unavailable and retries.
- **Control modes:** every 30 s the control modes are checked and deviations corrected (repair issue). The module stores them permanently; to protect its memory the integration writes at most 10 times per channel in 24 hours. Disabled channels are never touched, anomalies are only reported.

### Installation
1. HACS → Integrations → ⋮ → Custom repositories → `https://github.com/Smart-Homie/ha-waveshare-eth-relay`, category *Integration*.
2. Install "Waveshare ETH Relay", restart Home Assistant.
3. Settings → Devices & services → Add integration → "Waveshare ETH Relay".

Requires Home Assistant **2026.12.0** or newer. The module must be set to *TCP Server*, protocol *Modbus RTU* (not Modbus TCP), device address 1.

### Configuration
Setup asks for host/IP, port (default 4196) and device name. Only the firmware is read; setup never writes to the module. The IP can be changed later via "Reconfigure".

Everything else is in the **options** (not changeable through entities):

| Section | Settings |
|---|---|
| General | Polling interval |
| Relay channel 1–8 | Name, usage (disabled / pulse / door opener / switch), pulse duration (0.1–3276.7 s), interlock group, trigger by input (+ edge), coupling in the module (switch only) |
| Input 1–8 | enabled, name, device type, inverted |
| Interlock groups 1–4 | Pause after pulse (0–10 s) |

Notes:
- Changing to *switch* and door openers longer than 5 s require an explicit confirmation.
- *Linkage* coupling in the module: the relay follows the input with the same number only; no switch entity is created then, just the state sensor.
- Switches in an interlock group must use coupling *normal*.

### Entities
| Entity | When | Behaviour |
|---|---|---|
| `button` channel X | pulse, door opener | press → pulse |
| `lock` channel X | door opener | "open" → pulse; `open` during the pulse, otherwise `locked`; lock/unlock not supported |
| `switch` channel X | switch (coupling ≠ linkage) | on/off |
| `binary_sensor` channel X state | channel enabled | relay energised |
| `binary_sensor` / `event` input X | input enabled | state, events `pressed`/`released` |
| Connection, firmware, communication errors | always | diagnostic |
| Channel X control mode | channel enabled | diagnostic, disabled by default |

### Repair issues
| Issue | Meaning |
|---|---|
| Watchdog (error) | A pulse/door opener channel was on without a pulse or too long and was switched off. |
| Control mode changed | A control mode differed from the configuration and was reset. |
| Disabled channel not idle (warning) | A disabled channel is on or has a control mode ≠ normal. It is not changed. |
| Interlock group conflict (warning) | Several switches of one group were on at the same time; they were switched off. |

### Results on the real module
Measured with firmware V1.00 (details, in German: [`docs/hardware-notes.md`](docs/hardware-notes.md)):
- Response time ≈ 8 ms per request, one poll cycle < 20 ms; the 2 s timeout and 1 s interval fit well.
- A persistent TCP connection is stable (10 min without errors).
- Two simultaneous clients do **not** work reliably (see above).
- "Off" during a pulse switches the relay off immediately; it does not come back on.
- After a PoE restart a relay that had been on was **off**. The control mode, however, is stored and survives.
- Pulse duration is accurate to about 5 ms. A 0.1 s pulse can be much shorter; use at least 0.5 s for door openers.
- FC05 and FC06 are answered with an exact echo; when writing the control mode (FC06) about 13 % of the answers were missing.
- **Do not write control modes in quick succession** (with other software either): after several hundred writes the test module lost its address and baud rate and had to be restored through its bootloader. Instructions (German) are in the hardware notes.

### Origin and licence
Derived from [InnovoDeveloper/innovo-ha-waveshare-modbus](https://github.com/InnovoDeveloper/innovo-ha-waveshare-modbus) (MIT), largely rewritten. Licence: MIT, see [LICENSE](LICENSE). The binding specification is in [`docs/SPEC.md`](docs/SPEC.md) (German), interpretation decisions in [`docs/DECISIONS.md`](docs/DECISIONS.md).
