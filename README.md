# Intelligent Production Replanning
[Tests automatisés, couverture et GitHub Actions](docs/TESTS.md) · [Synthèse RL et benchmark](output/pdf/synthese-rl-architecture-et-benchmark.pdf)
## Architecture globale

Le système replanifie la production lorsqu'une machine tombe en panne : de la mesure des capteurs jusqu'à la décision validée par un humain.

![Architecture globale du projet](docs/architecture_replanification.png)

### Fonctionnement

1. **Simulation et collecte** : Wokwi simule 4 presses (M1 à M4) et leurs mesures (température, vibration, courant, état, cycles), publiées via MQTT.
2. **Traitement et stockage** : l'API FastAPI valide les mesures, PostgreSQL les conserve et le jumeau numérique représente l'état de l'atelier.
3. **Diagnostic de panne** : les seuils et l'EWMA détectent les dépassements et les dérives, un Random Forest estime la probabilité de panne, puis des signaux concordants confirment l'arrêt.
4. **État de l'atelier** : l'événement `MACHINE_DOWN` fige le passé et déclenche la replanification.
5. **Moteur de replanification** : un agent Double DQN recommande la première méthode parmi EDD, ATC, CP-SAT et GA. Les plans invalides sont écartés et le meilleur score admissible est retenu.
6. **Validation humaine** : l'interface Streamlit présente une seule proposition. L'opérateur l'accepte, ou la rejette pour obtenir une autre solution.

### Résultats du Double DQN

Entraînement hors ligne : 1 000 scénarios d'entraînement, 200 de validation et 200 de test. Score moyen : DQN −548,32 contre CP-SAT −548,43. L'écart n'est pas significatif (IC 95 % : −19,96 à +23,52).

### Technologies

Wokwi · MQTT · FastAPI · PostgreSQL · Scikit-learn · PyTorch · Streamlit



## Pilotage automatique Wokwi

Voir le [guide de démarrage et de validation](docs/PILOTAGE.md). Pour lancer le mode direct avec la configuration locale, exécuter ` .\.venv\Scripts\python.exe scripts/start_wokwi.py --direct` depuis la racine. Seule la décision finale applique une proposition.

## Machine Learning

Le menu **Production → Machine Learning** se trouve entre **Surveillance** et **Replanification**. Le Random Forest entraîné est livré dans `app/ml/artifacts/`. Après mise à jour, installer `requirements.txt` dans l’environnement Python 3.12 puis redémarrer FastAPI et Streamlit. Aucune migration additionnelle ni réinitialisation de PostgreSQL n’est nécessaire pour le module ML.

- **Statut** affiche la disponibilité, la version et les dix variables du modèle.
- **Évaluation** présente les mesures sur 14 400 observations simulées, séparées des 38 400 observations d’entraînement. Les résultats complets de comparaison avec les règles et EWMA sont disponibles dans `GET /api/ml/evaluation`.
- **Prédiction manuelle** permet de tester une ou plusieurs lectures. L’amplitude est calculée à partir des trois axes. En cas de mesure incomplète, le modèle s’abstient.
- **Prédiction automatique** affiche la dernière mesure de M1 à M4. La section interroge l’API toutes les deux secondes quand elle est ouverte. La source par défaut est Wokwi. Le générateur de secours se sélectionne explicitement. Une mesure absente, périmée ou incomplète donne respectivement `NO_DATA`, `STALE` ou `INSUFFICIENT`.

Les prédictions sont consultatives. Elles ne confirment aucune panne et ne déclenchent aucune replanification. Le circuit de décision existant conserve la gestion des événements et du Double DQN. L’historique ML se construit lors des consultations automatiques et reste séparé de l’historique PostgreSQL. Le journal local dans `app/ml/artifacts/history/` est exclu de Git. Docker Compose conserve les modèles et ce journal dans le volume `ml_artifacts`. Utiliser un seul processus API pour ce journal et le cache partagé.

Pour tester l’entraînement hors ligne sans remplacer le modèle actif, utiliser un répertoire distinct dans une nouvelle session PowerShell.

```powershell
$env:ML_ARTIFACT_DIR = "$PWD\outputs\ml-experiment"
.\.venv\Scripts\python.exe scripts/train_ml.py
```

Charger uniquement des modèles Joblib de provenance vérifiée. Les tests ML sont répartis dans les suites unitaires, API, PostgreSQL et interface. Le parcours Playwright `test_ml_navigation_prediction_and_plan_isolation` vérifie la navigation, les prédictions sur quatre machines et la conservation du planning accepté.

## Après une panne

Appliquer les migrations jusqu’à `0007` avec `python -m alembic upgrade head`, puis accepter
un planning initial. Dès que la détection crée un événement de panne, ouvrir
**Replanification** pour comparer les propositions à l’ancien planning.
Le calcul démarre côté serveur. Par défaut, l’utilisateur décide de l’application.
Voir [le parcours de production en sept pages](docs/auto_replanification.md) et [les modes de validation](docs/auto_replanning.md).

## Recuperer le projet et ses donnees

```powershell
git clone https://github.com/Merylhhh/intelligent-production-replanning.git
cd intelligent-production-replanning
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
```

Renseigner `DATABASE_URL` et `TEST_DATABASE_URL` dans `.env` avec les acces
PostgreSQL de la machine. Ne jamais envoyer `.env` a GitHub. Pour recuperer les
donnees d'une autre machine, transferer separement son archive `.dump` par un
canal prive, installer PostgreSQL, configurer `.env`, puis suivre la section
[Sauvegarde et restauration PostgreSQL](#sauvegarde-et-restauration-postgresql).
Les archives privees ne sont pas incluses dans le depot.

Pour rejouer les capteurs Wokwi des quatre machines selon le planning accepté,
voir [le guide de simulation pilotée par le planning](docs/PLAN-DRIVEN-WOKWI.md).

Pour vérifier une panne avant de modifier le jumeau, ouvrir **Paramètres → Mode expert → Capteurs, simulation et import JSON**
→ **Alertes et politique** → **Examiner l’arrêt**. Le [guide de décision](docs/SENSOR-PIPELINE.md#examiner-un-arrêt)
explique comment vérifier la reprise, ajuster la durée et comparer EDD et ATC.

Pour les événements saisis manuellement, la [replanification assistée](docs/RL-ASSISTED.md) propose trois modes. En observation (défaut),
le planificateur choisit. En manuel, les agents sont désactivés. En assistance, [Double DQN](docs/DQN.md)
propose EDD, ATC ou CP-SAT. Le serveur compare automatiquement ce choix à CP-SAT
sur le même état et présente une proposition à valider. Deux fenêtres couvrent jusqu’à quatre
incidents par journée, puis CP-SAT prend le relais. FQI et [PPO](docs/PPO.md) restent consultatifs.
Voir le [guide RL actualisé](output/pdf/guide-rl-replanification.pdf), le [benchmark à quatre incidents](app/rl/multi/benchmark.json)
et le [rapport historique à deux incidents sur 500 journées](output/pdf/benchmark-ppo-replanification.pdf).
Dans **Paramètres → Mode expert**, consulter **Comparaison des méthodes et modèles RL**. Voir [les résultats et le guide de reproduction](docs/RL.md).

Pour connecter un capteur de température simulé en ligne, consulter
[Wokwi et le connecteur MQTT](docs/WOKWI-MQTT.md).

> Mise à jour du 18 novembre : le parcours PostgreSQL/API/dashboard et CP-SAT est
> vérifié. Le MVP inclut une ingestion de mesures simulées/importées, une détection
> EWMA et une politique explicite de création des événements. Aucun capteur physique
> n’est connecté. Voir [le guide du pipeline](docs/SENSOR-PIPELINE.md).

Application locale de planification et replanification d'une usine fictive de pieces
plastiques : **4 machines, 6 moules, 6 produits et 12 commandes**.

Le code relie collecte, PostgreSQL, surveillance, evenements, optimisation,
validation humaine et visualisation. Aucun capteur physique, service payant ou
agent RL n'est requis. PostgreSQL est la seule base applicative.

## Etat de livraison et validation

Le parcours complet est testé sur une base PostgreSQL distincte : seed, génération
CP-SAT, acceptation initiale, mesures simulées, détection, événement, replanification,
comparaison et acceptation. Le solveur natif s’exécute dans un processus isolé : un
plantage ou un dépassement de délai produit UNKNOWN sans arrêter FastAPI ni remplacer
la référence. Il n’existe pas de remplacement silencieux de CP-SAT par une heuristique.

Les versions installées et testées sur Windows/Python 3.12 sont conservées dans
`requirements-lock-windows-py312.txt`. Les anciens rapports du 11 et du 12 novembre
restent historiques ; ils ne décrivent plus les résultats actuels.

Résultats actuels : [rapport de validation](docs/validation-2026-11-19.txt).
Les anciens résultats sont conservés dans [docs/VALIDATION.md](docs/VALIDATION.md).
L'ancien README avec conflit Git est conserve dans
[docs/archives/README.initial.md](docs/archives/README.initial.md).
L’index Git n’est pas modifié par les scripts d’installation ou de validation.

## Architecture des sept phases

| Phase | Implementation |
|---|---|
| 1. Collecte | Dataset, commandes CSV, mesures horodatées simulées ou importées, Pydantic |
| 2. Stockage | 14 tables PostgreSQL, migrations Alembic 0001 à 0007, état EWMA persistant, jumeau |
| 3. Surveillance | Règles industrielles et capteurs, EWMA, preuve des alertes |
| 4. Evenements | 4 types, impact, politique explicite, confirmation et traçabilité mesure/alerte/événement |
| 5. Replanification | CP-SAT, EDD, ATC ; passe fige, interruption/reprise et SimPy |
| 6. Validation | Controle independant, KPI, comparaison A/B, acceptation ou rejet |
| 7. Application | 7 pages Streamlit, graphiques EWMA, provenance, capacités, Gantt et exports |

Voir [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
[docs/API.md](docs/API.md) et [docs/LIVRAISON.md](docs/LIVRAISON.md).

La refonte de l’interface et ses vérifications sont décrites dans
[docs/REFONTE-UI.md](docs/REFONTE-UI.md).

## Installation Windows — Python 3.12

Dans PowerShell, conserver le `.venv` existant :

```powershell
cd C:\Users\hp\Documents\intelligent-production-replanning
if (-not (Test-Path .venv\Scripts\python.exe)) { py -3.12 -m venv .venv }
.\.venv\Scripts\python.exe -m pip install --timeout 120 --retries 2 -r requirements.txt
.\.venv\Scripts\python.exe scripts/check_environment.py
```

L'activation du venv est facultative avec ces commandes. Si PyPI reste inaccessible,
ne pas supprimer l'environnement. Pour reproduire l’environnement Windows vérifié,
utiliser `-r requirements-lock-windows-py312.txt` à la place de requirements.txt.
Le miroir Huawei peut être sélectionné avec
`--index-url https://repo.huaweicloud.com/repository/pypi/simple/`.
Une fois installee, l'application
n'a besoin ni d'Internet ni d'API payante pour fonctionner.

### PostgreSQL

Installer le serveur et les outils de ligne de commande depuis
l'[installateur Windows officiel](https://www.postgresql.org/download/windows/).
Docker n'est pas necessaire. Exemple avec PostgreSQL 18 : adapter le chemin a la
version effectivement installee. Les mots de passe sont demandes interactivement.

```powershell
$pgBin = 'C:\Program Files\PostgreSQL\18\bin'
& "$pgBin\pg_isready.exe" -h localhost -p 5432
& "$pgBin\createuser.exe" -h localhost -p 5432 -U postgres --pwprompt production_app
& "$pgBin\createdb.exe" -h localhost -p 5432 -U postgres -O production_app production_replanning
& "$pgBin\createuser.exe" -h localhost -p 5432 -U postgres --pwprompt production_test
& "$pgBin\createdb.exe" -h localhost -p 5432 -U postgres -O production_test production_replanning_test
```

References : [createuser](https://www.postgresql.org/docs/current/app-createuser.html),
[createdb](https://www.postgresql.org/docs/current/app-createdb.html).

### Lancer avec Docker Compose

Docker est une option pour lancer le backend, Streamlit et PostgreSQL ensemble.
Cette configuration crée un volume Docker nommé et stable pour PostgreSQL. Elle
utilise le port hôte `5433` afin de ne pas entrer en conflit avec le service
PostgreSQL local `5432`. La base Windows existante et ses données ne sont jamais
remplacées par `docker compose up`.

Installer Docker Desktop, démarrer son moteur, puis créer une configuration
séparée. Remplacer le mot de passe d'exemple par une longue valeur aléatoire
composée uniquement de caractères URL-safe (lettres, chiffres, `_` et `-`) :

```powershell
Copy-Item .env.docker.example .env.docker
notepad .env.docker
docker compose --env-file .env.docker up -d --build
docker compose --env-file .env.docker ps
```

Frontend : http://localhost:8501 ; API : http://localhost:8000/docs. Au premier
démarrage, Compose initialise le volume, applique les migrations Alembic et
exécute le seed idempotent. PostgreSQL 18 monte son volume à
`/var/lib/postgresql`, conformément à la [documentation de l'image officielle](https://hub.docker.com/_/postgres).
Le volume nommé `intelligent-production-replanning-postgres-data` conserve les
données après arrêt, redémarrage ou recréation des conteneurs :

```powershell
docker compose --env-file .env.docker stop
docker compose --env-file .env.docker up -d
```

Ne pas utiliser `docker compose down -v` : `-v` supprime le volume et donc la
base Docker. `docker compose down` sans `-v` conserve le volume.

#### Copier les données locales dans une nouvelle base Docker

Créer d'abord une sauvegarde de la base locale avec `scripts/backup_database.py`.
Pour importer cette archive dans un **nouveau volume Docker vide**, initialiser
uniquement PostgreSQL, copier l'archive puis la restaurer avant de démarrer le
backend (ses migrations et son seed) :

```powershell
docker compose --env-file .env.docker up -d postgres
docker compose --env-file .env.docker cp backups\production_replanning-AAAAmmjj-HHMMSS.dump postgres:/tmp/import.dump
docker compose --env-file .env.docker exec -T postgres sh -c 'pg_restore --exit-on-error --no-owner --no-privileges -U "$POSTGRES_USER" -d "$POSTGRES_DB" /tmp/import.dump'
docker compose --env-file .env.docker exec -T postgres rm -f /tmp/import.dump
docker compose --env-file .env.docker up -d --build backend frontend
```

Cette séquence n'est prévue que pour un volume neuf. Ne pas restaurer directement
dans une base Docker existante ; utiliser `scripts/restore_database.py` avec un
nom de base cible nouveau et faire vérifier la procédure avant de reconfigurer
un service existant. La base Windows reste disponible comme copie d'origine.

### Configuration locale

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
notepad .env
```

Renseigner `DATABASE_URL` et `TEST_DATABASE_URL` en remplacant les champs entre
chevrons. Le pilote doit etre `postgresql+psycopg://`. Encoder les caracteres
speciaux du mot de passe dans l'URL. `.env` est ignore par Git et ne doit jamais
etre partage. Les variables du processus priment sur `.env`.

### Migrations et donnees

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe scripts/seed_database.py
```

Le seed preserve une usine deja initialisee et tout son historique. La migration
cree les tables dans une base existante, sans creer le serveur ou la base.
Ne pas executer `alembic downgrade` sur des donnees a conserver : le retour en
arriere de cette migration supprime les tables concernees.

### Demarrage

Terminal 1 :

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Swagger : http://127.0.0.1:8000/docs ; sante : http://127.0.0.1:8000/api/health.

Terminal 2 :

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py --server.address 127.0.0.1
```

Dashboard : http://localhost:8501. Conserver l'ecoute locale : ce MVP n'inclut pas
d'authentification multiutilisateur.

Terminal 3 :

```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

Les tests d'integration exigent une `TEST_DATABASE_URL` distincte dont le nom finit
par `_test`. Les migrations sont appliquees a cette base ; chaque test annule ses
donnees par rollback. Aucun repli SQLite n'existe.

Pour préparer et utiliser automatiquement cette base distincte :

```powershell
.\.venv\Scripts\python.exe scripts/run_tests.py -q
```

Si TEST_DATABASE_URL est absent ou contient encore les exemples entre chevrons,
ce script dérive un nom finissant par `_test` avec les identifiants locaux, sans
les afficher ni modifier `.env`. Le rôle doit pouvoir créer cette base ; sinon,
créer la base de test manuellement et renseigner une URL de test valide.

## Execution possible immediatement sans serveur

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_foundation.py tests/test_domain.py tests/test_constraints.py -v
.\.venv\Scripts\python.exe scripts/demo_offline.py
```

Cette demonstration EDD/ATC en memoire verifie les quatre perturbations. Elle ne
remplace pas PostgreSQL et ne demontre ni l'API, ni CP-SAT, ni le dashboard.

Pour preparer une installation hors ligne sur une autre machine Windows avec
Python 3.12 et la meme architecture :

```powershell
python -m pip download -r requirements.txt -d wheelhouse
```

Copier `wheelhouse` sur le poste cible, puis :

```powershell
.\.venv\Scripts\python.exe -m pip install --no-index --find-links wheelhouse -r requirements.txt
```

## Scenario complet apres installation

1. Initialiser l’usine puis vérifier **Ordres et ressources**.
2. Dans **Planning**, cliquer sur **Générer le planning** puis **Accepter ce planning**.
3. Dans **Replanification**, cliquer sur **Simuler une panne** pour créer un arrêt de démonstration.
   Une panne détectée sur les capteurs déclenche aussi le calcul. **Surveillance** permet de déclarer une panne à la main.
4. Dans **Tableau de bord**, ouvrir **Voir le nouveau planning**.
5. Comparer les propositions disponibles, les opérations déplacées et les quatre indicateurs.
   **Vérifier par simulation** permet de rejouer le scénario sans appliquer le planning.
6. Accepter le nouveau planning ou cliquer sur **Rejeter** pour en demander un autre. La référence reste en place jusqu’à l’acceptation.
7. Dans **Historique**, choisir une journée et cliquer sur **Exporter CSV** pour télécharger tous les enregistrements, y compris les pages suivantes. Voir le [guide des deux horloges](docs/auto_replanification.md#historique-quotidien).

Vérification automatisée recommandée, sans modifier l’usine principale :

```powershell
.\.venv\Scripts\python.exe scripts/demo_sensor_pipeline.py --accept-demo-plans
```

Ce script utilise l’API et PostgreSQL sur la base de test, simule 18 mesures avec
arrêt de M2 et réalise les deux décisions ACCEPT explicitement autorisées par l’option.
Ses données sont annulées en fin de démonstration. Le rapport est écrit dans outputs/reliability/.

Dans l’interface, la page **Paramètres → Mode expert → Capteurs, simulation et import JSON** permet de générer une
séquence normale, une dérive thermique ou un arrêt, puis d’examiner les mesures,
la courbe EWMA, les alertes et leur justification. Le mode par défaut est **REVIEW**.
La confirmation d’une alerte crée un événement. Par défaut, une personne valide le planning. Le guide détaille le mode optionnel **AUTO_STOP** et ses restrictions.

## Sauvegarde et restauration PostgreSQL

La configuration locale utilise le service Windows PostgreSQL, base
`production_replanning` sur `localhost:5432`. Aucun conteneur Docker Compose ni
volume Docker n'est configure pour cette base. Le service PostgreSQL conserve
les donnees dans son repertoire persistant ; l'arret et le redemarrage du service
ne reinitialisent pas ce repertoire. Ne pas deplacer ou desinstaller PostgreSQL
sans sauvegarde verifiee.

Creer une archive horodatee (schema et donnees) et verifier son catalogue :

```powershell
.\.venv\Scripts\python.exe scripts/backup_database.py
```

L'archive est placee dans `backups/`, dossier exclu de Git. Pour restaurer sur
un nouveau serveur, configurer `.env` puis fournir un nom de base cible inexistant :

```powershell
.\.venv\Scripts\python.exe scripts/restore_database.py backups\production_replanning-AAAAmmjj-HHMMSS.dump --database production_replanning_recovered
```

Le script refuse la base source configuree et toute base cible deja existante.
Apres restauration, pointer `DATABASE_URL` vers la nouvelle base et verifier
`alembic current`. Appliquer `alembic upgrade head` seulement si le code est
plus recent que l'archive. Pour retrouver les donnees existantes sur un autre
poste, partager le depot GitHub et l'archive `.dump` separement par un canal
prive ; chaque membre conserve son propre `.env` et sa base locale.

## Versions du schema PostgreSQL (Alembic)

Les migrations versionnent le schema, pas le serveur PostgreSQL : `upgrade head`
applique les migrations manquantes (`0001` usine, `0002` pipeline capteurs,
`0003` source Wokwi, `0004` generateur et verite terrain, `0005` remplacement et annulation, `0006` archivage et surveillance, `0007` journal des simulations). Avant une mise a jour,
creer une sauvegarde. Pour inspecter l'etat :

```powershell
.\.venv\Scripts\python.exe -m alembic current
.\.venv\Scripts\python.exe -m alembic history
```

Le seed preserve une usine deja initialisee. Eviter `alembic downgrade` sur une
base a conserver : les migrations inverses peuvent supprimer les donnees du schema.

## Limites

- Une operation non fractionnee par commande ; precedences possibles entre operations.
- Setup forfaitaire par lot, sans matrice de changement dependante de la sequence.
- Une interruption garde la machine, le moule et le debut ; pause et reprise sans
  recommencer le travail deja effectue. La fin peut etre retardee.
- Les nouveaux lots doivent tenir dans une plage disponible. Deadlines souples.
- L'horloge avance aux evenements, pas en temps reel.
- Accepter un plan a jour avant un nouvel evenement/import si la reference est obsolete.
- EDD/ATC ne garantissent pas une amelioration ; un echec heuristique est UNKNOWN.
- Seul CP-SAT OPTIMAL certifie l'optimalite du modele et de ses poids.
- EWMA est implémenté avec une référence configurable non calibrée sur une usine réelle.
- La validation humaine reste obligatoire en assistance RL. Gymnasium, CUSUM, Isolation Forest, capteurs physiques, OPC UA et MES/ERP restent futurs.
