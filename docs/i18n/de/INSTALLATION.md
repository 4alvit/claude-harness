# Installation und Aktualisierung

[Deutsches README](../../../README.de.md) · [Betrieb](OPERATIONS.md) ·
[Englische native Referenz](../../NATIVE_CLAUDE.md) · [FCC-Referenz](../../INSTALLATION.md)

Dies ist eine praktische Anleitung, keine vollständige Übersetzung sämtlicher
Referenzen. Technische Verträge bleiben auf Englisch maßgeblich. Befehle,
API-Schlüssel und Modellnamen werden unverändert verwendet. Ersetzen Sie
Beispielpfade durch vorhandene, autorisierte Verzeichnisse.

## Backend wählen

Für **`claude-native`** genügen das authentifizierte Claude CLI, Git und Python:
3.13+ auf macOS oder 3.11+ auf Linux mit den geprüften Prozessfunktionen
`waitid` und `WNOWAIT`. Der Kern benötigt keine pip-Pakete, FCC, OpenCode, agy,
Node oder grafische Oberfläche. Claude koordiniert weitere Claude-Prozesse
auf demselben Rechner; Kontolimits gelten für alle gemeinsam.

Die vollständige geprüfte **FCC**-Umgebung ist Apple Silicon macOS, Python exakt
3.14.10, FCC 6.19.72, Claude Code 2.1.267 und optional Peekaboo 4.5.0. Nutzen Sie
[die vollständige Anleitung](../../INSTALLATION.md), einschließlich der
Quellcode-Fingerabdrücke. Ein Versionsname allein beweist keine Kompatibilität.
Native `research`/`full`-Profile sind wegen FCC-Abhängigkeiten nicht verfügbar;
Desktopsteuerung unter macOS ist keine Linux-GUI-Unterstützung.

## Native Installation

Prüfen Sie im später verwendeten Terminal:

```bash
python3 --version
git --version
claude --version
claude auth status --json
```

Fehlt Claude, folgen Sie dem offiziellen Installationslink in der
[nativen Referenz](../../NATIVE_CLAUDE.md#fresh-installation). Führen Sie bei Bedarf
`claude auth login` selbst durch. Eine neue virtuelle Umgebung aktualisiert
nicht den Python-Interpreter, mit dem sie erstellt wird.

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

Der Zielordner muss unbenutzt sein. Das private Repository benötigt Ihren eigenen
Git-Zugang. Setup speichert Backend und Authentifizierung in `.state/installation.json`;
es startet keinen Modelldienst oder FCC-Proxy. In einem neuen Terminal wieder
`cd "$HOME/claude-harness"` und `. .venv/bin/activate` ausführen.
Installieren Sie nicht die vollständige `requirements-test.txt` für einen
minimalen nativen Betrieb: Sie enthält FCC- und Testabhängigkeiten.

`subscription` verwendet Claudes vorhandene Anmeldung. `api` ist eine ausdrücklich
gewählte Alternative mit eigenem Schlüssel; keine der Varianten fällt still auf
die andere zurück. `sonnet`, `opus`, `haiku` und zugelassene `claude-*`-IDs sind
native Modellwahlen, keine Zusage der Verfügbarkeit. [Authentifizierung](../../NATIVE_CLAUDE.md#authentication-and-model-selection).

## Erste Prüfung und Koordination

Der obige `--dry-run` prüft den Aufruf ohne Modellanfrage. Entfernen Sie diese
Option für einen echten Lauf. Vergleichen Sie das Zitat mit README.md und prüfen
Sie Werkzeugaufrufe sowie gespeicherten Bericht. Der Worker hat damit nicht die
Installation getestet. `doctor` bestätigt nur lokale Voraussetzungen.

Wählen Sie einen vorhandenen Projektordner und erstellen Sie aus der aktivierten
nativen Umgebung die Koordinator-Konfiguration:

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

Die Ausgabedatei wird nicht überschrieben. Für spätere Sitzungen denselben
absoluten Pfad verwenden. `fcc-harness` ist auch nativ der Registrierungsname.
Prüfen Sie über `harness_capabilities`, dass `execution.backend` tatsächlich
`claude-native` lautet. Beginnen Sie mit zwei Workern. Backend und Authentifizierung
gehören zur Host-Policy, nicht zu vom Modell übermittelten Aufgabenfeldern.
[Exakte MCP-Beispiele](../../NATIVE_CLAUDE.md#let-claude-coordinate-other-claude-sessions).

## FCC einrichten

Installieren Sie zunächst die [geprüften Abhängigkeiten](../../INSTALLATION.md)
und richten Sie Ihren Zugang ein. Erst dann:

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

Der eigene Proxy hört auf `127.0.0.1:18082`. Prüfen Sie aktuelle Modelle vor dem
echten Lauf. Kostenlose Katalogpreise garantieren weder Antwortqualität noch
freie Kapazität. Gespeicherte kostenpflichtige Fallbacks sind deaktiviert.

## Optionale Komponenten und DIRECT

[Workbench](../../WORKBENCH.md) benötigt tmux und Node/npm; das native CLI nicht.
Die Oberfläche bietet Englisch, Russisch, Deutsch, Spanisch und Französisch.
[Sprachumfang](../../INTERNATIONALIZATION.md). Browser-, REA-, Office- und
Diensteprofile haben eigene Installationsschritte und Berechtigungen.

Das [lokale Modell](../../LOCAL_MODELS.md) ist ein eigener FCC-Pfad für Apple Silicon.
`bin/local-model install`, `start`, `stop` und `uninstall` verwalten ihn ausdrücklich.
Native Claude wechselt bei Netzausfall nicht automatisch zu Ollama.

Der experimentelle [OmniRoute-Pilot](../../MODEL_ROUTING.md) ist optional:

```bash
bash scripts/install-gateway-direct.sh
bash scripts/install-gateway-direct.sh --check-only
```

Die zweite Zeile prüft einen vorhandenen Build ohne npm-Neuinstallation; sie ist
keine notwendige Wiederholung nach einem bereits erfolgreichen Standardlauf.
`--install-only` baut ohne synthetische Prüfung. DIRECT bedeutet keinen Proxy:
Die private npm-Konfiguration verwendet `proxy=null`, `https-proxy=null` und
`NO_PROXY=*`. Der wörtliche Wert `--proxy=direct` ist keine gültige npm-Proxy-URL.
Globale Einstellungen werden nicht geändert.

Private Logs liegen unter `.state/gateway-pilot/terminal-runs/`: `terminal.log`,
`exit-code`, `result.json` und die JSON-Ausgaben ausgeführter Schritte.
`live_model_accepted` bleibt `false`. Ein erfolgreicher Build oder synthetischer
Test ist keine Abnahme eines echten Modells. Es werden keine Schlüssel importiert
und keine dauerhaften Gateway- oder Modelldienste gestartet. Eine unterbrochene
Erstinstallation wird nur bei eindeutig eigenem, leerem Checkout mit erwarteten
Git-Metadaten fortgesetzt; sonst bleiben die Dateien erhalten und der Vorgang stoppt.

## Update, Umzug und Fehlerbehebung

Kopieren Sie keine fremden Zugangsdaten, `.state`, `.runs` oder generierten
absoluten Pfade auf eine neue Maschine. Erstellen und prüfen Sie deren eigene
Installation. Ändern Sie Backend-/Auth-/Root-Policy eines bestehenden Pools nicht
in-place; verwenden Sie dafür einen getrennten Zustandsordner.

Vor einem Update Aufgaben abschließen oder bewusst abbrechen, alle Eltern desselben
Pools trennen, alte Prozesse kontrollieren und eine konsistente Sicherung erstellen.
Danach den geprüften Stand installieren, Setup und optionalen UI-Build ausführen,
Dienste starten und jeden echten Client neu prüfen. [Natives Update](../../NATIVE_CLAUDE.md#update-or-move-a-native-installation)
· [allgemeines Update](../../INSTALLATION.md#upgrade-an-existing-installation).

Ein Merge aktualisiert keine laufenden Prozesse. Bei Problemen lesen Sie
[Betrieb und Diagnose](OPERATIONS.md). Für signierte Commits, Push, CI und Merge
gilt [DEVELOPMENT.md](../../DEVELOPMENT.md).
