# Livraison du MVP

> Inventaire de la livraison initiale conservé pour l’historique. Les ajouts de
> fiabilité, capteurs simulés, EWMA et politique sont dans [SENSOR-PIPELINE.md](SENSOR-PIPELINE.md).

## Etat

Code des sept phases fourni ; noyau metier execute. Integration CP-SAT/API/PostgreSQL/Streamlit non validee faute de dependances et de serveur. Voir VALIDATION.md et validation-results.txt.

## Arborescence finale (fichiers sources et documentation)

```text
intelligent-production-replanning/
|-- .streamlit/
|   `-- config.toml
|-- alembic/
|   |-- versions/
|   |   `-- 0001_factory.py
|   |-- env.py
|   `-- script.py.mako
|-- app/
|   |-- api/
|   |   |-- routes/
|   |   |   |-- __init__.py
|   |   |   `-- production.py
|   |   `-- __init__.py
|   |-- database/
|   |   |-- __init__.py
|   |   `-- database.py
|   |-- kpis/
|   |   `-- metrics.py
|   |-- models/
|   |   `-- entities.py
|   |-- monitoring/
|   |   |-- interfaces.py
|   |   `-- rules.py
|   |-- optimizer/
|   |   |-- __init__.py
|   |   |-- cp_sat_model.py
|   |   |-- heuristics.py
|   |   `-- resources.py
|   |-- repositories/
|   |   `-- factory_repository.py
|   |-- schemas/
|   |   |-- __init__.py
|   |   `-- domain.py
|   |-- services/
|   |   |-- __init__.py
|   |   |-- data_service.py
|   |   |-- event_service.py
|   |   |-- scheduling_service.py
|   |   `-- workflow.py
|   |-- simulation/
|   |   `-- factory.py
|   |-- validation/
|   |   `-- plans.py
|   |-- __init__.py
|   |-- config.py
|   `-- main.py
|-- dashboard/
|   |-- components/
|   |   |-- __init__.py
|   |   |-- charts.py
|   |   `-- client.py
|   |-- pages/
|   |   |-- __init__.py
|   |   `-- screens.py
|   |-- README.md
|   |-- __init__.py
|   `-- app.py
|-- data/
|   |-- imports/
|   |   `-- orders_example.csv
|   `-- synthetic/
|       |-- README.md
|       `-- factory.json
|-- docs/
|   |-- archives/
|   |   `-- README.initial.md
|   |-- API.md
|   |-- ARCHITECTURE.md
|   |-- DEMARRAGE.md
|   |-- LIVRAISON.md
|   |-- VALIDATION.md
|   `-- validation-results.txt
|-- scripts/
|   |-- README.md
|   |-- check_environment.py
|   |-- demo.py
|   |-- demo_offline.py
|   |-- generate_dataset.py
|   `-- seed_database.py
|-- tests/
|   |-- test_constraints.py
|   |-- test_deliverables.py
|   |-- test_domain.py
|   |-- test_foundation.py
|   |-- test_optimizer.py
|   |-- test_postgres.py
|   `-- test_simulation.py
|-- .env.example
|-- .gitignore
|-- README.md
|-- alembic.ini
|-- pyproject.toml
|-- requirements-mvp.txt
`-- requirements.txt
```

Les chemins complets sont listes ci-dessous ; les __init__.py preexistants sont conserves.

## Fichiers crees dans cette intervention (45)

- `.streamlit/config.toml`
- `alembic.ini`
- `alembic/env.py`
- `alembic/script.py.mako`
- `alembic/versions/0001_factory.py`
- `app/api/routes/production.py`
- `app/kpis/metrics.py`
- `app/main.py`
- `app/models/entities.py`
- `app/monitoring/interfaces.py`
- `app/monitoring/rules.py`
- `app/optimizer/cp_sat_model.py`
- `app/optimizer/heuristics.py`
- `app/optimizer/resources.py`
- `app/repositories/factory_repository.py`
- `app/schemas/domain.py`
- `app/services/data_service.py`
- `app/services/event_service.py`
- `app/services/scheduling_service.py`
- `app/services/workflow.py`
- `app/simulation/factory.py`
- `app/validation/plans.py`
- `dashboard/app.py`
- `dashboard/components/charts.py`
- `dashboard/components/client.py`
- `dashboard/pages/screens.py`
- `data/imports/orders_example.csv`
- `data/synthetic/factory.json`
- `docs/API.md`
- `docs/ARCHITECTURE.md`
- `docs/LIVRAISON.md`
- `docs/VALIDATION.md`
- `docs/archives/README.initial.md`
- `docs/validation-results.txt`
- `scripts/check_environment.py`
- `scripts/demo.py`
- `scripts/demo_offline.py`
- `scripts/generate_dataset.py`
- `scripts/seed_database.py`
- `tests/test_constraints.py`
- `tests/test_deliverables.py`
- `tests/test_domain.py`
- `tests/test_optimizer.py`
- `tests/test_postgres.py`
- `tests/test_simulation.py`

## Fichiers existants adaptes

- `README.md`
- `.env.example`
- `app/config.py`
- `app/database/database.py`
- `tests/test_foundation.py`
- `pyproject.toml`
- `requirements.txt`
- `requirements-mvp.txt`
- `docs/DEMARRAGE.md`
- `dashboard/README.md`
- `scripts/README.md`
- `data/synthetic/README.md`

Aucun fichier existant supprime. README initial archive avant adaptation ; couche SQLite remplacee par PostgreSQL selon le nouveau cahier des charges. Aucun changement de l index Git, aucun commit, aucun secret ajoute.

## Fonctionnalites par phase

| Phase | Code livre | Verification reelle |
|---|---|---|
| 1 | Donnees fictives, CSV, Pydantic | Tests executes et dataset genere |
| 2 | 11 tables, repository, migration, jumeau | Contrats testes ; PostgreSQL non execute |
| 3 | Regles et seuils, alertes persistees | Regles testees ; persistance non executee |
| 4 | 4 evenements, impact et statuts | Transformations testees ; PostgreSQL non execute |
| 5 | CP-SAT, EDD, ATC, passe fige, SimPy | EDD/ATC et replanification testes ; CP-SAT/SimPy non executes |
| 6 | Validateur, KPI, acceptation/rejet, reward futur | Validateur/KPI testes ; validation humaine en base non executee |
| 7 | API, 8 pages, Gantt, comparaison, exports | Analyse syntaxique ; interface non lancee |

## Versions futures

RL/Gymnasium/PPO/DQN, SPC/CUSUM/EWMA, Isolation Forest, capteurs, OPC UA, ERP/MES, setup de sequence, lots fractionnes, ordonnancement multiusine, authentification et file de calcul.

## Demarrage et dependances

Commandes PowerShell completes : README.md. Diagnostic exact des dependances : validation-results.txt. Modele et limitations : ARCHITECTURE.md. Endpoints : API.md.
