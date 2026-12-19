# Fortschritt

| Meilenstein | Stand | Tests | Coverage | Commit |
|---|---|---|---|---|
| M1 – protocol.py + guard.py | fertig | 1578 | protocol 100 %, guard 100 %, gesamt 99 % | siehe `git log` |
| M2 – client.py + Simulator | fertig | 1617 | client 100 %, protocol 100 %, guard 100 %, gesamt 99 % | siehe `git log` |
| M3 – Lesende Hardware-Prüfung | fertig | 1623 | client 100 %, gesamt 99 % | siehe `git log` |
| M4 – Config-/Options-Flow + Entitäten | offen | | | |
| M5 – Sicherheitsfunktionen | offen | | | |
| M6 – Repository-Gerüst, CI, Doku | offen | | | |
| M7 – Hardware-Tests (SPEC §10) | offen | | | |

## Notizen
- M1: Der Workflow `tests.yml` (ruff, mypy, pytest, Coverage-Schwellen) kommt schon mit M1, damit jeder Meilenstein in der CI geprüft wird. hassfest und HACS folgen in M6.
- M1: Die Guard-Matrix prüft 4 Nutzungsarten × 9 Funktionscodes × 41 Adressen × 13 Werte (19 188 Kombinationen) in 1 476 parametrisierten Tests.
- M2: Der Simulator (`tests/simulator.py`) bildet Flash-on/-off-Timer, Kopplungsmodi (Kopplung ignoriert Schreibbefehle) und Fehler (Drop, Verzögerung, CRC, Teilframes, Ausnahme, Trennung, falsches Echo) nach und protokolliert jeden empfangenen Frame. Er lässt sich mit `python -m tests.simulator` auch eigenständig starten.
- M3: Ergebnisse in `docs/hardware-notes.md`. Zentrale Erkenntnis: Das Modul verteilt Antworten an alle offenen TCP-Verbindungen. Der Client erkennt jetzt unerwartete Daten vor einer Anfrage und sendet dann nicht (D-007). Vorbedingung F13: Die Freigabe für den autonomen Modus behandle ich als Bestätigung; während der Messungen war laut Messung kein anderer Client aktiv (keine unerwarteten Daten im Kontrolllauf).
