# EKG Live (ecglive) · v0.6.0 · Handbuch

Zeigt das EKG von einem oder mehreren Polar‑H10‑Brustgurten live im Browser, für Demonstrationen im Hörsaal: rohes EKG, erkannte
R‑Zacken, Tachogramm (RR‑Intervalle), RMSSD, Herzfrequenz, die Beschleunigung des Gurts (ACC) und daraus die Atmung. Ein Python‑Prozess verbindet sich per Bluetooth mit den Gurten und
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
| `--sim N` | N simulierte Gurte (64, 73, 82 … bpm, Atmung 12/min: moduliert die RR‑Intervalle und bewegt die Beschleunigung). Überall als „simuliert“ markiert. |
| `--port 8130` | Port |
| `--host 127.0.0.1` | Nur dieser Rechner (Standard). `0.0.0.0` öffnet für das Netz, siehe Sicherheit. |
| `--allow-origin URL` | Eine weitere Webseite darf den Herzfrequenz‑WebSocket lesen, z. B. `http://localhost:9000` (mehrfach möglich). Immer erlaubt: `config.BPM_WS_ORIGINS`, derzeit `http://localhost:8000` und `http://127.0.0.1:8000` (die Präsentation aus Hearts_in_Tune_web). |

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

**Automatisch verbinden** (Steuerseite > Einstellungen, bleibt über Neustarts gespeichert): Der Server sucht dann im Hintergrund
alle 15 s nach Polar H10 in Reichweite (5 s Suche, 10 s Pause: `config.SCAN_S`, `AUTO_SCAN_PAUSE_S`) und verbindet jeden Gurt, der
noch nicht verbunden ist – praktisch, wenn in der Vorlesung Gurte ausgegeben werden: Gurt anfeuchten, anlegen, er erscheint von
selbst. Ein Gurt, den man von Hand trennt, bleibt getrennt (er steht weiter unter „Gurte in der Nähe“), bis man ihn von Hand
verbindet oder die Einstellung aus- und wieder einschaltet. Höchstens 4 echte Gurte gleichzeitig (`config.MAX_STRAPS`), damit die
Bluetooth‑Verbindungen stabil bleiben, auch beim Verbinden von Hand; simulierte zählen nicht mit. Ist die Grenze erreicht, kommt
eine Meldung; wird ein Platz frei, verbindet das automatische Verbinden den nächsten Gurt. Achtung: verbunden wird *jeder* H10 in Reichweite, auch einer, der gerade mit einem Handy läuft.

## Feste Adressen

Schema: **`/<wer>/<darstellung>?optionen`**

| Teil | Werte |
|---|---|
| `wer` | `all` (alle verbundenen Gurte, in Verbindungsreihenfolge) · eine Kennung (`p1`) · eine Gurt‑ID (`1496B436`, steht auf dem Gurt); Groß‑/Kleinschreibung egal |
| `darstellung` | `ecg` rohes EKG · `tacho` Tachogramm · `rmssd` RMSSD‑Verlauf · `bpm` große Herzfrequenz · `acc` Beschleunigung X/Y/Z · `resp` Atmung · `all` = `ecg+tacho+rmssd` mit R‑Zacken. Kombinierbar mit `+`, Reihenfolge = von oben nach unten, z. B. `/p1/ecg+bpm` |
| Optionen | `peaks=1`/`0` (R‑Zacken im EKG; bei `all` an, sonst aus) · `overlay=1` (alle Gurte in einem Plot je Darstellung; sonst je Gurt ein Kasten) · `ecg=8` (s EKG, 2–60) · `tacho=60` (s, 10–900) · `rmssd=300` (s Verlauf, 30–1800) · `acc=30` (s Beschleunigung, 5–60) · `resp=60` (s Atmung, 20–300) · `layout=columns` (Kästen nebeneinander) · `theme=dark`/`light` · `bg=none` (transparent) · `head=0`/`1` (Titelzeile) · `gear=0` (Zahnrad ausblenden) · `lang=de`/`en` (Sprache, sonst wie Browser) · `pause=1` (Pause‑Knopf neben dem Zahnrad) |

**Nur die Herzfrequenz (WebSocket):** `ws://localhost:8130/ws/<wer>/bpm`, `wer` wie oben (`all` = alle Gurte über einen
Socket). Auf der Steuerseite unter „Adressen für Folien und Programme“ Gurt wählen und kopieren. Eine Nachricht pro angenommenem Herzschlag, z. B. `{"id": "p1", "bpm": 72}`: `id` ist die Kennung, ohne Kennung die
Gurt‑ID; `bpm` ist dieselbe Zahl wie in der Darstellung `bpm` (Mittel der letzten 5 angenommenen RR‑Intervalle, gerundet). Beim
Öffnen kommt zuerst je verbundenem Gurt der aktuelle Wert. `"bpm": null` heißt „kein aktueller Wert“ und kommt einmal, wenn der Gurt
nicht mehr sendet, getrennt wird oder 4 s lang kein angenommener Schlag kam (`config.BPM_STALE_S`). Wie die Ansichten wartet der
Socket auf Gurte, die noch nicht verbunden sind. Ausprobieren:

```sh
.venv/bin/python - <<'EOF'
import asyncio, aiohttp
async def main():
    async with aiohttp.ClientSession() as s, s.ws_connect("ws://localhost:8130/ws/all/bpm") as ws:
        async for m in ws:
            print(m.data)
asyncio.run(main())
EOF
```

`/p1` allein leitet auf `/p1/all` um. `/` ist die Steuerseite (Gurte suchen, verbinden, benennen, trennen; Adressen zusammenstellen: Gurt wählen, Darstellungen antippen, Ansichts‑ und WebSocket‑Adresse kopieren oder öffnen).
Das Zahnrad schreibt jede Änderung sofort in die Adresse (nur Abweichungen vom Standard); gespeichert wird im Browser nichts, die
Adresse ist die Einstellung. Ungültige Teile der Adresse werden oben auf der Seite rot genannt.

**Anhalten:** Mit `pause=1` (oder Häkchen „Pause‑Knopf“ im Zahnrad) steht rechts neben dem Zahnrad ein Pause‑Knopf; die
Leertaste schaltet ebenso. Angehalten bleibt das Bild aller Darstellungen stehen, die Zeitachse endet dann mit „angehalten“ statt
„jetzt“. Die Daten laufen im Hintergrund weiter ein. „Weiter“ spult in 0,8 s zum aktuellen Stand vor (`CATCHUP_S` in `view.js`), danach
läuft die Ansicht, als wäre nie angehalten worden. Nach sehr langer Pause (über etwa 80 s) und gleichzeitiger Größenänderung des
Fensters kann das angehaltene EKG Lücken zeigen: Die Seite hält nur die letzten 90 s EKG.

**Gemeinsame Zeitachse:** Jedes EKG‑Paket trägt die Ankunftszeit am Server; die Seite zeigt Serverzeit minus 1 s. Damit zeigen alle
Gurte und alle Darstellungen am rechten Rand denselben Moment, auch übereinandergelegt (zwei Gurte am selben Körper: R‑Zacken
deckungsgleich). Eine frisch geöffnete Seite bekommt die letzten 60 s EKG und 15 min Schläge mit, startet also nicht leer.

Die Anzeige läuft gut 1 s hinter dem Gurt her: der H10 schickt das EKG in Paketen von 73 Werten (0,56 s), die Verzögerung lässt die
Kurve gleichmäßig laufen. Fehlen Daten (Funkloch), bleibt eine Lücke der richtigen Länge.

## Beschleunigung (ACC)

Jeder Gurt streamt neben dem EKG seine Beschleunigung: 50 Hz, ±8 g, x/y/z in milli‑g (`config.ACC_FS`, `ACC_RANGE_G`). Der Start
kommt nach dem EKG; lehnt ein Gurt ACC ab, läuft das EKG ungestört weiter (eine Meldung je Verbindung). Die Darstellung `acc`
zeigt je Achse eine Spur, jeweils um den Mittelwert des Fensters zentriert: Die Schwerkraft (rund 1000 mg) steht als Zahl in der
Spur, sichtbar werden die kleinen Bewegungen, in Ruhe die Atmung (wenige bis einige zehn mg).

## Aufnehmen

`.venv/bin/python -m ecglive.record` zeichnet auf, was der laufende Server sendet (EKG, R‑Zacken, Beschleunigung, Atmung,
Gurtzustände), als JSON‑Zeilen nach `recordings/<Startzeit>.jsonl` (nicht in git: Gesundheitsdaten). Optionen: `--seconds 600`
(sonst bis Ctrl+C), `--types ecg,beats` (nur diese Nachrichten), `--who p1` (nur diese Gurte, Kennung oder ID), `--url`, eigene
Zieldatei als Argument. Eine vorhandene Datei wird nie überschrieben. Format und Zeitstempel: oben in `ecglive/record.py`. Mit dem
Atem‑Parcours zusammen lässt sich jede Phase sekundengenau der Aufnahme zuordnen (dieselbe Uhr).

## Atmung (aus der Beschleunigung)

Die Darstellung `resp` zeigt die Atembewegung des Brustkorbs (mg), je Atemzug einen Punkt und die Atemfrequenz (/min). Oft geht
das nicht, und dann sagt sie es, statt zu raten:

- **Bewegung – keine Aussage**: Bewegung übertönt die Atmung (Sprechen, Gehen, Arme bewegen). Danach erst wieder nach 8 s Ruhe.
- **wird erkannt …**: ruhig, aber noch keine 3 Atemzüge (nach Start und nach Bewegung etwa 15–25 s).
- **keine Atmung erkennbar**: ruhig, aber seit mindestens 12 s (bzw. 1,5 typischen Atemzügen) kein Atemzug: Luft angehalten,
  oder die Atmung ist zu flach für den Gurt.

Verfahren (`resp.py`, Parameter `RESP_*` in `config.py`): Bewegung = Effektivwert über 1 s der Beschleunigung oberhalb 1 Hz, Grenze
15 mg. Ruhe: auf 10 Hz mitteln, Bandpass 0,08–0,7 Hz (5–42 Atemzüge/min) je Achse; die Atemrichtung lernt das Verfahren als
Hauptachse der letzten 20 s (sie hängt von Haltung und Sitz des Gurts ab). Atemzüge = Wendepunkte mit Hysterese (30 % der
Schwankung der letzten 10 s, mindestens 1,2 mg, also über dem Rauschen beim Luftanhalten); ein Extremwert, der älter als 6 s
ist, zählt nicht mehr (langsames Absinken beim Luftanhalten ist kein Atemzug). Frequenz = Median der letzten 5 Atemzugabstände.
Welches Ende des Atemzugs den Punkt bekommt (Ein‑ oder Ausatmen), hängt davon ab, wie der Gurt sitzt.

**Geprüft an einem geführten Atem‑Parcours** (1 Person, 12 min, Atemtakt vorgegeben, Phasenzeiten auf Millisekunden
protokolliert):

| Abschnitt (je 1 min) | vorgegeben | Atemzüge erkannt | angezeigte Frequenz am Ende |
|---|---|---|---|
| Sitzen, 5 s ein / 5 s aus (Beginn unregelmäßig geatmet) | 6/min | 8 | 6,5/min |
| Sitzen, 2 s ein / 2 s aus | 15/min | 14 | 16,7/min (Median im Abschnitt 14,3) |
| Sitzen, 4 s ein / 6 s aus | 6/min | 7 | 6,5/min |
| Stehen, nach dem Aufstehen | 12/min | 9 (erst nach der Ruhezeit) | 12,0/min |
| Sitzen, nach dem Hinsetzen | 8/min | 6 (erst nach der Ruhezeit) | 8,0/min |
| Luft anhalten 20 s | – | kein falscher Atemzug | „keine Atmung erkennbar“ |
| Sprechen / Arme bewegen / Gehen | – | keine | 95 % / 100 % / 100 % der Zeit „Bewegung“ |

Die Frequenz folgt einem Wechsel mit etwa 5 Atemzügen Verzögerung: bei 12/min nach rund 25 s, bei 6/min erst nach knapp einer
Minute. Ein kürzeres Fenster (3 Atemzüge) war an diesen Daten kaum schneller, aber deutlich unruhiger (bis 5/min daneben).

Die Messung lässt sich mit dem Atem‑Parcours in [parcours/](../parcours/README.md) wiederholen.

Grenzen: Sprechen gilt als Bewegung (keine Aussage). Sehr flache Ruheatmung (unter etwa 3 mg) wird teils nicht erkannt. Nur an
einer Person geprüft.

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
  pmd.py        Polar‑Datenformate (EKG‑ und ACC‑Pakete, Startbefehle, Steuer‑Antworten, Herzfrequenz), reine Funktionen
  straps.py     Strap (echter H10 über bleak, eigene Wiederverbindung) und SimStrap; scan()
  rpeak.py      Online‑R‑Zacken‑Erkennung, reine Logik
  hrv.py        RR, Artefakte, RMSSD, bpm, reine Logik
  resp.py       Atmung aus der Beschleunigung (Bewegungsprüfung, Atemrichtung, Atemzüge, Frequenz), reine Logik
  names.py      Kennungen, Farben und gespeicherte Gurte (data/names.json)
  settings.py   serverweite Einstellungen: RMSSD‑Fenster, automatisch verbinden (data/settings.json)
  jsonfile.py   JSON laden / atomar speichern
  problems.py   Meldungen an die Seiten als Code + Werte (Problem); den Text wählt die Seite in ihrer Sprache
  hub.py        verwaltet die Gurte, nummeriert die EKG‑ und ACC‑Werte (SampleTrack), R‑Zacken und Atmung pro Gurt, Vorlauf für neue Seiten,
                verteilt Nachrichten an die Browser; Hintergrundsuche fürs automatische Verbinden; bpm‑Feed
  server.py     aiohttp: Seiten, JSON‑API, WebSocket /ws (alles) und /ws/<wer>/bpm (nur Herzfrequenz)
  record.py     Aufnahme‑Werkzeug: schreibt die Nachrichten eines laufenden Servers als JSON‑Zeilen (python -m ecglive.record)
  __main__.py   Kommandozeile
  web/          control.html/js (Steuerung), view.html/js (Ansichten), common.js, style.css,
                i18n.json (alle Texte, de und en) + i18n.js (Sprachwahl, t())
tests/          unittest, ohne Bluetooth
parcours/       Atem‑Testparcours (eigene Seite, zum Prüfen der Atemerkennung)
```

Alles läuft auf einer asyncio‑Schleife. Datenfluss: Gurt → `Strap` → `Hub` (Nummerierung, R‑Zacken, HRV, Atmung) → JSON über WebSocket →
`view.js` (Ringpuffer je Gurt, gemeinsame Zeitachse, Canvas). Die Schnittstellen stehen jeweils oben in der Datei. Eine neue
Darstellung ist ein Eintrag in `PANELS` in `web/view.js`. Neue Texte kommen in beide Sprachen von `web/i18n.json`; Fehler aus
dem Server sind `Problem("code", …)` mit einem Text `problem.code` dort. Die 16 Farben stehen als `--c0` … `--c15` (hell/dunkel) in `style.css`.

Wiederverbindung: scheitert ein Verbindungsversuch, wird die Adresse neu gesucht und ein neuer Client gebaut (macOS hält sonst
veraltete Geräteeinträge); nach 3 Fehlversuchen Meldung und weiter mit wachsender Pause (bis 5 s).

## Testen

`sh test.sh` (etwa 10 s, kein Bluetooth nötig). Geprüft werden Datenformate, Lücken‑Nummerierung, Verbindungslogik gegen einen
nachgebauten Bluetooth‑Client, R‑Zacken (sauber, invertiert, 45–180 bpm, Rauschen, Amplitudenabfall, hohe T‑Welle, Artefakte),
RR/RMSSD gegen Handrechnung, Atmung (Takt 6–15/min, beliebige Atemrichtung, Bewegung, Luftanhalten mit Drift, flache Atemzüge nach einem Seufzer, Lücken), Fensterwechsel, Kennungen, Farbvergabe und ‑tausch, Einstellungen, automatisches Verbinden (Runden, von Hand getrennte Gurte, Abschalten während einer Suche), bpm‑Feed (pro Schlag, null bei Ende, Filter nach Kennung/ID), HTTP‑Endpunkte und Fehler‑Codes, Vollständigkeit der Texte (jeder
benutzte Text in beiden Sprachen, gleiche Platzhalter, keine verwaisten), Origin‑Prüfung und WebSocket. Ausprobieren ohne Gurt: `sh run.sh --sim 3`.

## Sicherheit

- Standardmäßig nur `127.0.0.1`. Jede Anfrage mit `Origin`‑Header muss vom eigenen Server stammen, POSTs müssen JSON sein:
  andere Webseiten im selben Browser können die Gurte nicht steuern. Die Ansichten dürfen in iframes eingebettet werden.
  Ausnahme nur für den Lese‑Socket `/ws/<wer>/bpm`: Ihn dürfen auch die Webseiten aus `config.BPM_WS_ORIGINS` und
  `--allow-origin` öffnen (z. B. die Präsentation auf Port 8000). Steuerung und der volle Datenstrom `/ws` bleiben dem eigenen
  Server vorbehalten. `localhost` und `127.0.0.1` zählen als verschiedene Origins; eine als Datei geöffnete Seite (`Origin: null`)
  wird nie zugelassen. Programme ohne `Origin` (Skripte) dürfen lesen.
- Automatisch verbinden koppelt jeden Polar H10 in Funkreichweite, auch fremde. Nur einschalten, wenn das gewollt ist.
- **Bekannte Abkürzung:** kein Login, kein TLS. Mit `--host 0.0.0.0` kann jeder im Netz zusehen und Gurte trennen (Warnung im Log).
- Der Server speichert und loggt keine Messwerte (nur das Aufnahme‑Werkzeug, wenn man es startet); `data/` enthält nur Kennungen, Farben, Gurt‑Adressen und die Einstellungen.

Die vorherige Version (PyQt‑Aufnahme‑App für die Atemstudie) liegt als `../TEX_old_2026-12-12.tar.gz`.
