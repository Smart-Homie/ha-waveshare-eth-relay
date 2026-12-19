# Entscheidungen zur Auslegung der SPEC

Hier stehen Auslegungen von `docs/SPEC.md`, die während der Umsetzung nötig wurden. Bei Unklarheiten gilt jeweils die sicherheitstechnisch konservativste Auslegung. `docs/SPEC.md` selbst bleibt unverändert.

| ID | Datum | Abschnitt | Entscheidung | Begründung |
|---|---|---|---|---|
| D-001 | 2026-12-19 | §3.2 Guard | Flash-on (FC05 an 0x0200+ch) wird nur mit `1 ≤ Wert ≤ konfigurierte Ticks des Kanals` zugelassen, nicht mit dem gesamten Bereich bis 0x7FFF. | Strenger als die SPEC: Ein Programmierfehler kann keinen längeren Impuls senden als im Optionsdialog eingestellt (und dort bestätigt) wurde. |
| D-002 | 2026-12-19 | §8 Tests | Testframework ist `pytest-homeassistant` (offizielles Paket aus `home-assistant/core`, Version = HA-Version 2026.12.2) statt `pytest-homeassistant-custom-component`. | Das in der SPEC genannte Paket wird nicht mehr gepflegt (letzte Version für HA 2026.10.4) und ist mit HA 2026.12 nicht lauffähig; der Nachfolger bietet dieselben Fixtures (`hass`, `MockConfigEntry`, …). Das Ziel von §8 (Tests mit HA-Fixtures und Simulator) bleibt unverändert. |
| D-003 | 2026-12-19 | §3.2 Guard | Der Guard prüft nur Schreibbefehle. Er akzeptiert ausschließlich FC05 und FC06; jeder andere Funktionscode (auch FC01–03 als „Schreibbefehl“ getarnt, FC0F, FC10, unbekannte) wird abgelehnt. Lesende Anfragen laufen über eigene Builder und gelangen nicht in den Schreibpfad. | Allow-List statt Deny-List: Alles, was nicht ausdrücklich erlaubt ist, ist verboten. |
