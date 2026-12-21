# Hardware-Notizen – Waveshare Modbus POE ETH Relay (C)

Messungen am echten Modul. Adresse und Netz des Testaufbaus stehen bewusst nicht im Repository.

## M3 – Nur lesende Prüfung (19.12.2026)

Werkzeug: `scripts/probe_readonly.py`. Es sendet ausschließlich FC01/02/03; ein Guard, der jeden Schreibbefehl ablehnt, ist fest eingebaut und durch Tests abgesichert. Am Modul war nichts verdrahtet, kein anderer Client war verbunden.

### Gerätedaten
| Register | Wert |
|---|---|
| Firmware (0x8000) | 100 → **V1.00** |
| Geräteadresse (0x4000) | **1** |
| Coils 1–8 | alle aus |
| Eingänge 1–8 | alle inaktiv |
| Steuermodi 0x1000–0x1007 | alle **0 (normal)** |

### Antwortzeiten (eine Verbindung, n = 200 je Anfrage)
| Anfrage | Min | Median | p95 | Max | Fehler |
|---|---|---|---|---|---|
| FC01 8 Coils | 7,8 ms | 8,0 ms | 8,1 ms | 8,2 ms | 0 |
| FC02 8 Eingänge | 6,8 ms | 8,0 ms | 8,1 ms | 8,2 ms | 0 |
| FC03 8 Steuermodi | 7,7 ms | 8,0 ms | 8,1 ms | 8,4 ms | 0 |
| Abfragezyklus FC01 + FC02 | 13,8 ms | 14,1 ms | 16,0 ms | 18,0 ms | – |

Bewertung:
- Der Timeout von **2 s** (SPEC §2.3) liegt mehr als zwei Größenordnungen über der gemessenen Antwortzeit und passt.
- Das Standardintervall von **1 s** und das schnelle Intervall von **0,25 s** belasten das Modul kaum: ein Zyklus braucht weniger als 20 ms.

### Dauerverbindung (SPEC §10.1, erster Teil)
- **10 min, eine Verbindung, 1 Zyklus/s:** 591 Zyklen, **0 Fehler, 0 Reconnects**. Das Modul hält eine dauerhafte TCP-Verbindung stabil.

### Zwei gleichzeitige Clients (SPEC §10.1, zweiter Teil)
- **Gleichzeitige Anfragen über zwei Verbindungen:** In 50 von 50 Runden liefen **beide** Anfragen in den Timeout (2 s).
- **Abwechselnde Anfragen** (Rohframes, Experiment):
  - Eine Antwort auf eine Anfrage über Verbindung A wird **zusätzlich an Verbindung B** gesendet.
  - B liest danach eine „Antwort“, ohne gefragt zu haben (0 ms), und A wartet auf seine nächste Antwort vergeblich (Timeout, die Antwort kommt verspätet).
  - Nach dem Schließen von B funktioniert A sofort wieder normal.
- **Bewertung:** Das Modul ist faktisch **einkanalig**. Es verteilt die Antworten des seriellen Busses an alle offenen TCP-Verbindungen. Modbus RTU über TCP hat keine Transaktions-ID, deshalb ist eine fremde Antwort von der eigenen nicht zu unterscheiden.
- **Folge für die Integration** (DECISIONS D-007):
  - Liegen vor dem Senden bereits Daten im Empfangspuffer, wird nicht gesendet. Stattdessen gibt es einen Fehler „another client connected?“, die Verbindung wird geschlossen und es folgt ein Backoff.
  - Ein zweiter Client (anderes Home Assistant, Modbus-Tool, Angreifer) führt damit zu sichtbaren Kommunikationsfehlern, nicht zu falschen Zuständen.
  - Im README dokumentiert: nur **ein** Client je Modul.

### Kontrolllauf mit Fremddaten-Erkennung
- Lauf mit 50 Abfragen je Typ und 60 s Dauertest: 0 Fehler. Die Erkennung fremder Daten löst bei nur einem Client nicht fälschlich aus.

## M7 – Schreibende Prüfungen (SPEC §10), 19.12.2026

Werkzeug: `scripts/hw_test.py`. Ein zusätzlicher Guard begrenzt Schreibbefehle auf die Kanäle 1 und 2 und Impulse auf höchstens 2,0 s (durch `tests/test_hw_test.py` abgesichert). Nach jedem Test werden die Relais 1–2 abgeschaltet und ihre Steuermodi auf normal (0) gesetzt und zurückgelesen. Am Modul war nichts verdrahtet.

### §10.7 Echo von FC05/FC06 – **exakt**
Alle geprüften Schreibbefehle antworten mit einem byte-genauen Echo der Anfrage:

| Befehl | Anfrage = Antwort |
|---|---|
| Flash-on Kanal 1, 0,3 s | `01 05 02 00 00 03 8C 73` |
| Aus Kanal 1 | `01 05 00 00 00 00 CD CA` |
| Ein Kanal 2 (Schalter) | `01 05 00 01 FF 00 DD FA` |
| Aus Kanal 2 | `01 05 00 01 00 00 9C 0A` |
| Steuermodus Kanal 2 = 2 | `01 06 10 01 00 02 5D 0B` |
| Steuermodus Kanal 2 = 0 | `01 06 10 01 00 00 DC CA` |
| Steuermodus Kanal 1 = 0 | `01 06 10 00 00 00 8D 0A` |

Die strenge Echo-Prüfung aus SPEC §2.3 passt also zur Firmware V1.00.

### §10.2 „Aus“ während eines laufenden Impulses
- Impuls 2,0 s auf Kanal 1, nach 0,5 s „Aus“ (FC05 0x0000): Das Relais ist **sofort aus** und schaltet **nicht wieder ein** (44 Abfragen über 2,5 s).
- Ein neuer Impuls danach (0,5 s) läuft normal (gemessen ≤ 0,44 s bis zur ersten Aus-Abfrage).
- Folge: `force_off` ist ein wirksamer Abbruch eines Impulses (Watchdog, Start-Sicherung).

### §10.5 Impulsdauer
Messung: Zeit vom Senden des Flash-on bis zur ersten Abfrage mit „aus“ (Abfragen alle ≈ 8 ms; Obergrenze der tatsächlichen Dauer), je 3 Wiederholungen, Kanal 1:

| Vorgabe | Messwerte | Median | Abweichung |
|---|---|---|---|
| 0,1 s (1 Tick) | 0,042 / 0,104 / 0,096 s | 0,096 s | −4 ms |
| 0,2 s | 0,197 / 0,197 / 0,205 s | 0,197 s | −3 ms |
| 0,5 s | 0,497 / 0,499 / 0,501 s | 0,499 s | −1 ms |
| 1,0 s | 0,999 / 0,999 / 1,000 s | 0,999 s | −1 ms |
| 2,0 s | 1,996 / 2,002 / 2,000 s | 2,000 s | 0 ms |

Die Zeitbasis des Moduls ist genau (Abweichung im Rahmen der Messauflösung). Bei 1 Tick (0,1 s) kann der Impuls deutlich kürzer ausfallen (einmal 42 ms): Der Zeitgeber läuft offenbar in 100-ms-Schritten, der erste Schritt ist angebrochen. Für Türöffner sind Werte ≥ 0,5 s sinnvoll.

### Zweiter Flash-on während eines laufenden Impulses
- Impuls 1,0 s, nach 0,6 s erneut 1,0 s: Das Relais war insgesamt **1,54 s** an. Der zweite Befehl **startet den Zeitgeber neu**, er verlängert den Impuls.
- Bestätigt die Notwendigkeit der Kanalsperre (F3, D-018): Die Integration sendet während eines laufenden Impulses keinen zweiten Flash-on an denselben Kanal.

### Kopplungsmodus (1) ignoriert Schreibbefehle
- Kanal 2 im Modus Kopplung, Befehl „Ein“ (FC05 0xFF00): Echo kommt, das Relais **bleibt aus** (Eingang 2 nicht beschaltet).
- Bestätigt die Annahme im Simulator und die Reihenfolge der Start-Sicherung (D-019: erst Modus normal, dann nochmals „Aus“).

### §10.6 Antwortzeiten von Schreibbefehlen
| Anfrage | Median | Max | Verluste |
|---|---|---|---|
| FC01 Coils lesen | 7,8 ms | 8,0 ms | 0 / 300 |
| FC03 Steuermodi lesen | 7,9 ms | 9,0 ms | 0 / 300 |
| FC05 Aus Kanal 1 | 7,7 ms | 8,1 ms | 0 / 300 |
| **FC06 Steuermodus Kanal 1 = 0** | **30,1 ms** | 31,5 ms | **39 / 300** |

### ⚠️ FC06 (Steuermodus schreiben): Antwortverluste und Ausfall des Moduls
- FC06-Schreibbefehle brauchen ≈ 30 ms (statt ≈ 8 ms) – vermutlich speichert das Modul den Steuermodus dauerhaft (Flash/EEPROM).
- **Etwa 13 % der FC06-Antworten fehlen ganz** (auch nach 3 s keine verspätete Antwort, keine Restbytes). In einem Fall wurde der Befehl trotz fehlender Antwort ausgeführt.
- Direkt nach einem FC06 ging auch eine **folgende Lese-Anfrage** verloren.
- Nach insgesamt einigen hundert FC06-Befehlen in schneller Folge (Messreihen oben) **antwortete das Modul gar nicht mehr** auf Modbus-Anfragen: Die TCP-Verbindung wird weiterhin angenommen, aber jede Anfrage (auch FC01/FC03) läuft in den Timeout. Nach über 3 Minuten keine Erholung → PoE-Neustart nötig.
- Letzter bekannter Zustand vor dem Ausfall: alle Relais aus; Steuermodus Kanal 2 abwechselnd 2/0 (Messreihe), übrige Kanäle 0.
- **Folge für die Integration:** FC06 nur so selten wie möglich (Start-Sicherung, Korrektur bei Abweichung), nie in schneller Folge, und nach einem fehlgeschlagenen FC06 erst zurücklesen statt sofort erneut zu schreiben. Umsetzung: DECISIONS D-024.

### ⚠️ Folgeschaden: Konfiguration des Relais-Steuerchips gelöscht (19.12.2026)
- Auch nach zwei Stromunterbrechungen (10 s und 60 s) keine Modbus-Antwort. Der Netzwerkteil (Weboberfläche, Firmware CONVERTER V1.523) lief normal; Einstellungen dort unverändert (TCP Server, Protokoll None, 115200 8N1).
- Nach Umstellen der **Baudrate des Netzwerkteils auf 9600** antwortete der Steuerchip sofort, aber:

| Register | Vor dem Ausfall | Danach |
|---|---|---|
| Geräteadresse 0x4000 | 1 | **255 (0xFF)** |
| 0x2000 (Baudrate) | – | **0xFFFF**, Chip arbeitet mit 9600 Baud |
| Steuermodi 0x1000–0x1007 | 0 / Testwerte | **0x000F** (ungültig) |
| Firmware 0x8000 | V1.00 | V1.00 |
| Relais / Eingänge | aus | aus |

- Deutung: Der Konfigurationsbereich im Flash des Chips ist gelöscht (alles 0xFF). Der Chip startet dann mit 9600 Baud und Adresse 0xFF. Sehr wahrscheinlich Folge der mehreren hundert FC06-Befehle in kurzer Folge (jeder FC06 auf 0x1000+ schreibt offenbar den Flash neu).
- Wiederherstellungsversuche (mit Freigabe des Nutzers):
  - Adresse 0x4000 = 1 per FC06 (über Adresse 0x00 und 0xFF) und per FC10: **Ausnahme 02** (Illegal Data Address). Laut Waveshare-Wiki zur Variante (C) ist die Adresse nur lesbar; Adresse und Baudrate sind dort nicht per Befehl einstellbar.
  - Baudrate 0x2000 = 0x0005 (115200) per FC06: **Ausnahme 02**.
  - Steuermodi aller 8 Kanäle per einem FC10 auf 0: **erfolgreich**, zurückgelesen 0.
- Antwortzeiten bei 9600 Baud: ≈ 25 ms (Lesen), ≈ 39 ms (8 Register).
- **FC10 direkt an Adresse 255** (Adresse = 1, Baudrate = 115200): ebenfalls Ausnahme 02. Eine lesende Stichprobe von 512 Registeradressen fand nur 0x1000–0x1007, 0x2000, 0x4000 und 0x8000.
- Die Ursache ist nicht bewiesen, der zeitliche Zusammenhang mit den FC06-Messreihen aber eindeutig.

### Reparatur über den Bootloader (21.12.2026) – erfolgreich
Der Relais-Chip hat einen Bootloader mit dem Menüpunkt „Restore device default parameters“ (Waveshare: „Modbus Series BootLoader Description“). Platine „Rev 2.0“; ein Aufkleber „V03 QC“ war auf den Fotos nicht zu sehen.
1. Modul stromlos, nichts an den Klemmen. Auf der Platine **GND und SWDIO** verbinden (die beiden Kontakte neben den Relais). **3V3 nicht berühren.**
2. Strom ein, Brücke nach etwa 3 s entfernen. STA leuchtet dauerhaft = Bootloader aktiv.
3. Netzwerkteil in der Weboberfläche auf 115200 8N1 stellen. Der Bootloader ist dann direkt über TCP-Port 4196 erreichbar; ein virtueller COM-Port ist nicht nötig.
4. Zeichen `3` senden: Parameter lesen (Adresse 255, 9600). Zeichen `2`: Standardwerte wiederherstellen (Adresse 1, 115200). Zeichen `4`: normales Programm starten. **Nicht `1` senden** (Firmware-Download).

Danach arbeitete das Modul wieder normal: Adresse 1, 115200 Baud, alle Steuermodi 0, alle Relais aus.

### §10.3 / §10.4 Zustand nach PoE-Neustart (21.12.2026)
Vorher: Relais 2 an, Steuermodus Kanal 2 = 2 (Umschalten).

| | Nach dem Neustart |
|---|---|
| Relais 2 | **aus** |
| Steuermodus Kanal 2 | **2, bleibt erhalten** |
| Geräteadresse / Baudrate | 1 / 115200, bleiben erhalten |

- Für Türöffner günstig: Nach einem Stromausfall blieb das Relais aus (ein Versuch).
- Ein falscher Steuermodus übersteht dagegen einen Neustart. Die Start-Sicherung (SPEC §6.4) ist also nötig.

### End-to-End-Test mit dem HA-Kern 2026.12.2 (21.12.2026) – bestanden
`tests/e2e_hardware.py`, Kanal 1 Türöffner und Kanal 2 Impuls (je 0,5 s, gleiche Sperrgruppe, Pause 0,5 s):
- Beide gleichzeitig ausgelöst: in 77 Abtastungen nie beide Relais an, beide haben geschaltet.
- Kanal 2 an der Integration vorbei eingeschaltet: Watchdog-Ereignis nach 0,60 s, Relais aus, Reparaturhinweis vorhanden.
- Steuermodus von Kanal 1 fremd auf Umschalten gesetzt: bei der nächsten Modus-Prüfung korrigiert, Reparaturhinweis vorhanden. Die Prüfung wurde im Test vorgezogen, im Betrieb läuft sie alle 30 s.
- Endzustand: alle Relais aus, alle Steuermodi 0.

### Folgen für die Integration
Steuermodi werden nur noch sparsam geschrieben (DECISIONS D-024). Keine Messreihen mit vielen FC06-Befehlen mehr; `scripts/hw_test.py` sendet für die Zeitmessung nur noch 3.
