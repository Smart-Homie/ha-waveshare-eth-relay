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

## M7 – Schreibende Prüfungen (SPEC §10)
Folgen in M7.
