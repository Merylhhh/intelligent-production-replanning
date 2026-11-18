# Scripts disponibles

- `check_environment.py` : diagnostic sans secret ni telechargement.
- `generate_dataset.py` : donnees fictives sans base, sans ecrasement.
- `seed_database.py` : initialisation PostgreSQL non destructive apres Alembic.
- `demo_offline.py` : demonstration du noyau EDD/ATC sans serveur.
- `demo.py` : scenario CP-SAT/API/PostgreSQL avec acceptation des plans de demo.
- `run_tests.py` : préparation d’une base PostgreSQL distincte et exécution de toute la suite.
- `demo_sensor_pipeline.py --accept-demo-plans` : démonstration API/PostgreSQL isolée,
  mesures → arrêt → replanification CP-SAT → comparaison → acceptation, puis rollback.
