# CLAUDE.md – Arbeitsregeln für dieses Repository

## Verbindliche Vorgabe
- `docs/SPEC.md` ist die verbindliche Spezifikation. Abweichungen nur nach Rückfrage beim Nutzer; Änderungen an `docs/SPEC.md` nur mit ausdrücklicher Freigabe.
- Sicherheitsprinzipien aus `docs/SPEC.md` Abschnitt 1 haben Vorrang vor allem anderen.

## Umgebung
- Zielversionen von Home Assistant und Python: siehe lokale Umgebungsdatei (Import unten) und `docs/SPEC.md` Abschnitt 7.
- Python-Umgebung ausschließlich über `uv` (`uv venv`, `uv pip install …`). Nichts systemweit installieren.
- **Keine Schreibbefehle an echte Hardware ohne ausdrückliche Freigabe des Nutzers im jeweiligen Moment.** Lesende Abfragen sind erlaubt. Tests laufen gegen das simulierte Modul.

## Arbeitsweise
- Sprache mit dem Nutzer: Deutsch. Code, Kommentare, Commit-Messages: Englisch.
- Vor jeder Umsetzung einen kurzen Plan zeigen; Rückfragen einzeln stellen, bevorzugt als Multiple Choice.
- Kleine, nachvollziehbare Commits (Conventional Commits). Vor jedem Commit: `ruff check`, `ruff format --check`, `mypy` (Umfang laut SPEC Abschnitt 7), `pytest` grün.
- Keine Secrets in Code, Tests, Logs oder Commits. Keine lokalen Fakten (IP-Adressen, Hostnamen, Pfade der Test-Instanz) ins Repository.
- Gesperrte Pfade aus der lokalen Umgebungsdatei nicht lesen.
- Push und Releases nur nach Bestätigung durch den Nutzer.

## Lokale Umgebung
Lokale Fakten (Test-Instanz, Hardware-Adresse, gesperrte Pfade) stehen außerhalb des Repositories:

@~/.claude/ha-dev-local.md
