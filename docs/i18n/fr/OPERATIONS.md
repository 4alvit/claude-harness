# Exploitation, vérification des résultats et dépannage

[README français](../../../README.fr.md) · [Installation](INSTALLATION.md) ·
[Référence d'exploitation](../../OPERATIONS_AND_RUNTIME.md) · [Dépannage complet](../../TROUBLESHOOTING.md)

Ce guide complète les contrats canoniques anglais. Commandes, champs JSON,
modèles et ID gardent leur orthographe. Remplacez chemins d'exemple et `RUN_ID`
par des valeurs réelles. Utilisez le harness configuré et son Python adapté.

## Délimiter la tâche

Définissez objectif, dossier, changements autorisés, outils, limites de durée
et de tours, et critères vérifiables. Ne donnez pas d'outils d'écriture à une tâche
de lecture. Une revue aide, sans remplacer les résultats observables des tests.
Consultez profils et compétences :

```bash
python3 bin/harness profiles
python3 bin/harness skills
python3 bin/doctor --profile workspace
```

Les tâches natives utilisent `sonnet` ou un autre modèle Claude autorisé ; FCC
utilise un nom validé comme `north`. Un adaptateur prêt ne prouve pas l'accès réel
au compte ou au service externe.

## Petit contexte et outils précis

Cet exemple natif lit et recherche sans modifier les fichiers :

```bash
python3 bin/harness run --profile workspace --model sonnet \
  --workdir /absolute/path/to/project --only-tools Read,Glob,Grep \
  --timeout 180 --max-turns 8 \
  --prompt 'Inspect the repository documentation. Identify three concrete inconsistencies, cite files, and distinguish observations from assumptions. Do not edit.'
```

Remplacez le chemin. Le prompt anglais reste identique pour comparer les guides ;
vos tâches peuvent être rédigées en français. Demandez explicitement la langue
de réponse. Ajoutez `--skill NAME` seulement si nécessaire ; `--dry-run` vérifie
la construction de la commande.

`--workdir` n'isole pas le système de fichiers. Le coordinateur crée les worktrees
d'édition isolés en mode `edit`, pas chaque invocation directe. Les instructions
initiales natives sont limitées à 64 KiB UTF-8, hors prompt système Claude et schémas
des outils. FCC contrôle en plus les requêtes complètes.
[Recettes](../../TASK_RECIPES.md) · [contexte](../../CONTEXT_BUDGET.md).

## Coordonner et reprendre sans doublon

Le flux MCP est `harness_capabilities`, `harness_submit`, `harness_wait`,
`harness_result` ; l'annulation utilise `harness_cancel`. Conservez ID, curseur
et `idempotency_key`. Si la réponse à une soumission est perdue, réutilisez la même
clé et le même contenu pour cette soumission. Une nouvelle clé signifie une autre
tâche et peut dupliquer ses effets. Un délai d'attente dépassé n'annule rien.
Lisez les pages suivantes si `has_more` est vrai. [API exacte](../../COORDINATOR_API.md).

Implémentation, tests de l'hôte et reviewers doivent examiner le même candidat.
Si l'issue d'un push ou d'une fusion est incertaine, vérifiez d'abord l'état distant
réel au lieu de republier à l'aveugle.

## Validation indépendante

Distinguez fin du processus, rapport valide, contrôles réellement effectués
et validation indépendante. HTTP 200 ou une réponse complète ne prouvent pas la
correction du code. Vérifiez les citations dans les sources, refaites les calculs,
lisez les journaux complets et rattachez le diff au bon candidat. Lire un extrait
limité ne permet pas d'affirmer que tout a été vérifié.
[Résultats](../../RESULTS.md) · [contrats de preuve](../../EVIDENCE_TASK_CONTRACTS.md).

```bash
python3 bin/harness list --limit 10
python3 bin/harness status RUN_ID
python3 bin/harness stop RUN_ID --wait 10
```

Ces commandes utilisent des ID d'exécution directe, pas les `job-...` du coordinateur.
Annuler termine les processus associés, sans défaire les changements. Les preuves
privées sont conservées dans `.runs/<run-id>/` et ne doivent pas être envoyées dans Git.

## Maintenance itérative du dépôt

Utilisez les [campagnes](../../REPOSITORY_MAINTENANCE.md) et [flux de code](../../CODE_WORKFLOWS.md).
À chaque tour, fixez objectif et révision de départ, reproduisez le problème,
répartissez les travaux indépendants, implémentez puis contrôlez le candidat avec
des tests pertinents et une revue indépendante. Une couverture supérieure à 80 %
exige une métrique définie et des tests utiles ; le pourcentage ne remplace pas
un comportement correct.

Publiez seulement les résultats autorisés avec des commits signés, vérifiez le CI
sur le bon commit et corrigez ses erreurs. Des variantes 2/5/300 tentatives et une
continuation supervisée sont documentées. Le [planificateur](../../CAMPAIGNS.md)
borne les tours, sans garantir une amélioration infinie sans supervision.
Sans progrès démontrable, réexaminez l'objectif ou l'approche.

## Workbench et langue

[Workbench](../../WORKBENCH.md) affiche projets, terminaux, tâches et résultats.
La langue se choisit à la connexion ou dans la barre puis se conserve localement
dans le navigateur. Anglais, russe, allemand, espagnol et français sont proposés.
Terminal, code, textes du modèle, diagnostics API et valeurs du protocole restent
dans leur langue originale. [Règles linguistiques](../../INTERNATIONALIZATION.md).
L'accès et HTTPS sont décrits dans [le guide d'accès](../../WORKBENCH_ACCESS.md).

## Erreurs fréquentes

- **`Transport closed` :** vérifiez l'identité runtime depuis le client concerné
  et suivez [la reconnexion MCP](../../INSTALLATION.md#reconnect-the-parent-mcp-client).
  Un autre client opérationnel ne prouve pas la réparation de cette session.
- **Lanceur incompatible :** contrôlez backend, Python, version et empreinte du code.
  Ne désactivez pas les vérifications pour accepter une autre version.
- **429/503 ou modèle absent :** gardez le rapport ; dans FCC, consultez
  `bin/models list` et `bin/models health`, respectez les indications et limitez les
  tentatives. Health lit l'historique, sans garantir la disponibilité future.
- **Contexte trop grand :** réduisez outils, compétences et entrées ; transmettez
  des preuves compactes à l'étape suivante. Les octets natifs ne sont pas des tokens exacts.
- **npm fonctionne seulement dans votre terminal :** exécutez-y
  `bash scripts/install-gateway-direct.sh` et gardez le chemin des logs. Ne désactivez pas TLS.
- **Modèle local arrêté :** c'est un état valide. Consultez `bin/local-model status`,
  utilisez `start` pour lancer et `stop` pour arrêter. Restaurez les poids absents par
  une installation explicite, pas par un secours cloud.
- **Accès graphique ou web absent :** vérifiez les droits de l'application parent
  réelle et ceux de l'onglet/site. Ne contournez pas un refus explicite avec un autre outil.

## Rapport de diagnostic et publication

Indiquez révision, backend, profil, modèle, ID de tâche/exécution, code d'erreur,
tests réellement effectués et points incertains. Retirez secrets et contenu privé
inutile avant de partager des logs.
Actualisez ensemble références anglaises et traductions concernées, vérifiez
liens/diagrammes et lancez les tests pertinents. [Publication](../../DEVELOPMENT.md)
et [validation de l'installation](../../examples/post-upgrade/README.md) sont des étapes distinctes.
