# claude-harness

[English](README.md) · [Русский](README.ru.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md)

[Optionales Browsentic-Profil: explizite Installation, sieben Textwerkzeuge und Grenzen im laufenden Browser.](docs/BROWSENTIC.md)

[DeepSeek-Ideen und Evidenzdiagnose](docs/DEEPSEEK_ADOPTION.md) · [Optionaler dsh-pet-Begleiter](docs/DSH_PET.md) · [Android-Bildschirm mit scrcpy](docs/ANDROID_MIRRORING.md) · [Lokales GGUF importieren und zurücksetzen](docs/LOCAL_MODELS.md). Ausführliche Anleitungen auf Englisch.

![Workbench-Aufgabenformular in perspektivischer Ansicht mit Beispieldaten.](docs/screenshots/workbench-hero.png)

Echte Workbench-Oberfläche · synthetische Beispieldaten · [Originalaufnahme](docs/screenshots/workbench-task.jpg) · [Aufnahmeverfahren](docs/screenshots/README.md)

Claude-Aufgaben mit begrenzter Laufzeit und gezielt ausgewählten Werkzeugen ausführen,
über ein CLI koordinieren und anhand gespeicherter Nachweise prüfen. Der Harness
läuft auf Ihrem Rechner und ergänzt Claude Code um dauerhafte Aufträge,
Code-Reviews und eine optionale Workbench im Browser.

**Nur Claude Code** genügt auf macOS oder Linux. Alternativ bietet das **FCC-Backend**
ausdrücklich gewählte kostenlose Cloud-Routen und ein optionales lokales Modell
auf Apple Silicon. Der native Betrieb benötigt weder FCC noch OpenCode, agy oder Gateway.

Die optionale [ARTEMIS-Integration für Android](docs/ARTEMIS.md) ergänzt `mobile-observe` und `mobile` für ein ausdrücklich konfiguriertes Gerät. Installation und Zielkonfiguration erfolgen separat; Standardprofile und Anfangskontext bleiben unverändert.

[Evidence-Ausgabe messen und native/FCC vergleichen](docs/EVIDENCE_EFFICIENCY.md) — Anleitung auf Englisch.

[Agentenstrategien vergleichen](docs/HARNESS_EXPERIMENTS.md): begrenzte native/FCC-Experimente mit festem Ziel, unveränderter Ausgangsvariante und ausdrücklicher Auswahl durch den Koordinator. Anleitung auf Englisch.

[Zeitlich begrenzte Modellangebote](docs/TEMPORARY_MODEL_ROUTES.md): Preis und Ablauf prüfen, die Route testen und den bisherigen Anbieter beibehalten. Anleitung auf Englisch.

[Quellcode-Betas und Integritätsprüfung](docs/RELEASES.md) erläutern den Inhalt der Vorschau und die noch ausstehende Release-Qualifizierung (auf Englisch).

[Kompakte Browseransichten und Aktionsprüfungen](docs/BROWSER_EFFICIENCY.md): DOM-Identität, Bereitschaft und unabhängige Ergebnisprüfung (englische Referenz).

[Provider-Kandidaten](docs/PROVIDER_CANDIDATES.md): Offline-Katalog, Updates mit Quellenprüfung und Prüfung vor der Modellfreigabe (englische Anleitung).

Der optionale [Workflow für Grafiken](docs/VISUAL_ASSETS.md) speichert freigegebene Gestaltungsvorgaben und prüft SVG-Quelldateien. [Higgsfield-Aufträge](docs/HIGGSFIELD.md) benötigen ein ausdrücklich bestätigtes Credit-Budget; Cloud-Generierung ist standardmäßig deaktiviert.

Die optionale [Projekteinführung](docs/PROJECT_ONBOARDING.md) erklärt ausgewählten Quellcode und schlägt eine Übung vor. [Ergänzende Prüfungen](docs/LEARNHARNESS_ADOPTION.md) kontrollieren Architekturgrenzen und die Aktualität gespeicherter Kontextmessungen.

Der optionale [Ablauf zur Oberflächenprüfung](docs/APP_INTERFACE_REVIEW.md) verbessert Arbeitsansichten mit konsistenten Daten, klaren Zuständen und begrenzten Browserprüfungen.

## Einstieg

- **Fortschritt und begrenzte Wiederholungen sehen?** Nutzen Sie die [Aufgabenkonsole](docs/CONSOLE.md) (englische Anleitung).
- **Was passiert mit einer Workbench-Aufgabe?** Die [Fortschrittsansicht](docs/WORKBENCH_TASK_FLOW.md) zeigt den beobachteten Stand, Blockaden und nächste Prüfschritte (englische Anleitung).

- [Installation auf Deutsch](docs/i18n/de/INSTALLATION.md) und [Betrieb und Fehlerbehebung](docs/i18n/de/OPERATIONS.md).
- [Vollständige native Anleitung](docs/NATIVE_CLAUDE.md), [FCC-Installation](docs/INSTALLATION.md) und [Wartungskampagnen](docs/REPOSITORY_MAINTENANCE.md).
- [Architektur](docs/ARCHITECTURE.md), [Wiki-Quellen](docs/wiki/Home-de.md) und [Dokumentationsindex](docs/INDEX.md).

Die technischen Referenzen sind auf Englisch maßgeblich. Das [Changelog](CHANGELOG.md)
beschreibt Änderungen; [Validierung](docs/VALIDATION.md) dokumentiert datierte
Prüfungen mit ihren Grenzen. Frühere Erfolge garantieren keine heutige Verfügbarkeit.

## Funktionen

![Komponenten und Prüfungsnachweise](docs/assets/architecture.svg)

- Fünf MCP-Werkzeuge für Erkundung, Auftragsabgabe, Warten, Ergebnisse und Abbruch.
  Claude, Codex, OpenCode oder agy können koordinieren; nativ genügt Claude.
- Genaue Werkzeugauswahl, optionale Skills sowie Zeit- und Schrittlimits.
  Worker erhalten ihre Aufgabe, nicht den gesamten Gesprächsverlauf des Koordinators.
- Separate Git-Worktrees im Bearbeitungsmodus des Koordinators; gespeicherte
  Implementierung, Host-Prüfungen, unabhängiges Review und begrenzte Reparaturen.
- Gespeicherte Eingaben, Werkzeugaufrufe, Berichte und Herkunftsnachweise.
  Optionale Verträge prüfen exakte Zitate, vollständiges Lesen und wörtliche Suche.
- Zusätzliche Profile für Browser, Desktop, Dokumente, Dienste und REA-Untersuchungen.

Ein Werkzeugprofil ist keine Betriebssystem-Sandbox. Bash und GUI-Werkzeuge
behalten die Berechtigungen des Host-Kontos. Ein Erfolgsbericht des Modells ist
keine unabhängige Abnahme. [Funktionen](docs/CAPABILITIES.md) · [Rezepte](docs/TASK_RECIPES.md).

## Vom Ziel zum geprüften Ergebnis

![Begrenzte Aufgabe, unabhängige Prüfungen, Review und freigegebene Veröffentlichung](docs/assets/agent-workflow.svg)

Definieren Sie eine messbare Änderung, geben Sie dem Implementierer eine
begrenzte Aufgabe und lassen Sie denselben Kandidaten durch Host-Prüfungen und
einen unabhängigen Reviewer prüfen. Erst nach Korrekturen folgen autorisierter
Push, CI für die geprüfte Revision und Merge. Das
[durchgängige Beispiel](docs/DELIVERY_WALKTHROUGH.md) enthält native/FCC-Befehle,
Prüfnachweise und begrenzte Folgeiterationen.

![Initiales JavaScript und separat geladene Sprachkataloge](docs/assets/language-payloads.svg)

Die Messung für fünf Oberflächensprachen vom 15. Oktober 2026 zeigt **1,06% mehr
initiales JavaScript / 2,19% mehr mit gzip**; weitere Sprachen laden separat.
**16 Locale-/Strukturprüfungen und 20 Browsertests bestanden.** Diese Werte
beschreiben die Implementierung, nicht Modellqualität oder Testabdeckung.
[Messmethode](docs/UI_PERFORMANCE.md) · [Validierung und Grenzen](docs/VALIDATION.md).

## Ausführungs-Backends

**`claude-native`** verwendet das installierte, authentifizierte Claude CLI.
Für den Kern genügen Git, Python-Standardbibliothek und Claude: Python 3.13+
auf macOS oder 3.11+ auf Linux mit den geprüften `waitid`-Prozessfunktionen.
Standardmodell ist `sonnet`; Nutzung und Limits richten sich nach dem Konto.
Repository-Aufgaben benötigen weder Node noch Browser oder grafischen Desktop.
Es gibt keinen automatischen kostenlosen oder lokalen Ersatz bei Netzausfall.

**`fcc`** verwendet einen eigenen Proxy. Geprüft sind Apple Silicon macOS,
Python **3.14.10**, FCC **6.19.72**, Claude Code **2.1.267** und optional Peekaboo
**4.5.0**. Quellcode-Fingerabdrücke werden zusätzlich zu Versionen geprüft.
Cloud-Routen müssen die aktuellen Preis- und Fähigkeitsprüfungen bestehen.
[Modellregeln](docs/MODELS.md).

Die nativen Profile `research`/`full` sind wegen ihrer FCC-Webabhängigkeit nicht
verfügbar. macOS-Desktopsteuerung bedeutet keine Linux-GUI-Unterstützung.
Optionale Profile haben eigene Plattform- und Paketvoraussetzungen.

## Native Claude schnell starten

Prüfen Sie `claude --version` und `claude auth status --json`. Verwenden Sie einen
freien Zielordner und unterstütztes Python. Das private Repository setzt einen
autorisierten Git-Zugang dieses Rechners voraus.

```bash
git clone git@github.com:4alvit/claude-harness.git "$HOME/claude-harness"
cd "$HOME/claude-harness"
python3 -m venv .venv
. .venv/bin/activate
python3 bin/setup --backend claude-native --auth subscription --profile workspace
python3 bin/doctor --profile workspace
python3 bin/harness run --profile workspace --model sonnet \
  --workdir "$PWD" --only-tools Read --timeout 120 --max-turns 6 --dry-run \
  --prompt 'Read README.md. Quote one complete sentence exactly, identify the file, and state that you did not test installation.'
```

Entfernen Sie `--dry-run`, um die Modellanfrage wirklich auszuführen. Prüfen Sie
das Zitat im Original und den gespeicherten Lauf. `doctor` und Dry-run prüfen
Voraussetzungen beziehungsweise Aufrufaufbau, nicht erfolgreichen Modellbetrieb.
Aktivieren Sie in neuen Terminals dieselbe virtuelle Umgebung.
[Authentifizierung und Linux](docs/NATIVE_CLAUDE.md).

## FCC schnell starten

Voraussetzung sind bereits eingerichtete FCC-/Claude-Abhängigkeiten und Zugangsdaten.
`setup` allein installiert sie nicht. Für einen neuen Rechner gilt die
[vollständige Installationsanleitung](docs/INSTALLATION.md).

```bash
cd "$HOME/victron/claude-harness"
bin/setup
bin/proxy start
bin/models list
bin/doctor --profile workspace --model north
bin/harness run --profile workspace --model north \
  --workdir "$PWD" --only-tools Read --timeout 120 --max-turns 6 --dry-run \
  --prompt 'Read README.md. Quote one complete sentence exactly, identify the file, and state that you did not test installation.'
```

Prüfen Sie die Route, bevor Sie `--dry-run` entfernen. Der normale Proxy hört
separat auf `127.0.0.1:18082`. `bin/proxy status` und `bin/proxy stop` verwalten
nur den zugehörigen Prozess. Gespeicherte kostenpflichtige Ersatzrouten sind
deaktiviert. Bei einem bestätigten Fehler vor der Antwort an FCC kann eine
Anfrage bis zu drei weitere exakte, kostenlose `:free`-Modelle versuchen. Die
geeigneten Modelle zeigt `automatic_free_catalog` in `bin/models list`; Versuche
zeigt `bin/models health --run-id RUN_ID`. Aufgabe und Werkzeugaufrufe werden
nicht wiederholt. Ein direkter Aufruf von `fcc-claude` übernimmt nicht automatisch
Werkzeuge und Routengarantien des Harness.
Für unabhängige Prüfungen lässt sich `--model auto-free` ausdrücklich wählen:
Das Harness verteilt pro Lauf ein geeignetes, exakt identifiziertes kostenloses
OpenRouter-Modell im Rotationsverfahren. North bleibt der Standard; die Route
bleibt fest, außer bei begrenztem Ausfall vor der ersten Antwort. Der kostenlose
Katalog belegt weder Qualität noch Datenschutz. Vor dem Senden von Quelltext
[`docs/MODELS.md`](docs/MODELS.md#distribute-independent-runs-across-the-eligible-pool) lesen.

## Claude koordiniert Claude-Worker

Wählen Sie aus der eingerichteten nativen Umgebung einen vorhandenen Projektordner.
Die folgende Konfiguration wird neu erstellt; verwenden Sie sie später erneut.

```bash
native_projects="$HOME/projects"
native_parent_config="$PWD/.state/native-parent.mcp.json"
test -d "$native_projects"
python3 bin/coordinator-config --client claude \
  --backend claude-native --auth subscription \
  --allow-root "$native_projects" --max-running 2 \
  --state-dir "$PWD/.state/coordinator-native" --output "$native_parent_config"
cd "$native_projects"
claude --strict-mcp-config --mcp-config "$native_parent_config"
```

Lassen Sie den Koordinator `harness_capabilities` prüfen, einen kleinen Leseauftrag
abgeben, dessen ID speichern und `harness_result` mit der Quelle vergleichen.
`fcc-harness` bleibt auch nativ der historische Registrierungsname. Worker sind
separate Claude-Prozesse auf demselben Rechner und erhalten keine Werkzeuge zur
rekursiven Koordination. [MCP-Beispiele](docs/NATIVE_CLAUDE.md#let-claude-coordinate-other-claude-sessions)
und [Koordinator](docs/COORDINATOR.md) erklären Idempotenz und Wiederaufnahme.
Direktes `run` nutzt den angegebenen Ordner; isolierte Bearbeitungs-Worktrees
gehören zum Bearbeitungsmodus des Koordinators.

## Werkzeuge und Kontext begrenzen

`bin/harness profiles` und `bin/harness skills` zeigen verfügbare Optionen.
`--only-tools` begrenzt die exakte Auswahl; `--skill NAME` lädt nur benötigte
Anweisungen. Automatische Aufgaben erhalten zusätzlich ein Berichtswerkzeug.

```bash
python3 bin/harness run --profile workspace --model sonnet \
  --workdir /absolute/path/to/project --only-tools Read,Glob,Grep \
  --timeout 180 --max-turns 8 \
  --prompt 'Inspect the repository documentation. Identify three concrete inconsistencies, cite files, and distinguish observations from assumptions. Do not edit.'
```

Ersetzen Sie den Beispielpfad. Dieses Beispiel ist nativ; FCC benötigt einen
geprüften FCC-Modellnamen wie `north`. Native Anfangsanweisungen sind auf
64 KiB UTF-8 begrenzt, nicht auf eine garantierte Gesamtzahl von Tokens.
FCC prüft zusätzlich den vollständigen Anfragekontext. Handbücher, Übersetzungen
und ungewählte Skills werden nicht jedem Worker mitgegeben.
[Kontextregeln](docs/CONTEXT_BUDGET.md).

## Workbench und Sprachen

Die optionale [Workbench](docs/WORKBENCH.md) bietet Projekte, dauerhafte
tmux-Terminals, Aufträge, überprüfte Pläne und Ergebnisse im Browser.
Nativ stehen Claude-Routen bereit; FCC kann weitere unterstützte Clients nutzen.
Normale Worktrees teilen das Host-Konto; [Lima](docs/WORKBENCH_VM.md) ist optional.

Oberfläche und Einstiegshilfen unterstützen Englisch, Russisch, Deutsch, Spanisch
und Französisch. Englische technische Referenzen bleiben maßgeblich. Terminalausgabe,
Modellantworten, Aufgaben und API-Kennungen werden nicht automatisch übersetzt.
[Sprachrichtlinie](docs/INTERNATIONALIZATION.md).

## Optionale Modelle und Integrationen

[Sechs REA-Workflows auf Abruf](docs/REA_PROMPTS.md) (englische Anleitung).

- [Lokales Modell](docs/LOCAL_MODELS.md): Apple-Silicon-Ollama, Metal-Prüfung,
  `install`/`start`/`stop`/`uninstall` und ausdrücklich FCC `--model local`.
- [Routen und OmniRoute-Pilot](docs/MODEL_ROUTING.md): begrenzte Transportnachweise,
  gewünschte und vom Gateway gemeldete Modellidentität, explizite `gateway:*`-Routen.
- [Synthetischer UnoRouter-Pilot](docs/UNOROUTER_PILOT.md) (englische Anleitung):
  optionale Prüfungen mit festem Modell und fester Anbietergruppe, Nullpreisprüfung
  und ohne automatische Wiederholung. Nur eingebaute synthetische Daten werden
  gesendet; weder Cline noch eine Änderung der Standardroute ist erforderlich.
- [Chrome](browser/README.md), [Headless-Browser](docs/HEADLESS_BROWSER.md) und
  [Desktop](docs/NATIVE_ACCESS.md) mit jeweils eigenen Berechtigungen.
- [Artefakte](artifacts/README.md), [Office](docs/OFFICE_DELIVERY.md),
  [Präsentationen](docs/NATIVE_PRESENTATIONS.md) und [Diagramme](docs/DIAGRAM_LAYOUTS.md).
- [REA](docs/REVERSE_ENGINEERING.md), [erweiterter REA-Katalog](docs/REA_EXTENDED.md),
  [semantische Suche](docs/SEMANTIC.md) und [Dienste](docs/SERVICES.md).
- [AceStream-Protokollanalyse](docs/ACESTREAM_PROTOCOL_STUDY.md) (englische Anleitung): Ghidra-Statikanalyse und Offline-Capture-Profil, eingeschränkte Operationen, evidenzbasierter Bericht und manuelle Freebuff-Nutzung.

```bash
bash scripts/install-gateway-direct.sh
```

Dieser optionale Installer baut die festgelegte Gateway-Version über npm DIRECT
und prüft sie synthetisch. Er importiert keine Schlüssel und startet keinen
dauerhaften Gateway- oder Modelldienst. `--install-only` baut nur; `--check-only`
prüft einen vorhandenen Build. Native und gewöhnliche FCC-Routen bleiben unabhängig.

## Ergebnisse und unabhängige Abnahme

`.runs/<run-id>/` enthält private Aufgaben-, Befehls-, Werkzeug- und Ergebnisdaten.
Auftrags-IDs des Koordinators unterscheiden sich von direkten Lauf-IDs.

```bash
python3 bin/harness list --limit 10
python3 bin/harness status RUN_ID
python3 bin/harness stop RUN_ID --wait 10
```

Ersetzen Sie `RUN_ID` durch eine echte Lauf-ID. Abbruch beendet eigene Prozesse,
macht aber bereits erfolgte Änderungen nicht rückgängig. Bei unklarem Ausgang
einer externen Aktion zuerst Nachweise prüfen, nicht blind erneut ausführen.
Prozessende, gültiger Modellbericht, vollständiger Transport und Abnahme sind
getrennte Tatsachen. [Ergebnisse](docs/RESULTS.md) · [Verträge](docs/EVIDENCE_TASK_CONTRACTS.md)
· [Abnahmetest](docs/examples/post-upgrade/README.md).

## Betrieb und Updates

Ein freigegebener Commit, ein aktualisierter Checkout und ein laufender Prozess
sind verschiedene Zustände. Vor Laufzeitänderungen Aufträge abschließen,
alle Koordinatoren desselben Pools trennen, eigene Dienste stoppen und sichern.
Danach Setup, gegebenenfalls UI-Build, Dienststart und Identitätsprüfung in jedem
echten Client durchführen. Native Installationen benötigen keinen FCC-Proxy.

[Allgemeines Update](docs/INSTALLATION.md#upgrade-an-existing-installation) ·
[natives Update](docs/NATIVE_CLAUDE.md#update-or-move-a-native-installation).
Ein erfolgreicher anderer MCP-Client beweist keine Wiederverbindung dieses Chats.
Private Zustände, Laufdaten, Konfigurationen und Schlüssel gehören nicht in Git.

## Entwickeln und prüfen

Beachten Sie [Wartung](docs/MAINTENANCE.md) und [Veröffentlichung](docs/DEVELOPMENT.md).
Nutzen Sie einen Feature-Branch, unabhängiges Review und passende Regressionstests.

```bash
bash scripts/test-native.sh -v  # supported plain Python; no FCC package required
bash scripts/test.sh -v         # full pinned test environment
git diff --check
```

Der [Repository-Leitfaden](docs/REPOSITORY.md) beschreibt die Testumgebung.
Mock-Tests und grünes CI beweisen keinen echten Konto-, Desktop- oder Modellzugang.
Workbench benötigt eigene Build-/Browsertests. Signierte Commits, erfolgreiches CI
und autorisiertes Merge ersetzen die anschließende Installation nicht.

## Dokumentationsübersicht

- [Gesamtindex](docs/INDEX.md) · [Architektur](docs/ARCHITECTURE.md) · [Wiki](docs/wiki/Home-de.md).
- [Deutsche Installation](docs/i18n/de/INSTALLATION.md) · [deutscher Betrieb](docs/i18n/de/OPERATIONS.md).
- [Native](docs/NATIVE_CLAUDE.md) · [FCC](docs/INSTALLATION.md) · [Fehlerbehebung](docs/TROUBLESHOOTING.md).
- [Koordinator-API](docs/COORDINATOR_API.md) · [Code-Workflows](docs/CODE_WORKFLOWS.md) · [Kampagnen](docs/REPOSITORY_MAINTENANCE.md).
- [Sprachen](docs/INTERNATIONALIZATION.md) · [Validierung](docs/VALIDATION.md) · [Changelog](CHANGELOG.md).

Quelle: [4alvit/claude-harness](https://github.com/4alvit/claude-harness).
Lokale Nachweispfade in historischen Berichten sind private Artefakte und keine
im Clone fehlenden Installationsdateien.

## CI-Runner auswählen

Siehe [RUNNERS.md](RUNNERS.md) für den Wechsel zwischen GitHub-hosted und kurzlebigen self-hosted Runnern, die Prüfung und die Stilllegung alter Runner.

- [Wiederkehrende Aufgaben, Modellwechsel und Telegram-Zustellung](docs/RECURRING_TASKS.md)
- [Ausgewählte Quelldateien prüfen und unabhängig gegenprüfen](docs/SOURCE_AUDITS.md) — englische Anleitung.

## Lizenz

Projekteigene Inhalte stehen unter der [MIT-Lizenz](LICENSE).
[Hinweise zu Drittanbieter-Lizenzen](THIRD_PARTY_LICENSES.md) beschreiben
mitgelieferte Inhalte mit eigenen Bedingungen und beizubehaltenden Hinweisen.
