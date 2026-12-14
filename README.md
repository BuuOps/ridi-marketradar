# MarktRadar

Weboberfläche für die Marktsuche. MarktRadar hat keine Qdrant-Zugangsdaten, sondern
schickt Suchen an den Container aus dem Repo **ridi-data-sources**, der mit Qdrant spricht.

## Start (Docker Desktop)

1. `.env.example` nach `.env` kopieren, `QDRANT_URL` und `QDRANT_API_KEY` (Read-only) eintragen.
2. In `docker-compose.yml` bei `DATASOURCES_REPO` die URL zum Repo ridi-data-sources eintragen
   (oder in `.env` setzen).
3. `docker compose up --build`
4. http://localhost:8000 öffnen, Strg+K, z. B. „smart lighting“ suchen.

## Bericht je Domäne

Berichte werden **im Voraus erzeugt und gespeichert**. Klick auf eine Domäne im Radar (z. B. „Vernetzung & Sensorik“) zeigt unten
rechts den Button **Bericht: <Domäne>**. Er öffnet den Dialog mit dem gespeicherten Bericht samt Datum, Prompt-Version und Modell.
Gibt es noch keinen, steht dort „Noch kein Bericht“. Der Button **Bericht** in der Kopfzeile öffnet denselben Dialog. Der Bericht ist **kurz** (je Eintrag höchstens 85 Wörter, keine Obergrenze für Gesamtlänge und Anzahl) und
beantwortet je Neuigkeit oder Trend nur vier Fragen: Was ist neu? Warum ist es relevant? Wie ist die Relevanz bewertet? Wie soll damit
verfahren werden (Stufe im Radar: Observe, Evaluate, Take action)? Jede brauchbare Quelle (Stufe 2 oder höher) bekommt einen Eintrag, am Ende steht eine Zeile „Run“ mit Modell,
Prompt-Version, Eingabe und den genutzten Records. Quellen ohne Befund (Stufe 1) stehen nur in einem Schlusssatz „Not rated“. Die ausführliche Gliederung
(Auswirkungstabellen, Plan, Roadmap, Risiken, Monitoring, Quellentabellen) gibt es nicht mehr. Die frühere lange Fassung des
Prompts steht in der Git-Historie.

Ablauf beim Erzeugen: Der Server sucht über den Data-Sources-Container passende Textstellen in Qdrant → der Prompt wird gefüllt →
ein LLM schreibt den Bericht → der Server speichert ihn.

### Berichte erzeugen

- **Im Dialog:** **Neu erzeugen** (bzw. **Bericht erstellen**) für die gewählte Domäne, **Alle erzeugen** für alle (mit Rückfrage).
- **Mit Fokus, erwarteter Stufe, Beispielkontext oder abgewählter Quelle** (siehe unten) heißt der Button **Angereicherter Prompt**. Er ruft kein LLM auf, sondern
  sucht die Treffer, baut den Prompt und zeigt ihn im Tab „Prompt“ zum Kopieren. Es wird kein Bericht gespeichert. Ohne diese
  Angaben erzeugt der Button den Standardbericht (**Bericht erstellen** bzw. **Neu erzeugen**).
- **Per Befehl** (Marktradar muss laufen; der API-Key bleibt im Container):

  ```powershell
  py tools/generate_reports.py                  # alle Domänen
  py tools/generate_reports.py --domains T1,L   # nur diese
  ```

„Alle erzeugen“ läuft im Hintergrund, eine Domäne nach der anderen. Der Dialog darf dabei geschlossen werden. Ein Neustart des
Containers bricht den Lauf ab, fertige Berichte bleiben gespeichert.

### Fokus und erwartete Stufe

Zwei optionale Angaben im Dialog machen aus dem Standardbericht einen **angereicherten Prompt** (Button „Angereicherter Prompt“, kein
KI-Aufruf, nichts wird gespeichert):

- **Fokus:** Begriffe aus dem Radar, z. B. `Bluetooth and NFC` (am besten englische Stichworte, höchstens 300 Zeichen).
- **Erwartete Stufe:** die Stufe, die der Radar dem Thema gibt: Nicht bewertet, Beobachten, Prüfen oder Jetzt handeln
  (im Prompt: Not rated, Observe, Evaluate, Take action).

Beide stehen im Systemprompt (Abschnitt DOMAIN) in je einer Zeile mit Platzhalter, `{{EXPECTED_LEVEL}}` und `{{CLICK_FOCUS}}`
(plus `{{DOMAIN_NAME}}`). Ist eine Angabe leer, **entfällt die ganze Zeile** (`report.py`, `_fill`). Der Standardbericht ohne
Fokus und Stufe bleibt also unverändert. Die Nutzernachricht enthält nur noch Domäne und Records.

Die erwartete Stufe ist nur ein **Vergleichswert**. Die Stufen bestimmt allein der LEVEL TEST aus den Records. Weichen sie ab,
sagt der Bericht das einmal im Satz unter der Überschrift. Der Fokus betont nur im Text, er ändert weder Auswahl noch Stufen noch
Struktur. Findet kein Record die Fokus-Begriffe, steht das im selben Satz.

**Suche nach dem Fokus.** Die Suche war schon eine Vektorsuche (Qdrant erzeugt den Vektor der Anfrage mit dem
Embedding-Modell). Neu ist, wie der Fokus gesucht wird: nicht mehr dem langen Stichwortsatz der Domäne vorangestellt, wo er
im Vektor verwässert, sondern als **zwei eigene Anfragen**: (1) der Fokus allein, (2) „Fokus in Domäne: Umfang“. Dazu kommen
wie bisher die zwei Domänen-Anfragen. Treffer der Fokus-Anfragen behalten mindestens **60 %** der Plätze (`FOCUS_SHARE` in
`report.py`), den Rest füllen die besten Treffer aller Anfragen. Eine Anfrage mit Zeitüberschreitung oder Serverfehler wird
einmal wiederholt. Im Tab „Kontext“ zeigt die Spalte „Fokus“, welche Treffer die Fokus-Anfragen gefunden haben.

Für den späteren Radar-Klick gibt es den Einstieg `window.MarktradarReport.open('T2', { focus: 'Bluetooth and NFC', level: 'Evaluate' })`.
Der Radar ruft ihn noch nicht auf.

### Ontologie (optional)

Das Radar kann Fakten aus der Ontologie (Repo **RIDI-Knowledge-Graph**, Apache Jena Fuseki mit Middleware) als **zweite Quelle** in den
Prompt nehmen. Die Ontologie bleibt ein eigener Dienst. Das Radar ruft nur ihre Lese-API auf (`/api/v1/examples?tag=domain` und
`/api/v1/query`), es schreibt nichts und liest nie direkt aus Fuseki.

1. Im Ordner der Ontologie-Repo: `docker compose up --build -d`, dann `http://localhost:8100/api/v1/health` prüfen (`ok`).
2. In der `.env` des Radars: `ONTOLOGY_URL=http://host.docker.internal:8100` (leer = aus). Hat die Ontologie `API_KEYS`, auch
   `ONTOLOGY_API_KEY=...` setzen. Radar neu starten.
3. Im Dialog zeigt der Tab „Kontext“ eine Zeile „Ontologie: n Zeilen im Prompt“, oder den Grund, warum nichts kam.

Welche Zeilen kommen, bestimmt die Domänenabfrage der Ontologie (`queries/domains/<Domäne>.rq` in deren Repo). Die Domäne `CI` des Radars
heißt dort `X`. Die Zeilen stehen in der Nutzernachricht und sind im Systemprompt als zweite Quelle erklärt (Abschnitt ONTOLOGY FACTS).

**Wie die Ontologie bewertet wird (ab Prompt-Version nach dem 13.12.):** Die Zeilen fließen in die Bewertung ein, bleiben aber getrennt
von den Records:

- Jede genutzte Zeile bekommt eine Referenz `O1`, `O2` … (nie einen Record-Buchstaben) und wird im Text als „ontology“ gekennzeichnet.
  Die Record-Buchstaben werden nur aus den Records vergeben und ändern sich nicht, wenn Zeilen dazukommen.
- Die Zeilen durchlaufen den **LEVEL TEST** wie Records. Als „Text“ einer Zeile gelten Label, Beschreibung, `evidenceStatus` und
  Relevanz. Eine Zeile, die nur etwas benennt (Ankündigung, Beispiel) und keine Aussage zu Technik, Anforderung, Markt oder Regel macht,
  hat keinen Befund: Stufe 1. Eine Einschränkung, die die Zeile über sich selbst nennt („illustrative example“, „not a verified
  product“), wird im Bericht als Grenze genannt, ändert aber die Stufe nicht.
- Nennt eine Zeile denselben Standard oder dieselbe Funktion wie ein Record, gehört sie zu dessen Entwicklung (z. B. `A+O1`).
  Deckt kein Record sie ab, bildet sie eine eigene Entwicklung. Die Stufe einer Entwicklung ist die höchste unter ihren Records und
  Zeilen. Ein Record-Level ändert eine Zeile nie. Stufe 4 erreicht eine Zeile nur mit den Belegen, die Stufe 4 verlangt.
- Zeilen erscheinen im Bericht mit ihrer Referenz (`O1` …) und als „ontology“ gekennzeichnet. Die Run-Zeile am Ende nennt, wie viele
  Zeilen geliefert und genutzt wurden.
- **Wirkung:** Die Ontologie kann damit die Stufen eines Berichts verändern. Läufe mit und ohne Ontologie sind nicht mehr direkt
  vergleichbar (zum Vergleich `"ontology": false` an `/api/report` senden). Die Beispielzeilen der Ontologie (`ridi:Example…`) werden
  wie die übrigen behandelt. Ihre Selbstauskunft „nicht verifiziertes Produkt“ steht im Bericht als Grenze.

**Quellen im Dialog an- und abwählen.** Unter „Kontext“ und „Erwartete Stufe“ gibt es zwei Kontrollkästchen, beide standardmäßig an:

| Kontrollkästchen | Aus bedeutet | Prompt |
|---|---|---|
| **Sources (Qdrant-Records)** | keine Textstellen aus der Dokumentensammlung, es wird nicht in Qdrant gesucht | Der Systemprompt bekommt den Abschnitt NO COLLECTION RECORDS, die Nutzernachricht nennt keine Records. Mit Ontologie entsteht der Bericht nur aus den Ontologie-Zeilen (Stufe höchstens Observe, keine Record-Buchstaben). Ohne Ontologie entsteht die Kurzform. |
| **Ontologie** | keine Ontologie-Zeilen | Der Abschnitt ONTOLOGY FACTS und der Zeilenblock entfallen (wie bei ausgeschalteter Ontologie). |

Ist keine Ontologie eingerichtet (`ONTOLOGY_URL` leer), ist ihr Kästchen aus und gesperrt. Ist eines der Kästchen aus, heißt der Button
„Angereicherter Prompt“: Es entsteht nur der Prompt (Tab „Prompt“), kein KI-Aufruf und kein gespeicherter Bericht. Der Standardbericht
(beide an) bleibt unverändert. Über die API (`POST /api/report`, Felder `sources` und `ontology`, Standard `true`) lässt sich auch ein Bericht
mit abgewählter Quelle erzeugen. Er wird als `kind: focus` gespeichert (Metadaten `sources_requested`, `ontology_requested`) und ersetzt
den Standardbericht nicht.

Ist die Ontologie aus oder nicht erreichbar, entfällt dieser Teil des Prompts ganz, der Bericht entsteht wie bisher. Der Stand steht in
der Antwort von `/api/report` (`ontology.status`: `ok`, `empty`, `error`, `off`) und im Metadatenblock gespeicherter Berichte
(`ontology_rows`). Die Prompt-Version ändert sich durch diese Erweiterung, vorhandene Standardberichte gelten danach als „veraltet“ und
werden mit **Alle erzeugen** neu erzeugt.

### Nachts erzeugen (Windows-Aufgabenplanung)

Einmal in PowerShell ausführen, täglich um 02:00 Uhr (Pfad anpassen):

```powershell
$aktion  = New-ScheduledTaskAction -Execute "py" -Argument "tools\generate_reports.py" -WorkingDirectory "C:\Projekte\marktradar"
$zeit    = New-ScheduledTaskTrigger -Daily -At 02:00
Register-ScheduledTask -TaskName "Marktradar Berichte" -Action $aktion -Trigger $zeit
```

Der Rechner muss dann laufen (nicht im Ruhezustand), Docker Desktop und die Container müssen gestartet sein. Jeder Lauf kostet bis zu
10 KI-Aufrufe. Entfernen: `Unregister-ScheduledTask -TaskName "Marktradar Berichte"`.
Ein automatischer Start nach neuen Daten ist nicht eingebaut. Nach einem Datenimport den Befehl selbst aufrufen.

### Speicherung

Jeder erzeugte Bericht ist eine eigene Datei: `data/reports/<Domäne>/<Zeit in UTC>_<Sprache>_<Art>.md`. Alte Berichte bleiben erhalten.
Am Anfang steht ein Metadatenblock (YAML, jeder Wert als JSON geschrieben): `id`, `created`, `domain`, `domain_name`, `kind`,
`language`, `prompt_version`, `report_version`, `model`, `context_source`, `focus`, `level`, `truncated`, `record_count`,
`ontology_rows`, `chunk_ids`, `focus_chunk_ids`, `point_ids`. `chunk_ids` und `point_ids` nennen alle Records, die **an die KI gingen**, `focus_chunk_ids` die davon, die die Fokus-Anfragen gefunden haben. Welche der Bericht nutzt, steht in seinem Text.
Es wird nichts aus dem Berichtstext ausgewertet. Das ist für die spätere Ontologie offen (auch ihr Eingabeformat).

| Art (`kind`) | Bedeutung | Wird im Radar als Bericht der Domäne gezeigt |
|---|---|---|
| `standard` | Qdrant, ohne Fokus, Standardsprache, vollständig | ja, der neueste |
| `focus` | mit Fokus-Text oder erwarteter Stufe | nein |
| `test` | aus dem Beispielkontext | nein |
| `language` | andere Sprache (z. B. `check_reports.py --language German`) | nein |
| `incomplete` | am Token-Limit abgeschnitten | nein |

Schlägt eine Erzeugung fehl, bleibt der bisherige Bericht stehen. Liefert die Suche ohne Fehler keine Treffer, entsteht die Kurzform
(ein bis zwei Sätze, höchstens 80 Wörter) und wird der neue Standardbericht. Die Trefferzahl steht im Dialog und in der Ausgabe von `generate_reports.py`.
Zusatzberichte sind nach dem Domänenwechsel nicht mehr im Dialog zu sehen, nur noch als Datei.
`tools/check_reports.py` erzeugt über denselben Weg: Auch seine Berichte werden gespeichert, ein Lauf mit Qdrant in der
Standardsprache liefert also neue Standardberichte.

Zeigt der Dialog den Hinweis, dass der Prompt oder die Domänenwerte geändert wurden, stimmt die Prompt-Version nicht mehr überein.
Neue Daten in Qdrant erkennt er nicht.

Die Speicherschicht steckt nur in `report_store.py` (Methoden `save`, `latest`, `overview`) und lässt sich dort austauschen.

### Einstellungen (`.env`)

- `REPORT_LANGUAGE`: Sprache der Berichte, `English` (Standard) oder `German`. Im Dialog gibt es keine Sprachwahl. Die Oberfläche
  bleibt DE/EN. Nach einer Umstellung zeigt das Radar nur Berichte der neuen Sprache.
- `REPORT_MODE`: `stored` (Standard) oder `live`. Bei `live` erzeugt der Klick auf **Bericht: <Domäne>** sofort einen neuen Bericht
  (ein KI-Aufruf je Klick) und es wird kein gespeicherter angezeigt. Erzeugte Berichte werden trotzdem gespeichert.

**Testen in drei Stufen**
1. *Ohne KI-Zugang, ohne Qdrant:* Kontext „Beispielkontext“ wählen, **Angereicherter Prompt**, den Prompt kopieren und in einen Chat einfügen.
   Vergleiche das Ergebnis mit `Bericht_Prompt.pdf`.
2. *Mit Qdrant, ohne KI:* Kontext „Qdrant (live)“ wählen und einen Fokus eintragen (z. B. `Bluetooth`), dann **Angereicherter Prompt**. Der Tab „Kontext“ zeigt, welche Treffer gefunden wurden.
3. *Komplett:* in `.env` `ANTHROPIC_API_KEY=...` setzen (oder `LLM_PROVIDER=ollama`), neu starten, **Bericht erstellen**.

**Dateien**
- `prompts/report_system.txt`, `prompts/report_user.txt`: der Prompt mit Platzhaltern `{{...}}`.
- `prompts/domains.json`: je Domäne Umfang, Leitfragen, erwartete Belege, Sammlungs-Kategorien und Suchanfrage.
- `prompts/sample_context.json`: Beispielkontext aus dem Bericht.
- `report.py`: Erzeugung (holt den Kontext mit Fokus-Suche, baut den Prompt, ruft das LLM). Nur Standardbibliothek.
- `report_jobs.py`: erzeugt und speichert, einzeln oder als Hintergrundlauf.
- `report_store.py`: Speicherung.
- `tools/generate_reports.py`: Berichte im Voraus erzeugen.

Der MarktRadar-Container hält mit `ANTHROPIC_API_KEY` jetzt erstmals einen Schlüssel. Deshalb ist Port 8000 nur noch von diesem
Rechner aus erreichbar (`127.0.0.1:8000:8000` in `docker-compose.yml`). Den Schlüssel nie committen (`.env` ist ausgeschlossen).

## Lokale Entwicklung mit beiden Repos

Beide Repos nebeneinander klonen (`marktradar/` und `ridi-data-sources/`), dann in `marktradar/`:

    docker compose -f docker-compose.yml -f docker-compose.local.yml up --build

## Ohne Docker

Data Sources starten (`py interface_server.py`), dann hier `py server.py`, http://127.0.0.1:8000.
Berichte liegen dann in `data/reports` neben `server.py` (anderer Ort: `REPORTS_DIR`).

### Mehrere Domänen automatisch prüfen

```powershell
py tools/check_reports.py --prompt-only          # nur Prompts bauen, alle 10 Domänen (ohne KI)
py tools/check_reports.py --domains T1,L,S       # echte Berichte (Marktradar + Data Sources + API-Key nötig)
py tools/check_reports.py --context sample       # Kontrolle: T2-Beispieldaten in allen Domänen
py tools/check_reports.py --language German
```

Ergebnisse liegen in `report_tests/<Datum>/`. Das Skript prüft den kurzen Aufbau (je Eintrag vier beschriftete
Zeilen und etwa 85 Wörter, keine Tabellen, keine Abschnitte der früheren langen Fassung, Run-Zeile am Ende),
die Stufenregeln (Stufe 3 oder 4 nur bei genug Records oder Ontologie-Zeilen), Meta-Wörter („system prompt“), T2-Begriffe in fremden
Domänen und Zahlen ohne Beleg im Kontext. Inhaltliche Richtigkeit prüft es nicht. Die Beschriftungen werden nur auf Englisch geprüft.
