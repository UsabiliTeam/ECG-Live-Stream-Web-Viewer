# EKG Live (ecglive) · v0.4.0

Zeigt das EKG von einem oder mehreren Polar‑H10‑Brustgurten live im Browser, für Demonstrationen im Hörsaal: rohes EKG, erkannte
R‑Zacken, Tachogramm (RR‑Intervalle), RMSSD und Herzfrequenz. Ein Python‑Prozess verbindet sich per Bluetooth mit den Gurten und
stellt die Seiten bereit. Beliebig viele Browserfenster bzw. iframes in Folien können gleichzeitig zusehen.

**Sprache:** Die Seiten erscheinen auf Deutsch oder Englisch, je nach Spracheinstellung des Browsers (andere Sprachen: Englisch).
Fest einstellen lässt sich das im Zahnrad der Ansicht oder mit `?lang=de` / `?lang=en` in der Adresse. Meldungen im Terminal
sind deutsch.

## Starten

Im Finder **Start EKG Live.command** doppelklicken, oder im Terminal `sh run.sh`. Danach <http://localhost:8130/> öffnen.
Beim ersten Start wird `.venv` eingerichtet (einmal Internet nötig). Beim ersten Bluetooth‑Zugriff fragt macOS nach Erlaubnis für
das Terminal: erlauben (Systemeinstellungen > Datenschutz & Sicherheit > Bluetooth).

| Option | Wirkung |
|---|---|
| `--sim N` | N simulierte Gurte (64, 73, 82 … bpm, Atemmodulation der RR‑Intervalle). Überall als „simuliert“ markiert. |
| `--port 8130` | Port |
| `--host 127.0.0.1` | Nur dieser Rechner (Standard). `0.0.0.0` öffnet für das Netz, siehe Sicherheit. |

## Ablauf für die Vorlesung

1. Vorher: jeden Gurt einmal verbinden und ihm auf der Steuerseite eine **Kennung** (z. B. `p1` … `p4`, oder einen Namen) und
   eine **Farbe** geben (Farbpunkt antippen, 16 Farben). Beides bleibt gespeichert (`data/names.json`). Zwei verbundene Gurte haben
   nie dieselbe Farbe: wer eine vergebene Farbe wählt, tauscht mit dem anderen Gurt; ein neuer Gurt bekommt seine gespeicherte
   Farbe, wenn sie frei ist, sonst die erste freie.
2. Eine Ansicht öffnen, über das **Zahnrad** links oben einstellen (Darstellungen, R‑Zacken, alle Gurte in einem Plot oder je Gurt
   ein Plot, Zeitfenster, Farbschema …), Adresse kopieren und in die Folien einbinden, z. B. `http://localhost:8130/p1/all` oder
   `/p1/bpm?bg=none` für die Ecke.
3. In der Vorlesung: Server starten, auf der Steuerseite die gespeicherten Gurte mit „Verbinden“ koppeln (ohne neue Suche).
   Seiten, die schon offen sind, füllen sich von selbst, sobald der Gurt mit ihrer Kennung sendet.

## Feste Adressen

Schema: **`/<wer>/<darstellung>?optionen`**

| Teil | Werte |
|---|---|
| `wer` | `all` (alle verbundenen Gurte, in Verbindungsreihenfolge) · eine Kennung (`p1`) · eine Gurt‑ID (`1496B436`, steht auf dem Gurt); Groß‑/Kleinschreibung egal |
| `darstellung` | `ecg` rohes EKG · `tacho` Tachogramm · `rmssd` RMSSD‑Verlauf · `bpm` große Herzfrequenz · `all` = `ecg+tacho+rmssd` mit R‑Zacken. Kombinierbar mit `+`, Reihenfolge = von oben nach unten, z. B. `/p1/ecg+bpm` |
| Optionen | `peaks=1`/`0` (R‑Zacken im EKG; bei `all` an, sonst aus) · `overlay=1` (alle Gurte in einem Plot je Darstellung; sonst je Gurt ein Kasten) · `ecg=8` (s EKG, 2–60) · `tacho=60` (s, 10–900) · `rmssd=300` (s Verlauf, 30–1800) · `layout=columns` (Kästen nebeneinander) · `theme=dark`/`light` · `bg=none` (transparent) · `head=0`/`1` (Titelzeile) · `gear=0` (Zahnrad ausblenden) · `lang=de`/`en` (Sprache, sonst wie Browser) |

`/p1` allein leitet auf `/p1/all` um. `/` ist die Steuerseite (Gurte suchen, verbinden, benennen, trennen; Liste aller festen Adressen).
Das Zahnrad schreibt jede Änderung sofort in die Adresse (nur Abweichungen vom Standard); gespeichert wird im Browser nichts, die
Adresse ist die Einstellung. Ungültige Teile der Adresse werden oben auf der Seite rot genannt.

**Gemeinsame Zeitachse:** Jedes EKG‑Paket trägt die Ankunftszeit am Server; die Seite zeigt Serverzeit minus 1 s. Damit zeigen alle
Gurte und alle Darstellungen am rechten Rand denselben Moment, auch übereinandergelegt (zwei Gurte am selben Körper: R‑Zacken
deckungsgleich). Eine frisch geöffnete Seite bekommt die letzten 60 s EKG und 15 min Schläge mit, startet also nicht leer.

Die Anzeige läuft gut 1 s hinter dem Gurt her: der H10 schickt das EKG in Paketen von 73 Werten (0,56 s), die Verzögerung lässt die
Kurve gleichmäßig laufen. Fehlen Daten (Funkloch), bleibt eine Lücke der richtigen Länge.

## Signalverarbeitung (auf dem Server, eine Quelle für alle Seiten)

- **R‑Zacken** (`rpeak.py`): Pan‑Tompkins‑artig: Bandpass um 12 Hz, Betrag der Steigung, gleitende Integration (120 ms),
  adaptive Schwelle (30 % der laufenden QRS‑Höhe), Refraktärzeit 250 ms (max. 240 bpm), T‑Wellen‑Unterscheidung, Polarität
  automatisch (Gurt verkehrt herum). Die Spitze wird im Roh‑EKG gesucht und auf Bruchteile eines Samples interpoliert.
  Nach jedem (Neu‑)Start 2 s Lernphase ohne Erkennung.
- **RR, Artefakte, RMSSD, bpm** (`hrv.py`): RR außerhalb 300–2000 ms gilt als Artefakt, ebenso eines, das mehr als 25 % neben dem
  Median der letzten 7 gültigen RR liegt, außer es weicht höchstens 30 % vom direkt vorangehenden gültigen RR ab (schneller, aber
  glatter Frequenzwechsel wie beim Hinsetzen nach Sport ist Physiologie). Artefakte (verpasster, zusätzlicher oder verschobener
  Schlag): im Tachogramm und im EKG grauer Ring, nicht in RMSSD.
  RMSSD gleitend über ein Zeitfenster (Standard 30 s, auf der Steuerseite 10–300 s, gilt für alle Seiten und wird beim Ändern
  rückwirkend neu berechnet; `data/settings.json`) aus aufeinanderfolgenden gültigen RR (ab 10 Differenzen). bpm = Mittel der letzten 5 gültigen RR.
  Über Datenlücken wird nie ein RR gebildet.
- Die Herzfrequenz in Klammern auf der Steuerseite ist der Wert, den der Gurt selbst meldet (Polar‑Algorithmus), zum Vergleich.
- Alle Parameter stehen in `config.py`.

**Geprüft an echten Daten** (2 Gurte am selben Körper, zusammen 10 min): Sitzen, Stehen, Arme schwingen, Gehen, Sport, Erholung.
Beide Gurte erkennen dieselben Schläge (100 % zugeordnet, beim Sport 98 %); RR‑Abweichung zwischen den Gurten im Median 0,4 ms
(Sitzen) bis 2,4 ms (Sport). Keine Fehlalarme bei echten Frequenzwechseln. Grenze: bei schlechtem Hautkontakt (Signal < 1 mV
mit Bewegung) rutschen einzelne Fehlerkennungen durch.

## Aufbau

```
ecglive/
  config.py     alle Konstanten (Port, Bluetooth‑Zeiten, Erkennung, HRV, Simulator, Speicherort)
  pmd.py        Polar‑Datenformate (EKG‑Pakete, Steuer‑Antworten, Herzfrequenz), reine Funktionen
  straps.py     Strap (echter H10 über bleak, eigene Wiederverbindung) und SimStrap; scan()
  rpeak.py      Online‑R‑Zacken‑Erkennung, reine Logik
  hrv.py        RR, Artefakte, RMSSD, bpm, reine Logik
  names.py      Kennungen, Farben und gespeicherte Gurte (data/names.json)
  settings.py   serverweite Einstellungen, derzeit das RMSSD‑Fenster (data/settings.json)
  jsonfile.py   JSON laden / atomar speichern
  problems.py   Meldungen an die Seiten als Code + Werte (Problem); den Text wählt die Seite in ihrer Sprache
  hub.py        verwaltet die Gurte, nummeriert die EKG‑Werte (EcgTrack), Erkennung pro Gurt, Vorlauf für neue Seiten,
                verteilt Nachrichten an die Browser
  server.py     aiohttp: Seiten, JSON‑API, WebSocket /ws
  __main__.py   Kommandozeile
  web/          control.html/js (Steuerung), view.html/js (Ansichten), common.js, style.css,
                i18n.json (alle Texte, de und en) + i18n.js (Sprachwahl, t())
tests/          unittest, ohne Bluetooth
```

Alles läuft auf einer asyncio‑Schleife. Datenfluss: Gurt → `Strap` → `Hub` (Nummerierung, R‑Zacken, HRV) → JSON über WebSocket →
`view.js` (Ringpuffer je Gurt, gemeinsame Zeitachse, Canvas). Die Schnittstellen stehen jeweils oben in der Datei. Eine neue
Darstellung ist ein Eintrag in `PANELS` in `web/view.js`. Neue Texte kommen in beide Sprachen von `web/i18n.json`; Fehler aus
dem Server sind `Problem("code", …)` mit einem Text `problem.code` dort. Die 16 Farben stehen als `--c0` … `--c15` (hell/dunkel) in `style.css`.

Wiederverbindung: scheitert ein Verbindungsversuch, wird die Adresse neu gesucht und ein neuer Client gebaut (macOS hält sonst
veraltete Geräteeinträge); nach 3 Fehlversuchen Meldung und weiter mit wachsender Pause (bis 5 s).

## Testen

`sh test.sh` (etwa 5 s, kein Bluetooth nötig). Geprüft werden Datenformate, Lücken‑Nummerierung, Verbindungslogik gegen einen
nachgebauten Bluetooth‑Client, R‑Zacken (sauber, invertiert, 45–180 bpm, Rauschen, Amplitudenabfall, hohe T‑Welle, Artefakte),
RR/RMSSD gegen Handrechnung, Fensterwechsel, Kennungen, Farbvergabe und ‑tausch, Einstellungen, HTTP‑Endpunkte und Fehler‑Codes, Vollständigkeit der Texte (jeder
benutzte Text in beiden Sprachen, gleiche Platzhalter, keine verwaisten), Origin‑Prüfung und WebSocket. Ausprobieren ohne Gurt: `sh run.sh --sim 3`.

## Sicherheit

- Standardmäßig nur `127.0.0.1`. Jede Anfrage mit `Origin`‑Header muss vom eigenen Server stammen, POSTs müssen JSON sein:
  andere Webseiten im selben Browser können die Gurte nicht steuern. Die Ansichten dürfen in iframes eingebettet werden.
- **Bekannte Abkürzung:** kein Login, kein TLS. Mit `--host 0.0.0.0` kann jeder im Netz zusehen und Gurte trennen (Warnung im Log).
- Es werden keine Messwerte gespeichert oder geloggt; `data/` enthält nur Kennungen, Farben, Gurt‑Adressen und das RMSSD‑Fenster.

Die vorherige Version (PyQt‑Aufnahme‑App für die Atemstudie) liegt als `../TEX_old_2026-12-12.tar.gz`.
