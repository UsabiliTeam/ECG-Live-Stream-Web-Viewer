# Atem-Testparcours

Führt eine Person mit exakten Zeiten durch einen festen Ablauf, um die Atemerkennung von EKG Live (`ecglive/resp.py`) an echten
Daten zu prüfen: Ruhe, vorgegebene Atemtempi (6, 8, 12, 15 pro Minute, länger ausatmen), 20 s Luft anhalten, Aufstehen,
Sprechen, Arme bewegen, Gehen, Hinsetzen. Dauer 12:20 min. Ein Kreis wächst beim Einatmen und schrumpft beim Ausatmen; eine
Klangschale gibt den Takt an (hoher Ton = einatmen, tiefer Ton = ausatmen). Oben steht der Abschnitt, unten der nächste.

## Benutzen

1. `parcours/parcours.html` im Browser öffnen (geht direkt als Datei, kein Server nötig). Ton an, Fenster groß.
2. **Start**: Nach 5 s Countdown beginnt der Ablauf.
3. Am Ende lädt die Seite ein Protokoll herunter: `atemparcours-<Startzeit>.json`. **Esc** bricht ab und speichert das bisherige
   Protokoll.

Das Protokoll enthält jede Phase mit Abschnitt, Art (`in`, `out`, `hold`, `free`), geplanter Dauer und Startzeit in ms seit
1970 (`epoch_ms`). Das ist dieselbe Uhr wie das Feld `t` in den Nachrichten von EKG Live, wenn beides auf demselben Rechner
läuft. Zusammen mit einer Aufnahme (`python -m ecglive.record`, siehe Handbuch) lassen sich Atemzüge und Phasen sekundengenau
vergleichen.

`?from=<s>` steigt später ein (nur zum Testen der Seite).

## Aufbau

- `parcours.js`: Ablauf (`COURSE`), Zeitplan, Animation, Protokoll
- `style.css`, Kreis und Klangschale: übernommen aus der MeTime-Atemübungs-App
- `sounds.js`: Klangschale „Tibetan Bowl Struck #2“ (Joseph Sardin, BigSoundBank.com, CC0) als Base64, damit die Seite auch per
  `file://` läuft

Datenschutz: Protokolle sind Gesundheitsdaten und gehören nicht ins Repo (`.gitignore`: `atemparcours-*.json`).
