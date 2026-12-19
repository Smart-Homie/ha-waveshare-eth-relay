# CLAUDE.md – Arbeitsregeln für dieses Repository

## Verbindliche Vorgabe
- `docs/SPEC.md` ist die verbindliche Spezifikation. Abweichungen nur nach Rückfrage beim Nutzer; Änderungen an `docs/SPEC.md` nur mit ausdrücklicher Freigabe.
- Sicherheitsprinzipien aus `docs/SPEC.md` Abschnitt 1 haben Vorrang vor allem anderen.

## Umgebung
- Zielversionen von Home Assistant und Python: siehe lokale Umgebungsdatei (Import unten) und `docs/SPEC.md` Abschnitt 7.
- Python-Umgebung ausschließlich über `uv` (`uv venv`, `uv pip install …`). Nichts systemweit installieren.
- **Keine Schreibbefehle an echte Hardware ohne Freigabe des Nutzers.** Eine eventuell erteilte Daueranfreigabe und ihre Grenzen stehen in der lokalen Umgebungsdatei; ohne sie gilt Einzelfreigabe im jeweiligen Moment. Lesende Abfragen sind erlaubt. Automatisierte Tests laufen ausschließlich gegen das simulierte Modul.

## Arbeitsweise (autonomer Modus)
- Sprache mit dem Nutzer: Deutsch. Code, Kommentare, Commit-Messages: Englisch.
- Die Meilensteine M1–M7 werden selbstständig in der geplanten Reihenfolge umgesetzt, ohne Zwischenfreigaben.
- Unklarheiten in `docs/SPEC.md`: die sicherheitstechnisch konservativste Auslegung wählen, umsetzen und in `docs/DECISIONS.md` festhalten (Datum, Abschnitt, Entscheidung, Begründung). `docs/SPEC.md` selbst wird nicht geändert.
- Fortschritt in `docs/PROGRESS.md` (Stand, Testanzahl, Coverage je Meilenstein), Hardware-Ergebnisse in `docs/hardware-notes.md`.
- Kleine, nachvollziehbare Commits (Conventional Commits). Vor jedem Commit: `ruff check`, `ruff format --check`, `mypy` (Umfang laut SPEC Abschnitt 7), `pytest` grün.
- Nach jedem Meilenstein: committen, pushen, GitHub-Actions-Lauf abwarten (`gh run watch`). Rote CI selbst beheben, bevor es weitergeht. Kein Force-Push.
- Keine Secrets in Code, Tests, Logs oder Commits. Keine lokalen Fakten (IP-Adressen, Hostnamen, Pfade der Test-Instanz) ins Repository.
- Gesperrte Pfade aus der lokalen Umgebungsdatei nicht lesen.
- Anhalten und beim Nutzer melden nur, wenn
  1. ein Schritt die physische Mitwirkung des Nutzers erfordert (z. B. PoE-Neustart, SPEC §10 Punkt 3),
  2. `sudo` oder ein Release (Tag/GitHub-Release) nötig ist,
  3. ein Widerspruch in der SPEC die Sicherheitsprinzipien aus Abschnitt 1 berührt und keine konservative Auslegung möglich ist,
  4. alle Meilensteine fertig sind und die CI grün ist (dann Zusammenfassung).
- Releases nur nach Bestätigung durch den Nutzer.

## Lokale Umgebung
Lokale Fakten (Test-Instanz, Hardware-Adresse, gesperrte Pfade) stehen außerhalb des Repositories:

@~/.claude/ha-dev-local.md
