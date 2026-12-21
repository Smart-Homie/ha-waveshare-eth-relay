# Fortschritt

| Meilenstein | Stand | Tests | Coverage | Commit |
|---|---|---|---|---|
| M1 – protocol.py + guard.py | fertig | 1578 | protocol 100 %, guard 100 %, gesamt 99 % | siehe `git log` |
| M2 – client.py + Simulator | fertig | 1617 | client 100 %, protocol 100 %, guard 100 %, gesamt 99 % | siehe `git log` |
| M3 – Lesende Hardware-Prüfung | fertig | 1623 | client 100 %, gesamt 99 % | siehe `git log` |
| M4 – Config-/Options-Flow + Entitäten | fertig | 1683 | gesamt 98,5 % (protocol, guard, client 100 %) | siehe `git log` |
| M5 – Sicherheitsfunktionen | fertig | 1747 | interlock 99,5 %, watchdog 100 %, safety 96 %, gesamt 98,4 % | siehe `git log` |
| M6 – Repository-Gerüst, CI, Doku | fertig | 1747 | unverändert (gesamt 98,5 %) | siehe `git log` |
| M7 – Hardware-Tests (SPEC §10) | fertig | 1789 (+ 1 End-to-End-Test am Modul) | mode_writes 100 %, gesamt 98,7 % | siehe `git log` |

## Notizen
- M1: Der Workflow `tests.yml` (ruff, mypy, pytest, Coverage-Schwellen) kommt schon mit M1, damit jeder Meilenstein in der CI geprüft wird. hassfest und HACS folgen in M6.
- M1: Die Guard-Matrix prüft 4 Nutzungsarten × 9 Funktionscodes × 41 Adressen × 13 Werte (19 188 Kombinationen) in 1 476 parametrisierten Tests.
- M2: Der Simulator (`tests/simulator.py`) bildet Flash-on/-off-Timer, Kopplungsmodi (Kopplung ignoriert Schreibbefehle) und Fehler (Drop, Verzögerung, CRC, Teilframes, Ausnahme, Trennung, falsches Echo) nach und protokolliert jeden empfangenen Frame. Er lässt sich mit `python -m tests.simulator` auch eigenständig starten.
- M3: Ergebnisse in `docs/hardware-notes.md`. Zentrale Erkenntnis: Das Modul verteilt Antworten an alle offenen TCP-Verbindungen. Der Client erkennt jetzt unerwartete Daten vor einer Anfrage und sendet dann nicht (D-007). Vorbedingung F13: Die Freigabe für den autonomen Modus behandle ich als Bestätigung; während der Messungen war laut Messung kein anderer Client aktiv (keine unerwarteten Daten im Kontrolllauf).
- M4: Rauchtest in `ha-test`: Die Integration lädt im offiziellen Image 2026.12.2 ohne Fehler, alle Plattform-Module lassen sich importieren. Ein Durchlauf von Config Flow und UI in `ha-test` braucht ein Zugangstoken der Test-Instanz (nicht verfügbar); stattdessen gibt es in M7 einen End-to-End-Test mit HA-Kern 2026.12.2 gegen das echte Modul.
- M4: HA 2026.12 verwendet `probatio` statt `voluptuous` für Schemas; der Config Flow nutzt `probatio`.
- M5: Sperren (`interlock.py`) und Watchdog (`watchdog.py`) sind reine Module ohne HA-Abhängigkeit. Ein randomisierter Test (10 Seeds) prüft, dass sich Kanäle einer Gruppe nie überlappen. Start-Sicherung, Watchdog-Reaktion, Modus-Erzwingung, Gruppenkonflikte und Eingangsauslösung stehen in `safety.py` und sind gegen den Simulator getestet (inkl. klemmender Relais und gesperrter Modi). Entscheidungen D-018 bis D-023.
- M6: Workflows `hassfest.yml`, `hacs.yml`, `tests.yml`; README DE/EN, CHANGELOG, LICENSE (MIT, Copyright Innovo erhalten). hassfest lokal im offiziellen Container geprüft: 0 ungültige Integrationen. **Offen für den Repository-Inhaber:** GitHub-Topics (z. B. `home-assistant`, `hacs`, `hacs-integration`) setzen – das Zugriffstoken der Entwicklungsumgebung darf das nicht (HTTP 403). Bis dahin ignoriert die HACS-Prüfung `topics` (und `brands`).
- M7: Alle Punkte aus SPEC §10 sind am echten Modul geprüft, dazu ein End-to-End-Test mit dem HA-Kern (`tests/e2e_hardware.py`, nur auf ausdrücklichen Aufruf). Meine FC06-Messreihen haben sehr wahrscheinlich die gespeicherte Konfiguration des Moduls gelöscht; sie wurde über den Bootloader wiederhergestellt. Folge: Schreibschutz für Steuermodi (D-024). Einrichtung und Bedienung über die Weboberfläche der Test-Instanz hat der Nutzer am 21.12.2026 am echten Modul geprüft: funktioniert.
