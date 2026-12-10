# claude-harness

[English](README.md) · [Русский](README.ru.md) · [Deutsch](README.de.md) · [Español](README.es.md) · [Français](README.fr.md)

[Profil Browsentic facultatif : installation explicite, sept outils textuels et limites du navigateur actif.](docs/BROWSENTIC.md)

[Idées DeepSeek et diagnostic des preuves](docs/DEEPSEEK_ADOPTION.md) · [Compagnon dsh-pet facultatif](docs/DSH_PET.md) · [Écran Android avec scrcpy](docs/ANDROID_MIRRORING.md) · [Importer un GGUF local et revenir en arrière](docs/LOCAL_MODELS.md). Guides détaillés en anglais.

![Formulaire de tâche Workbench en perspective avec des données fictives.](docs/screenshots/workbench-hero.png)

Interface réelle de Workbench · données de démonstration · [Capture originale](docs/screenshots/workbench-task.jpg) · [Procédure de capture](docs/screenshots/README.md)

Exécutez des tâches Claude délimitées, coordonnez les agents depuis votre CLI
et vérifiez leurs résultats à partir des preuves conservées. Le harness tourne
sur votre machine et ajoute des tâches persistantes, des revues de code et
une Workbench facultative dans le navigateur.

**Claude Code seul** suffit sur macOS ou Linux. Le backend **FCC** propose des
routes cloud gratuites choisies explicitement et un modèle local facultatif sur
Apple Silicon. Le mode natif ne nécessite ni FCC, ni OpenCode, ni agy, ni passerelle.

L’[intégration facultative ARTEMIS pour Android](docs/ARTEMIS.md) ajoute `mobile-observe` et `mobile` pour un appareil explicitement configuré. L’installation et la configuration sont séparées ; les profils et le contexte initial par défaut restent inchangés.

[Mesurer les données retournées et comparer native/FCC](docs/EVIDENCE_EFFICIENCY.md) — guide en anglais.

[Comparer les stratégies des agents](docs/HARNESS_EXPERIMENTS.md) : expériences native/FCC bornées, avec un objectif fixe, une référence initiale conservée et une sélection explicite par le coordinateur. Guide en anglais.

[Offres temporaires de modèles](docs/TEMPORARY_MODEL_ROUTES.md) : vérifier le prix et l’échéance, tester la route et conserver le fournisseur habituel. Guide en anglais.

[Bêtas du code source et contrôle d’intégrité](docs/RELEASES.md) : contenu de l’aperçu et validations restant à effectuer (en anglais).

[Observations compactes et validation des actions du navigateur](docs/BROWSER_EFFICIENCY.md) : identité du DOM, disponibilité et vérification indépendante (référence en anglais).

[Fournisseurs candidats](docs/PROVIDER_CANDIDATES.md) : catalogue hors ligne, mises à jour avec vérification de la source et évaluation avant activation (guide en anglais).

Le [flux optionnel de ressources visuelles](docs/VISUAL_ASSETS.md) conserve la charte approuvée et vérifie les sources SVG. Les [tâches Higgsfield](docs/HIGGSFIELD.md) exigent un budget de crédits explicite ; la génération cloud est désactivée par défaut.

La [présentation guidée du projet](docs/PROJECT_ONBOARDING.md) explique le code sélectionné et propose un exercice. Les [contrôles complémentaires](docs/LEARNHARNESS_ADOPTION.md) vérifient les limites architecturales et la fraîcheur des mesures de contexte enregistrées.

Le [processus facultatif de revue des interfaces](docs/APP_INTERFACE_REVIEW.md) améliore les écrans de travail avec des données cohérentes, des états clairs et des vérifications limitées dans le navigateur.

## Pour commencer

- **Voir la progression et les tentatives limitées ?** Utilisez la [console des tâches](docs/CONSOLE.md) (guide en anglais).
- **Où en est une tâche Workbench ?** La [vue de progression](docs/WORKBENCH_TASK_FLOW.md) présente l’étape observée, les blocages et la prochaine action de vérification (guide en anglais).

- [Installation en français](docs/i18n/fr/INSTALLATION.md) et [exploitation et dépannage](docs/i18n/fr/OPERATIONS.md).
- [Guide natif complet](docs/NATIVE_CLAUDE.md), [installation FCC](docs/INSTALLATION.md) et [campagnes de maintenance](docs/REPOSITORY_MAINTENANCE.md).
- [Architecture](docs/ARCHITECTURE.md), [sources du wiki](docs/wiki/Home-fr.md) et [index](docs/INDEX.md).

Les références techniques canoniques restent en anglais. Le [journal des modifications](CHANGELOG.md)
décrit les évolutions ; la [validation](docs/VALIDATION.md) conserve des essais datés
avec leurs limites. Un succès passé ne garantit pas la disponibilité actuelle.

## Fonctionnalités

![Composants et circulation des preuves](docs/assets/architecture.svg)

- Cinq outils MCP pour découvrir les capacités, soumettre, attendre, consulter
  et annuler. Claude, Codex, OpenCode ou agy peuvent coordonner ; Claude suffit en natif.
- Sélection exacte des outils et compétences, limites de durée et de tours.
  Les agents reçoivent leur tâche, pas toute la conversation du coordinateur.
- Worktrees Git distincts en mode édition du coordinateur : implémentation,
  vérifications sur l'hôte, revue indépendante et corrections limitées.
- Conservation des entrées, appels, rapports et provenance. Des contrats optionnels
  vérifient les citations exactes, lectures complètes et recherches littérales.
- Profils facultatifs pour navigateur, bureau, documents, services et analyses REA.

Un profil d'outils n'est pas un bac à sable du système. Bash et les outils visuels
conservent les droits du compte hôte. Un rapport de réussite du modèle ne vaut
pas validation indépendante. [Capacités](docs/CAPABILITIES.md) · [recettes](docs/TASK_RECIPES.md).

## De l'objectif au résultat vérifié

![Tâche délimitée, contrôles indépendants, revue et publication autorisée](docs/assets/agent-workflow.svg)

Définissez un changement mesurable, confiez une tâche limitée à un agent
et vérifiez le même candidat avec les tests de l'hôte et une revue indépendante.
Corrigez les problèmes avant le push autorisé, le CI sur la révision acceptée et
la fusion. Le [parcours complet](docs/DELIVERY_WALKTHROUGH.md) contient les commandes
native/FCC, les preuves de revue et les itérations suivantes délimitées.

![JavaScript initial et catalogues de langues chargés séparément](docs/assets/language-payloads.svg)

La mesure des cinq langues du 15 octobre 2026 montre **1,06% de JavaScript initial
en plus / 2,19% avec gzip** ; les autres langues sont chargées séparément.
**16 contrôles de localisation/structure et 20 tests navigateur ont réussi.**
Ces chiffres ne mesurent ni la qualité du modèle ni le taux de couverture.
[Méthode de mesure](docs/UI_PERFORMANCE.md) · [validation et limites](docs/VALIDATION.md).

## Backends d'exécution

**`claude-native`** lance le CLI Claude installé et authentifié. Le cœur nécessite
Git, Claude et la bibliothèque standard Python : 3.13+ sur macOS ou 3.11+ sur Linux,
avec les primitives `waitid` vérifiées. Le modèle par défaut est `sonnet` ; les
conditions et quotas du compte s'appliquent. Les tâches de dépôt n'exigent ni Node,
ni navigateur, ni bureau graphique. Aucune route gratuite ou locale ne remplace
automatiquement le service en cas de panne réseau.

**`fcc`** passe par un proxy dédié. L'environnement complet vérifié est Apple
Silicon macOS, Python **3.14.10**, FCC **6.19.72**, Claude Code **2.1.267** et,
pour le bureau, Peekaboo **4.5.0**. Les empreintes du code sont contrôlées en plus
des versions. Les routes doivent satisfaire les contrôles actuels de gratuité
et de capacités. [Politique des modèles](docs/MODELS.md).

Les profils natifs `research`/`full` sont indisponibles, car leur adaptateur web
dépend de FCC. L'automatisation du bureau macOS ne signifie pas une prise en charge
du bureau Linux. Chaque profil facultatif conserve ses propres prérequis.

## Démarrage rapide avec Claude natif

Vérifiez `claude --version` et `claude auth status --json`. Utilisez un répertoire
libre et un Python compatible. Le dépôt privé exige un accès Git autorisé depuis
cette machine.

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

Retirez `--dry-run` pour effectuer l'appel au modèle. Comparez la citation à sa
source et examinez le résultat conservé. `doctor` et la simulation vérifient les
prérequis et la construction de la commande, pas une inférence réussie.
Réactivez le même environnement virtuel dans un nouveau terminal.
[Authentification et Linux](docs/NATIVE_CLAUDE.md).

## Démarrage rapide avec FCC

Ces commandes supposent les dépendances FCC/Claude et les identifiants déjà
configurés. `setup` seul ne les installe pas. Pour une nouvelle machine, suivez
[l'installation complète](docs/INSTALLATION.md).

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

Vérifiez la route avant de retirer `--dry-run`. Le proxy ordinaire écoute séparément
sur `127.0.0.1:18082`. `bin/proxy status` et `bin/proxy stop` gèrent son processus.
Les routes de secours payantes enregistrées sont désactivées. En cas d'échec
confirmé avant le retour de la réponse à FCC, une requête peut essayer jusqu'à
trois autres modèles exacts `:free` à prix nul. `automatic_free_catalog` dans
`bin/models list` affiche les modèles admissibles ; `bin/models health --run-id
RUN_ID` affiche les tentatives. La tâche et les appels d'outils ne sont jamais
rejoués. Lancer `fcc-claude` directement n'applique pas automatiquement les
outils et garanties de routage du harness.
Pour des audits indépendants, choisissez explicitement `--model auto-free` : le
harness répartit à tour de rôle un modèle OpenRouter exact et compatible par
exécution. North reste le modèle par défaut ; la route reste fixe, sauf bascule
limitée après un échec antérieur à la première réponse. Le catalogue gratuit ne
prouve ni qualité ni confidentialité. Avant d'envoyer du code, lisez
[`docs/MODELS.md`](docs/MODELS.md#distribute-independent-runs-across-the-eligible-pool).

## Claude coordonne d'autres Claude

Depuis l'installation native et son environnement virtuel, choisissez un dossier
existant contenant vos projets. La configuration créée doit ensuite être réutilisée.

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

Demandez au coordinateur de consulter `harness_capabilities`, de soumettre une
petite tâche de lecture, d'en conserver l'ID et de comparer `harness_result` à la
source. `fcc-harness` garde son nom historique en natif. Les agents sont des
processus Claude distincts sur la même machine, sans outils de coordination
récursive. Les [exemples MCP](docs/NATIVE_CLAUDE.md#let-claude-coordinate-other-claude-sessions)
et le [guide du coordinateur](docs/COORDINATOR.md) expliquent l'idempotence et la reprise.
`run` direct utilise le dossier indiqué ; les worktrees isolés relèvent du mode
édition du coordinateur.

## Limiter les outils et le contexte

Consultez `bin/harness profiles` et `bin/harness skills`. `--only-tools` choisit
un ensemble exact ; `--skill NAME` charge seulement le flux nécessaire.
Les tâches automatiques disposent aussi d'un outil de rapport structuré.

```bash
python3 bin/harness run --profile workspace --model sonnet \
  --workdir /absolute/path/to/project --only-tools Read,Glob,Grep \
  --timeout 180 --max-turns 8 \
  --prompt 'Inspect the repository documentation. Identify three concrete inconsistencies, cite files, and distinguish observations from assumptions. Do not edit.'
```

Remplacez le chemin d'exemple. La commande est native ; FCC utilise des noms
validés comme `north`. Les instructions initiales natives sont limitées à
64 KiB UTF-8, sans garantie sur le nombre total de tokens de la requête. FCC
applique en plus sa politique d'admission. Les manuels, traductions et compétences
non sélectionnées ne sont pas inclus dans chaque contexte.
[Politique de contexte](docs/CONTEXT_BUDGET.md).

## Workbench et langues

La [Workbench](docs/WORKBENCH.md) facultative propose projets, terminaux tmux
persistants, tâches, plans révisés et résultats. Le mode natif expose des routes
Claude ; FCC peut configurer d'autres clients compatibles. Les worktrees ordinaires
partagent le compte hôte ; [Lima](docs/WORKBENCH_VM.md) est une option distincte.

L'interface et les guides d'accueil existent en anglais, russe, allemand, espagnol
et français. Les références techniques restent en anglais. Les tâches, réponses
du modèle, sorties de terminal et identifiants API ne sont pas automatiquement
traduits. [Politique linguistique](docs/INTERNATIONALIZATION.md).

## Modèles et intégrations facultatifs

[Six workflows REA à la demande](docs/REA_PROMPTS.md) (guide en anglais).

- [Modèle local](docs/LOCAL_MODELS.md) : Ollama pour Apple Silicon, vérification
  Metal, `install`/`start`/`stop`/`uninstall` et sélection explicite FCC `--model local`.
- [Routage et pilote OmniRoute](docs/MODEL_ROUTING.md) : preuves de transport,
  identité demandée ou déclarée par la passerelle et routes `gateway:*` explicites.
- [Pilote synthétique UnoRouter](docs/UNOROUTER_PILOT.md) (guide en anglais) : essais
  facultatifs avec modèle et groupe fournisseur fixes, vérification du prix nul
  et sans nouvelle tentative automatique. Seules les données synthétiques intégrées
  sont envoyées ; aucune installation de Cline ni modification du routage par défaut.
- [Chrome](browser/README.md), [navigateur headless](docs/HEADLESS_BROWSER.md) et
  [bureau](docs/NATIVE_ACCESS.md), chacun avec ses propres autorisations.
- [Artefacts](artifacts/README.md), [Office](docs/OFFICE_DELIVERY.md),
  [présentations](docs/NATIVE_PRESENTATIONS.md) et [diagrammes](docs/DIAGRAM_LAYOUTS.md).
- [REA](docs/REVERSE_ENGINEERING.md), [REA étendu](docs/REA_EXTENDED.md),
  [requêtes sémantiques](docs/SEMANTIC.md) et [services](docs/SERVICES.md).
- [Étude du protocole AceStream](docs/ACESTREAM_PROTOCOL_STUDY.md) (guide en anglais) : analyse statique Ghidra et captures hors ligne, opérations restreintes, rapport étayé et utilisation manuelle de Freebuff.

```bash
bash scripts/install-gateway-direct.sh
```

Cet installateur facultatif compile la version fixée via npm DIRECT et effectue
des essais synthétiques. Il n'importe aucune clé et ne lance aucun service
persistant de passerelle ou de modèle. `--install-only` compile seulement ;
`--check-only` teste une compilation existante. Les routes natives et FCC ordinaires
restent indépendantes.

## Résultats et validation indépendante

`.runs/<run-id>/` conserve les données privées de tâche, commande, outils et résultat.
Les ID de tâches du coordinateur diffèrent des ID d'exécutions directes.

```bash
python3 bin/harness list --limit 10
python3 bin/harness status RUN_ID
python3 bin/harness stop RUN_ID --wait 10
```

Remplacez `RUN_ID` par un ID réel. L'annulation termine les processus associés,
mais n'annule pas les actions déjà effectuées. En cas de résultat externe incertain,
examinez les preuves avant de recommencer. Fin de processus, rapport valide,
transport complet et validation indépendante sont des faits distincts.
[Résultats](docs/RESULTS.md) · [contrats](docs/EVIDENCE_TASK_CONTRACTS.md) ·
[essai de validation](docs/examples/post-upgrade/README.md).

## Exploitation et mises à jour

Un commit approuvé, un checkout actualisé et un processus actif sont des états
différents. Avant de remplacer des fichiers utilisés, terminez les tâches,
déconnectez tous les coordinateurs du pool, arrêtez les services associés et
sauvegardez l'état cohérent. Exécutez ensuite setup, la compilation UI si nécessaire,
le redémarrage et le contrôle d'identité depuis chaque client réel.
Le mode natif n'a pas besoin de proxy FCC.

[Mise à jour générale](docs/INSTALLATION.md#upgrade-an-existing-installation) ·
[mise à jour native](docs/NATIVE_CLAUDE.md#update-or-move-a-native-installation).
Le succès d'un autre client MCP ne prouve pas la reconnexion de ce chat.
États privés, journaux, clés et configurations ne doivent pas être publiés dans Git.

## Développement et vérifications

Lisez les guides de [maintenance](docs/MAINTENANCE.md) et de [publication](docs/DEVELOPMENT.md).
Utilisez une branche dédiée, une revue indépendante et des tests de régression pertinents.

```bash
bash scripts/test-native.sh -v  # supported plain Python; no FCC package required
bash scripts/test.sh -v         # full pinned test environment
git diff --check
```

Le [guide du dépôt](docs/REPOSITORY.md) décrit l'environnement de test. Les simulations
et un CI vert ne valident pas l'accès réel à un fournisseur, un bureau ou un compte.
Workbench possède ses propres tests de compilation et navigateur. Commits signés,
CI réussi et fusion autorisée ne remplacent pas l'installation ultérieure.

## Plan de la documentation

- [Index](docs/INDEX.md) · [architecture](docs/ARCHITECTURE.md) · [wiki](docs/wiki/Home-fr.md).
- [Installation française](docs/i18n/fr/INSTALLATION.md) · [exploitation française](docs/i18n/fr/OPERATIONS.md).
- [Natif](docs/NATIVE_CLAUDE.md) · [FCC](docs/INSTALLATION.md) · [dépannage](docs/TROUBLESHOOTING.md).
- [API](docs/COORDINATOR_API.md) · [flux de code](docs/CODE_WORKFLOWS.md) · [campagnes](docs/REPOSITORY_MAINTENANCE.md).
- [Langues](docs/INTERNATIONALIZATION.md) · [validation](docs/VALIDATION.md) · [changements](CHANGELOG.md).

Source : [4alvit/claude-harness](https://github.com/4alvit/claude-harness).
Les chemins locaux cités par les rapports historiques désignent des artefacts
privés, pas des fichiers oubliés dans un clone normal.

## Choix du runner CI

Voir [RUNNERS.md](RUNNERS.md) pour basculer entre GitHub-hosted et les runners self-hosted éphémères, vérifier le résultat et retirer les anciens runners.

- [Tâches périodiques, changement de modèle et envoi Telegram](docs/RECURRING_TASKS.md)
- [Audit de fichiers sélectionnés et seconde vérification indépendante](docs/SOURCE_AUDITS.md) — guide en anglais.

## Licence

Les contenus propres au projet sont distribués sous [licence MIT](LICENSE).
Les [licences tierces](THIRD_PARTY_LICENSES.md) décrivent les éléments inclus
soumis à leurs propres conditions et les mentions à conserver.
