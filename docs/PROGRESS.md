# Fortschritt

| Meilenstein | Stand | Tests | Coverage | Commit |
|---|---|---|---|---|
| M1 – protocol.py + guard.py | fertig | 1578 | protocol 100 %, guard 100 %, gesamt 99 % | siehe `git log` |
| M2 – client.py + Simulator | offen | | | |
| M3 – Lesende Hardware-Prüfung | offen | | | |
| M4 – Config-/Options-Flow + Entitäten | offen | | | |
| M5 – Sicherheitsfunktionen | offen | | | |
| M6 – Repository-Gerüst, CI, Doku | offen | | | |
| M7 – Hardware-Tests (SPEC §10) | offen | | | |

## Notizen
- M1: Der Workflow `tests.yml` (ruff, mypy, pytest, Coverage-Schwellen) kommt schon mit M1, damit jeder Meilenstein in der CI geprüft wird. hassfest und HACS folgen in M6.
- M1: Die Guard-Matrix prüft 4 Nutzungsarten × 9 Funktionscodes × 41 Adressen × 13 Werte (19 188 Kombinationen) in 1 476 parametrisierten Tests.
