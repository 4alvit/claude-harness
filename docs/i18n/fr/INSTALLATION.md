# Installation et mise à jour

[README français](../../../README.fr.md) · [Exploitation](OPERATIONS.md) ·
[Référence native anglaise](../../NATIVE_CLAUDE.md) · [Référence FCC](../../INSTALLATION.md)

Ce guide pratique ne traduit pas tous les manuels techniques. Les références
canoniques restent en anglais. Commandes, champs API et noms de modèles sont
inchangés. Remplacez les chemins d'exemple par des répertoires réels autorisés.

## Choisir le backend

**`claude-native`** nécessite Claude CLI authentifié, Git et Python : 3.13+ sur
macOS ou 3.11+ sur Linux, avec les primitives de processus `waitid` et `WNOWAIT`
vérifiées. Le cœur ne demande ni paquet pip, ni FCC, OpenCode, agy, Node ou bureau
graphique. Claude coordonne d'autres processus Claude sur la même machine ; ils
partagent les limites du compte.

L'environnement complet **FCC** vérifié est Apple Silicon macOS, Python exactement
3.14.10, FCC 6.19.81, Claude Code 2.1.267 et, en option, Peekaboo 4.5.0. Suivez le
[guide complet](../../INSTALLATION.md), y compris les empreintes du code.
Un numéro de version ne prouve pas la compatibilité. Les profils natifs `research`/`full`
sont indisponibles à cause de dépendances FCC ; l'automatisation de macOS ne signifie
pas la prise en charge du bureau Linux.

## Installation native

Vérifiez depuis le terminal qui lancera le coordinateur :

```bash
python3 --version
git --version
claude --version
claude auth status --json
```

Si Claude manque, suivez le lien officiel dans la [référence native](../../NATIVE_CLAUDE.md#fresh-installation).
Exécutez vous-même `claude auth login` si nécessaire. Créer un environnement
virtuel ne met pas à niveau l'interpréteur Python qui le crée.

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

Le dossier cible doit être libre. Utilisez votre propre accès Git au dépôt privé.
Setup conserve backend et authentification dans `.state/installation.json` ;
il ne lance ni modèle ni proxy FCC. Dans un autre terminal, relancez
`cd "$HOME/claude-harness"` puis `. .venv/bin/activate`.
N'installez pas `requirements-test.txt` pour un usage natif minimal : ce fichier
contient FCC et les dépendances de l'environnement complet de test.

`subscription` utilise la session Claude existante. `api` est une alternative
explicite avec sa clé ; aucun mode ne bascule silencieusement vers l'autre.
`sonnet`, `opus`, `haiku` et les ID `claude-*` autorisés sélectionnent des modèles,
sans garantir leur disponibilité. [Authentification](../../NATIVE_CLAUDE.md#authentication-and-model-selection).

## Premier essai et coordination

Le `--dry-run` ci-dessus vérifie la construction de l'appel sans contacter le modèle.
Retirez-le pour un essai réel. Comparez la citation à README.md et examinez les appels
ainsi que le rapport conservé. Lire le manuel n'est pas tester l'installation.
`doctor` vérifie uniquement les prérequis locaux.

Choisissez un dossier de projets existant puis, depuis l'environnement natif
activé, générez la configuration du coordinateur :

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

Le fichier existant n'est pas écrasé ; réutilisez ensuite son chemin absolu.
`fcc-harness` reste le nom du serveur en mode natif. Vérifiez avec
`harness_capabilities` que `execution.backend` vaut `claude-native`. Commencez
avec deux agents. Backend et authentification sont des politiques de l'hôte,
pas des champs que le modèle peut modifier dans une tâche.
[Exemples MCP exacts](../../NATIVE_CLAUDE.md#let-claude-coordinate-other-claude-sessions).

## Configurer FCC

Installez d'abord les [dépendances vérifiées](../../INSTALLATION.md) et configurez
votre accès. Ensuite :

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

Le proxy dédié écoute sur `127.0.0.1:18082`. Vérifiez les routes actuelles avant
une vraie tâche. Un tarif nul au catalogue ne garantit ni capacité ni qualité.
Les routes de secours payantes enregistrées restent désactivées.

## Composants facultatifs et DIRECT

[Workbench](../../WORKBENCH.md) demande tmux et Node/npm ; pas le CLI natif.
L'interface propose anglais, russe, allemand, espagnol et français.
[Périmètre linguistique](../../INTERNATIONALIZATION.md). Les profils navigateur,
REA, Office et services ont leurs propres installations et autorisations.

Le [modèle local](../../LOCAL_MODELS.md) est une route FCC pour Apple Silicon.
`bin/local-model install`, `start`, `stop` et `uninstall` le gèrent explicitement.
Claude natif ne bascule pas automatiquement vers Ollama en cas de panne internet.

Le [pilote OmniRoute](../../MODEL_ROUTING.md) est facultatif et expérimental :

```bash
bash scripts/install-gateway-direct.sh
bash scripts/install-gateway-direct.sh --check-only
```

La deuxième ligne teste une compilation existante sans réinstallation npm ;
elle n'est pas à répéter obligatoirement après un parcours standard déjà réussi.
`--install-only` compile sans essai synthétique. DIRECT signifie sans proxy :
la configuration privée utilise `proxy=null`, `https-proxy=null` et `NO_PROXY=*`.
La valeur littérale `--proxy=direct` n'est pas une URL de proxy npm valide.
Aucun réglage global n'est modifié.

Les journaux privés sont dans `.state/gateway-pilot/terminal-runs/` : `terminal.log`,
`exit-code`, `result.json` et les sorties JSON des étapes exécutées.
`live_model_accepted` reste `false`. Une compilation ou un essai synthétique
réussi ne valide pas un modèle réel. Aucune clé n'est importée et aucun service
persistant de passerelle ou de modèle n'est lancé. Une installation initiale
interrompue ne reprend que dans un checkout vide appartenant à l'installateur,
avec les métadonnées Git attendues ; sinon, les fichiers sont préservés et l'opération s'arrête.

## Mettre à jour, déplacer et dépanner

Ne copiez pas les identifiants d'autrui, `.state`, `.runs` ni les chemins absolus
générés vers une autre machine. Créez et vérifiez sa propre installation.
Ne modifiez pas sur place la politique backend/auth/root d'un pool existant ;
utilisez un état distinct.

Avant une mise à jour, terminez ou annulez volontairement les tâches, déconnectez
tous les parents du pool, contrôlez les anciens processus et sauvegardez l'état
cohérent. Installez la révision approuvée, exécutez setup et l'éventuelle compilation
UI, redémarrez et vérifiez chaque client réel.
[Mise à jour native](../../NATIVE_CLAUDE.md#update-or-move-a-native-installation)
· [mise à jour générale](../../INSTALLATION.md#upgrade-an-existing-installation).

Une fusion n'actualise pas les processus actifs. Consultez [exploitation et dépannage](OPERATIONS.md).
Commits signés, push, CI et fusion sont décrits dans [DEVELOPMENT.md](../../DEVELOPMENT.md).
