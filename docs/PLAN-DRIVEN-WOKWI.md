# Capteurs Wokwi pilotés par le planning

Ce replay lit une copie du planning accepté et du jumeau local, prépare un scénario Wokwi pour M1 à M4, puis transmet les mesures des capteurs virtuels à l'API via MQTT. Il ne modifie pas le planning et n'accepte aucune proposition automatiquement.

## Prérequis

- PostgreSQL, l'API locale et, pour visualiser les mesures, le dashboard sont démarrés.
- Les dépendances Python du projet, PlatformIO et le CLI Wokwi sont installés. Le CLI doit être présent dans `outputs/wokwi-tools/wokwi-cli.exe`.
- `WOKWI_CLI_TOKEN` est configuré dans l'environnement ou dans le fichier local `.env`, sans être partagé ni commité. Le CLI est soumis aux conditions et quotas de Wokwi.
- Un planning valide et accepté correspond à la révision actuelle de l'usine. Après un événement, le planificateur doit calculer puis accepter une nouvelle référence si celle-ci est obsolète.
- Une connexion Internet vers Wokwi et le broker MQTT public est disponible. Seules les données synthétiques sont autorisées dans ce mode.

## Lancer sous PowerShell

Depuis la racine du projet, dans un terminal séparé :

```powershell
.\.venv\Scripts\python.exe scripts/start_wokwi.py
```

Cette commande démarre si nécessaire le conteneur PostgreSQL existant, une API compatible et le dashboard, puis lance quatre minutes simulées en sessions Wokwi de deux minutes. Elle ouvre le dashboard et affiche son adresse. Si l'API du port 8000 est ancienne, elle démarre une autre API locale sans arrêter l'ancienne. Pour une autre durée, ajouter par exemple `--minutes 8` (de 1 à 12). Les services démarrés restent disponibles après la simulation. Les sessions séparées réduisent le risque de dépasser la limite Wokwi, sans garantir la disponibilité du service ni supprimer ses quotas. Les données et le planning ne sont ni réinitialisés ni acceptés automatiquement.

Pour lancer uniquement le replay lorsque l'API compatible et le dashboard sont déjà démarrés :

```powershell
.\.venv\Scripts\python.exe scripts/run_plan_driven_wokwi.py --minutes 2
```

La commande prépare et compile un projet temporaire, démarre quatre connecteurs puis lance Wokwi CLI. Les fichiers générés, dont `replay-manifest.json` et `plan.scenario.yaml`, sont placés dans `outputs/wokwi-plan-driven/`. Le processus se termine automatiquement ; Ctrl+C l'interrompt. Les mesures apparaissent dans la partie télémétrie du dashboard, comme source **IMPORTED**.

Par défaut, une minute de production simulée correspond à 10 secondes de simulation Wokwi : ce n'est pas une minute réelle. Utiliser `--minutes` de 1 à 12 et, si nécessaire, `--seconds-per-minute` de 10 à 20. Le CLI peut consommer un quota limité et s'arrêter si le service ou le broker est indisponible.

Pour examiner les fichiers et les hypothèses sans compiler ni envoyer de mesures :

```powershell
.\.venv\Scripts\python.exe scripts/run_plan_driven_wokwi.py --minutes 8 --prepare-only
```

## Interprétation et limites

Les activités sont calculées à partir du planning, des calendriers, des pauses et des indisponibilités déjà enregistrées. La température évolue progressivement selon un modèle thermique illustratif, l'activité et le temps de fonctionnement. L'accéléromètre virtuel reçoit un niveau d'activité illustratif. Les valeurs publiées sont lues depuis les composants virtuels Wokwi et peuvent être arrondies par ces composants. Les paramètres ne sont pas calibrés avec des données industrielles et ne représentent pas des mesures physiques.

L'état `running` vaut `true` en production, `false` pour une panne machine enregistrée et `null` en cas d'inactivité, de pause ou de fermeture : une absence de production ne signifie pas nécessairement une panne. `AUTO_STOP` est le mode par défaut ; une alerte déjà couverte par une indisponibilité enregistrée ne crée pas de doublon. Une panne capteur nouvelle et admissible peut créer un événement, mais aucun planning ne peut être accepté ou appliqué automatiquement. `--policy-mode REVIEW` rétablit la confirmation humaine pour les arrêts capteurs.

Le scénario est une photographie calculée au lancement, pas un couplage physique en continu. Si la révision, le planning accepté ou l'horloge de l'usine change, le replay est arrêté et les vérifications d'ingestion refusent les nouvelles mesures fondées sur l'ancienne révision ou l'ancien planning. Après une replanification acceptée, relancer la commande pour générer un nouveau scénario. Le replay n'avance pas lui-même l'horloge de l'usine. Les alertes dépendent des seuils configurés ; il faut les interpréter comme des résultats de simulation.
