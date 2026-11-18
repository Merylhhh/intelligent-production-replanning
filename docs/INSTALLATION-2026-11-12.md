# Installation et verification du 12 novembre 2026

> Constat historique : le contrôle actuel de CP-SAT réussit. Voir
> [SENSOR-PIPELINE.md](SENSOR-PIPELINE.md) pour la validation et l’isolation du solveur.

Cette note complete le rapport historique VALIDATION.md du 11 novembre.

L'index Huawei a fourni les versions de FastAPI et permis l'installation de toutes
les dependances du requirements.txt dans le venv existant :

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt --index-url https://repo.huaweicloud.com/repository/pypi/simple/ --timeout 30 --retries 1
```

Le probleme initial « No matching distribution found for fastapi » n'est plus
reproduit. La cause precise de l'echec precedent n'a pas ete etablie.
Le miroir a ete utilise uniquement dans les commandes, sans modification globale
de pip et sans desactivation des verifications HTTPS.

## Resultats executes

- Diagnostic des dependances : aucune dependance Python du projet manquante.
- `pip check` : aucune dependance installee incoherente.
- Pytest avec exclusion explicite de `tests/test_optimizer.py` : **62 passed,
  5 skipped**. Les cinq tests PostgreSQL sont ignores car TEST_DATABASE_URL est absent.
- FastAPI via TestClient : `/openapi.json` renvoie HTTP 200.
- `/api/health` renvoie HTTP 503, attendu sans configuration PostgreSQL.
- Le TestClient emet un avertissement de deprecation Starlette/HTTPX ; la requete
  de verification a neanmoins reussi.

## Point non resolu : CP-SAT natif

OR-Tools 9.15.6755 a provoque une violation d'acces Windows dans `CpSolver.solve`.
Le meme probleme a ete reproduit sur un modele minimal sans donnees du projet.
Les essais 9.14.6206 et 9.10.4067 n'ont pas corrige le plantage dans l'environnement
d'execution de l'assistant, y compris lors d'un essai hors du bac a sable avec 9.14.
La version actuellement installee est 9.10.4067, avec Protobuf 6.31.1.

La cause native n'est pas identifiee. Aucune version n'est annoncee comme une
correction validee ; le requirements.txt n'a pas ete epingle sur une version qui
echoue. La suite complete ne peut donc pas etre annoncee comme reussie.

Pour verifier depuis le terminal utilisateur :

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_optimizer.py -v
```

Les tests metier et SimPy restent executables :

```powershell
.\.venv\Scripts\python.exe -m pytest -q --ignore=tests/test_optimizer.py
```

PostgreSQL, les migrations et le parcours persiste restent a configurer et a tester
selon README.md. Aucun fichier .env contenant des identifiants n'a ete cree.
