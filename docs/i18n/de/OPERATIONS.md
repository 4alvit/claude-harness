# Betrieb, Ergebnisprüfung und Fehlerbehebung

[Deutsches README](../../../README.de.md) · [Installation](INSTALLATION.md) ·
[Englische Betriebsreferenz](../../OPERATIONS_AND_RUNTIME.md) · [Fehlerreferenz](../../TROUBLESHOOTING.md)

Dieser Leitfaden ergänzt die maßgeblichen englischen Verträge. Befehle, JSON-Felder,
Modellnamen und IDs bleiben unverändert. Ersetzen Sie Beispielpfade und `RUN_ID`
durch echte Werte. Arbeiten Sie im eingerichteten Harness mit passendem Python.

## Aufgabe eingrenzen

Definieren Sie Ziel, Arbeitsverzeichnis, zulässige Änderungen, Werkzeuge,
Zeit-/Schrittlimits und prüfbare Abnahmekriterien. Erteilen Sie einer Leseaufgabe
keine Schreibrechte. Ein Review ist hilfreich, ersetzt aber keine beobachtbaren
Prüfergebnisse. Verfügbare Profile und Skills:

```bash
python3 bin/harness profiles
python3 bin/harness skills
python3 bin/doctor --profile workspace
```

Native Aufgaben verwenden `sonnet` oder ein anderes zugelassenes Claude-Modell;
FCC-Aufgaben einen geprüften FCC-Namen wie `north`. Die Bereitschaft eines Adapters
beweist nicht den tatsächlichen Zugriff auf ein Konto oder einen Dienst.

## Kleiner Kontext, konkrete Werkzeuge

Dieses native Beispiel liest und sucht, ohne Dateien zu ändern:

```bash
python3 bin/harness run --profile workspace --model sonnet \
  --workdir /absolute/path/to/project --only-tools Read,Glob,Grep \
  --timeout 180 --max-turns 8 \
  --prompt 'Inspect the repository documentation. Identify three concrete inconsistencies, cite files, and distinguish observations from assumptions. Do not edit.'
```

Ersetzen Sie den Pfad. Die englische Beispielaufgabe bleibt zum Vergleich der
Anleitungen identisch; eigene Aufgaben dürfen Deutsch verwenden. Fordern Sie
die gewünschte Antwortsprache ausdrücklich an. `--skill NAME` nur bei Bedarf
hinzufügen, `--dry-run` zur Prüfung des Aufrufaufbaus verwenden.

`--workdir` ist keine Dateisystem-Sandbox. Isolierte Bearbeitungs-Worktrees erzeugt
der Koordinator im Modus `edit`, nicht jeder direkte CLI-Lauf. Native Startanweisungen
sind auf 64 KiB UTF-8 begrenzt, ohne Claudes Systemprompt und Werkzeugschemata.
FCC hat zusätzliche Anfrageprüfungen. [Rezepte](../../TASK_RECIPES.md) · [Kontext](../../CONTEXT_BUDGET.md).

## Koordinieren und sicher fortsetzen

Der MCP-Ablauf lautet `harness_capabilities`, `harness_submit`, `harness_wait`,
`harness_result`; Abbruch erfolgt mit `harness_cancel`. Speichern Sie Auftrags-ID,
Wartecursor und `idempotency_key`. Geht eine Antwort auf die Abgabe verloren,
verwenden Sie für dieselbe Abgabe denselben Schlüssel und identischen Inhalt.
Ein neuer Schlüssel bedeutet eine neue Aufgabe und kann Wirkungen duplizieren.
Ein Warte-Timeout storniert nichts. Lesen Sie weitere Seiten bei `has_more`.
[Exakte API](../../COORDINATOR_API.md).

Implementierung, Host-Prüfungen und unabhängige Reviewer müssen denselben
Codekandidaten untersuchen. Ist Push oder Merge unklar, zuerst den tatsächlichen
Remote-Stand prüfen, statt erneut zu publizieren.

## Unabhängige Abnahme

Trennen Sie Prozessende, gültigen Modellbericht, tatsächlich ausgeführte Prüfungen
und unabhängige Abnahme. HTTP 200 oder eine vollständige Antwort beweisen keine
korrekte Änderung. Zitate am Original prüfen, Berechnungen aus Eingaben nachrechnen,
Logs vollständig lesen und den Diff dem richtigen Kandidaten zuordnen.
Eine begrenzte Textansicht rechtfertigt keine Behauptung einer vollständigen Prüfung.
[Ergebnissemantik](../../RESULTS.md) · [Beweisverträge](../../EVIDENCE_TASK_CONTRACTS.md).

```bash
python3 bin/harness list --limit 10
python3 bin/harness status RUN_ID
python3 bin/harness stop RUN_ID --wait 10
```

Diese Befehle verwenden direkte Lauf-IDs, nicht `job-...` des Koordinators.
Abbruch beendet eigene Prozesse, macht Änderungen aber nicht rückgängig.
Private Nachweise liegen unter `.runs/<run-id>/` und gehören nicht in Git.

## Iterative Repository-Pflege

Nutzen Sie [Wartungskampagnen](../../REPOSITORY_MAINTENANCE.md) und
[Code-Workflows](../../CODE_WORKFLOWS.md). Pro Runde Ziel und Basis festhalten,
Defekt reproduzieren, unabhängige Arbeiten aufteilen, implementieren und den
Kandidaten mit passenden Tests und einem unabhängigen Review prüfen.
Abdeckung über 80 % ist nur sinnvoll, wenn die Messgröße und aussagekräftige
Tests definiert sind. Ein Prozentwert ersetzt kein korrektes Verhalten.

Erst freigegebene Ergebnisse mit signierten Commits veröffentlichen, CI am
richtigen Commit prüfen und Fehler korrigieren. Die Anleitung bietet 2/5/300
Versuche und beaufsichtigte Fortsetzung. Der [Scheduler](../../CAMPAIGNS.md)
begrenzt Runden; er garantiert keine unbeaufsichtigte Verbesserung für immer.
Ohne belegbaren Fortschritt Ziel oder Ansatz neu bewerten.

## Workbench und Sprache

Die [Workbench](../../WORKBENCH.md) bietet Projekte, Terminals, Aufträge und
Ergebnisse. Die Sprache wird auf Anmeldeseite oder Werkzeugleiste gewählt und
lokal im Browser gespeichert. Unterstützt sind Englisch, Russisch, Deutsch,
Spanisch und Französisch. Terminalausgabe, Quellcode, Modelltexte, API-Diagnosen
und Protokollwerte bleiben im Original. [Sprachregeln](../../INTERNATIONALIZATION.md).
Zugriff und HTTPS sind in [Workbench-Zugang](../../WORKBENCH_ACCESS.md) beschrieben.

## Häufige Fehler

- **`Transport closed`:** Prüfen Sie die Laufzeitidentität im betroffenen Client
  und folgen Sie [MCP-Wiederverbindung](../../INSTALLATION.md#reconnect-the-parent-mcp-client).
  Ein anderer funktionierender Client beweist keine Reparatur dieser Sitzung.
- **Inkompatibler Launcher:** Backend, Python, Version und Quellcode-Fingerabdruck
  prüfen. Nicht die Prüfungen deaktivieren, um eine fremde Version durchzulassen.
- **429/503 oder fehlendes Modell:** Bericht behalten, in FCC `bin/models list`
  und `bin/models health` prüfen, Hinweise beachten und nur begrenzt wiederholen.
  Health liest Historie; es bestätigt keine zukünftige Verfügbarkeit.
- **Kontext zu groß:** Werkzeuge, Skills und Eingaben reduzieren; belegte Ergebnisse
  kompakt an die nächste Stufe übergeben. Native Bytes sind keine exakten Tokens.
- **npm nur im eigenen Terminal erreichbar:** `bash scripts/install-gateway-direct.sh`
  dort ausführen und den ausgegebenen Logpfad aufbewahren. TLS-Prüfung nicht abschalten.
- **Lokales Modell gestoppt:** Das ist zulässig. `bin/local-model status` prüfen,
  mit `start` ausdrücklich starten und mit `stop` beenden. Fehlende Gewichte nur
  durch explizite Installation wiederherstellen, nicht durch Cloud-Fallback.
- **GUI-/Seitenzugriff fehlt:** Rechte der tatsächlichen Elternanwendung und den
  einzelnen Tab-/Website-Zugriff prüfen. Eine ausdrückliche Sperre nicht umgehen.

## Diagnosebericht und Veröffentlichung

Notieren Sie Revision, Backend, Profil, Modell, Auftrags-/Lauf-ID, Fehlercode,
tatsächlich ausgeführte Prüfungen und offene Punkte. Zugangsdaten und unnötige
private Inhalte aus weitergegebenen Logs entfernen.
Ändern Sie englische Referenzen und betroffene Übersetzungen gemeinsam, prüfen
Sie Links/Diagramme und führen Sie passende Tests aus. [Veröffentlichung](../../DEVELOPMENT.md)
und [Abnahme nach Updates](../../examples/post-upgrade/README.md) bleiben getrennte Schritte.
