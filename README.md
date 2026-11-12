# Intelligent Production Replanning

> Mise a jour du 12 novembre : les dependances Python ont maintenant ete installees
> via le miroir Huawei. Voir [le rapport d'installation](docs/INSTALLATION-2026-11-12.md)
> pour les resultats actuels et le plantage natif CP-SAT restant a diagnostiquer.
> Les mentions de dependances absentes ci-dessous decrivent la livraison initiale.

Application locale de planification et replanification d'une usine fictive de pieces
plastiques : **4 machines, 6 moules, 6 produits et 12 commandes**.

Le code relie collecte, PostgreSQL, surveillance, evenements, optimisation,
validation humaine et visualisation. Aucun capteur physique, service payant ou
agent RL n'est requis. PostgreSQL est la seule base applicative.

## Etat de livraison et validation

Le noyau metier EDD/ATC et les quatre types d'evenement sont executes et testes.
Le code CP-SAT, SQLAlchemy/Psycopg, Alembic, FastAPI, SimPy et Streamlit est fourni,
mais leur execution integree n'a pas pu etre verifiee sur ce poste : dependances
absentes, telechargement PyPI en echec et aucun serveur PostgreSQL detecte.
**La demonstration complete avec persistance n'est donc pas encore certifiee.**

Resultats mesures : [docs/VALIDATION.md](docs/VALIDATION.md).
L'ancien README avec conflit Git est conserve dans
[docs/archives/README.initial.md](docs/archives/README.initial.md).
L'index Git n'a pas ete modifie ; son conflit preexistant reste a resoudre lors
d'une operation Git distincte.

## Architecture des sept phases

| Phase | Implementation |
|---|---|
| 1. Collecte | Generation reproductible, import CSV UTF-8, contrats Pydantic |
| 2. Stockage | Validation croisee, 11 tables PostgreSQL, Alembic, jumeau numerique |
| 3. Surveillance | Regles de panne, arret long, retard, risque deadline, moule et donnees invalides |
| 4. Evenements | Les 4 types, analyse d'impact, statut et historique |
| 5. Replanification | CP-SAT, EDD, ATC ; passe fige, interruption/reprise et SimPy |
| 6. Validation | Controle independant, KPI, comparaison A/B, acceptation ou rejet |
| 7. Application | 11 vues Streamlit, Gantt Plotly, formulaires API et exports CSV |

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
ne pas supprimer l'environnement. Les versions exactes du stack complet restent a
figer apres une installation integree reussie. Une fois installee, l'application
n'a besoin ni d'Internet ni d'API payante pour fonctionner.

### PostgreSQL

Installer le serveur et les outils de ligne de commande depuis
l'[installateur Windows officiel](https://www.postgresql.org/download/windows/).
Docker n'est pas necessaire. Exemple avec PostgreSQL 17 : adapter le chemin a la
version effectivement installee. Les mots de passe sont demandes interactivement.

```powershell
$pgBin = 'C:\Program Files\PostgreSQL\17\bin'
& "$pgBin\pg_isready.exe" -h localhost -p 5432
& "$pgBin\createuser.exe" -h localhost -p 5432 -U postgres --pwprompt production_app
& "$pgBin\createdb.exe" -h localhost -p 5432 -U postgres -O production_app production_replanning
& "$pgBin\createuser.exe" -h localhost -p 5432 -U postgres --pwprompt production_test
& "$pgBin\createdb.exe" -h localhost -p 5432 -U postgres -O production_test production_replanning_test
```

References : [createuser](https://www.postgresql.org/docs/current/app-createuser.html),
[createdb](https://www.postgresql.org/docs/current/app-createdb.html).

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

1. Initialiser l'usine avec le seed.
2. Dans **Planning initial**, choisir CP-SAT et generer une proposition.
3. Dans **Validation et KPI**, examiner le Gantt et accepter le planning initial.
4. Dans **Simulation des evenements**, enregistrer une panne M2 de 120 minutes
   pendant l'une de ses operations (debut + 1 minute, par exemple).
5. Consulter les alertes et le jumeau : panne persistee, operations impactees,
   reference precedente conservee mais signalee obsolete.
6. Dans **Reoptimisation**, selectionner l'evenement et lancer CP-SAT.
7. Dans **Validation et KPI**, comparer A/B, modifications, pauses et KPI.
   Executer la simulation SimPy si souhaite.
8. Accepter ou rejeter. Un rejet conserve la reference ; l'acceptation revalide
   independamment les contraintes puis applique le nouveau plan.
9. Consulter l'historique et exporter les CSV.

Alternative automatisee sur une usine initialisee sans planning applique :

```powershell
.\.venv\Scripts\python.exe scripts/demo.py
```

Ce script accepte les deux propositions dans le cadre explicite de la demonstration.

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
- RL/Gymnasium, SPC/CUSUM/EWMA, Isolation Forest, capteurs, OPC UA et MES/ERP restent futurs.
