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

Klick auf eine Domäne im Radar (z. B. „Vernetzung & Sensorik“) zeigt unten rechts den Button **Bericht: <Domäne>**. Der Button
**Bericht** in der Kopfzeile öffnet denselben Dialog. Der Bericht hat immer dieselbe Gliederung (Vorlage: Bericht „Networking and
Sensors“), nur der Inhalt richtet sich nach der Domäne und den Treffern aus der Quellen-Datenbank.

Ablauf: Domäne wählen → der Server sucht über den Data-Sources-Container passende Textstellen in Qdrant → der Prompt wird gefüllt →
(optional) ein LLM schreibt den Bericht.

**Testen in drei Stufen**
1. *Ohne KI-Zugang, ohne Qdrant:* Kontext „Beispielkontext“ wählen, **Prompt ansehen**, den Prompt kopieren und in einen Chat einfügen.
   Vergleiche das Ergebnis mit `Bericht_Prompt.pdf`.
2. *Mit Qdrant, ohne KI:* Kontext „Qdrant (live)“ wählen, **Prompt ansehen**. Der Tab „Kontext“ zeigt, welche Treffer gefunden wurden.
3. *Komplett:* in `.env` `ANTHROPIC_API_KEY=...` setzen (oder `LLM_PROVIDER=ollama`), neu starten, **Bericht erstellen**.

**Dateien**
- `prompts/report_system.txt`, `prompts/report_user.txt`: der Prompt mit Platzhaltern `{{...}}`.
- `prompts/domains.json`: je Domäne Umfang, Leitfragen, erwartete Belege, Sammlungs-Kategorien und Suchanfrage.
- `prompts/sample_context.json`: Beispielkontext aus dem Bericht.
- `report.py`: baut den Prompt, holt den Kontext, ruft das LLM. Nur Standardbibliothek.

Der MarktRadar-Container hält mit `ANTHROPIC_API_KEY` jetzt erstmals einen Schlüssel. Deshalb ist Port 8000 nur noch von diesem
Rechner aus erreichbar (`127.0.0.1:8000:8000` in `docker-compose.yml`). Den Schlüssel nie committen (`.env` ist ausgeschlossen).

## Lokale Entwicklung mit beiden Repos

Beide Repos nebeneinander klonen (`marktradar/` und `ridi-data-sources/`), dann in `marktradar/`:

    docker compose -f docker-compose.yml -f docker-compose.local.yml up --build

## Ohne Docker

Data Sources starten (`py interface_server.py`), dann hier `py server.py`, http://127.0.0.1:8000.

### Mehrere Domänen automatisch prüfen

```powershell
py tools/check_reports.py --prompt-only          # nur Prompts bauen, alle 10 Domänen (ohne KI)
py tools/check_reports.py --domains T1,L,S       # echte Berichte (Marktradar + Data Sources + API-Key nötig)
py tools/check_reports.py --context sample       # Kontrolle: T2-Beispieldaten in allen Domänen
py tools/check_reports.py --language German
```

Ergebnisse liegen in `report_tests/<Datum>/`. Das Skript prüft Struktur, 9 Wirkungsbereiche, 7 Quellenkategorien,
Rating-Regeln, Meta-Wörter ("system prompt"), T2-Begriffe in fremden Domänen und Zahlen ohne Beleg im Kontext.
Inhaltliche Richtigkeit prüft es nicht.
