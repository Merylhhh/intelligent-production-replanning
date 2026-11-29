# Validation reelle — 11 novembre 2026

> Rapport historique. Les dépendances, PostgreSQL, CP-SAT et le pipeline de mesures
> sont maintenant vérifiés : voir [SENSOR-PIPELINE.md](SENSOR-PIPELINE.md) et le rapport
> final [validation-2026-11-19.txt](validation-2026-11-19.txt).

## Conditions du poste

Windows, Python 3.12.1. Le venv existant a ete conserve. La tentative d'installation
du stack avec `pip install --timeout 20 --retries 0 ...` a echoue sur FastAPI
(`No matching distribution found`, aucun paquet visible depuis le reseau du poste).
Les autres telechargements du stack n'ont donc pas ete effectues.

Pydantic et python-dotenv, deja disponibles dans le Python systeme, ont ete empaquetes
localement en wheels puis installes dans `.venv` sans Internet. Cela n'a pas reinstalle
Python ni remplace l'environnement. Aucun fichier `.env` avec mot de passe n'a ete cree.

Aucun service PostgreSQL n'a ete trouve, ni outils `psql`/`pg_ctl` dans PATH, ni
repertoire d'installation PostgreSQL standard. Une installation personnalisee non
detectee reste possible ; aucune connexion a une base PostgreSQL n'a ete effectuee.

## Dependances dans .venv

Disponibles : Pytest 9.2.0, Pydantic 2.14.3, python-dotenv 1.2.4 et leurs dependances.
`pip check` a ete execute avec succes : aucune dependance installee incoherente.
Ce resultat ne signifie pas que toutes les dependances du requirements.txt sont presentes.

Manquantes au diagnostic : FastAPI, Uvicorn, SQLAlchemy, Psycopg, Alembic, OR-Tools,
Pandas, NumPy, SimPy, Streamlit, Plotly, HTTPX et python-multipart.
Le Python systeme dispose aussi de NumPy et HTTPX ; cela ne les rend pas disponibles
automatiquement dans le venv. `scripts/check_environment.py` distingue les interpreteurs.

## Verifications executees

- Tests de configuration, donnees, CSV, EDD/ATC, contraintes, quatre perturbations,
  passe fige, interruption/reprise, precedences, capacites de moules, calendriers,
  regles de surveillance, KPI numeriques et jeux aleatoires reproductibles.
- Generation effective de `data/synthetic/factory.json` avec 4 machines, 6 moules,
  6 produits et 12 commandes.
- Demonstration `scripts/demo_offline.py` : production normale puis quatre scenarios
  independants (panne M2 120 min, retard M1, moule MO1 indisponible, commande urgente).
  Les quatre replannings ATC sont FEASIBLE et passent la validation independante.
- Analyse syntaxique des fichiers Python sans import des dependances manquantes.

Le resultat final exact des tests et le nombre de fichiers analyses sont enregistres
dans `docs/validation-results.txt`, produit apres la derniere verification.

Exemple mesure dans la demonstration EDD initiale : makespan **342 minutes**, retard
pondere **0**, 12 commandes a temps. Les scenarios ATC peuvent degrader ces KPI :
ils demontrent la faisabilite et l'effet des perturbations, pas une amelioration garantie.

## Tests non executes

Trois modules sont ignores a la collecte avec une raison explicite :

- `test_optimizer.py` : OR-Tools absent (solution CP-SAT, irrealisabilite, replanification).
- `test_simulation.py` : SimPy absent (journal et interruption/reprise simules).
- `test_postgres.py` : SQLAlchemy absent (migrations, relations, versionnement,
  acceptation/rejet, conservation de reference et parcours FastAPI).

Un module ignore n'est pas un test reussi. Les migrations, requetes SQL, routes FastAPI,
simulation SimPy et vues Streamlit n'ont pas ete executes. Le scenario obligatoire
complet CP-SAT → PostgreSQL → dashboard → decision humaine reste a valider sur un poste
avec dependances installees et base PostgreSQL configuree.

## Reproduire

```powershell
.\.venv\Scripts\python.exe -m pytest -v
.\.venv\Scripts\python.exe -m pip check
.\.venv\Scripts\python.exe scripts/check_environment.py
.\.venv\Scripts\python.exe scripts/demo_offline.py
```

Le cache Pytest est desactive dans pyproject.toml car son renommage provoquait un
avertissement de permissions Windows. Les tests PostgreSQL appliquent les migrations
a la base explicitement nommee `_test` puis annulent les donnees de chaque test.
Ils ne detruisent pas la base et ne substituent jamais SQLite.

## Suite de validation apres installation

Installer requirements.txt, creer les deux bases et renseigner `.env` selon README.md.
Executer Alembic, seed, toute la suite Pytest, demarrer backend/dashboard et lancer
`scripts/demo.py`. Completer ensuite un test manuel des huit pages et des exports.
Les plages de versions du requirements.txt ne constituent pas un verrou de versions
valide ensemble ; figer les versions seulement apres ces verifications.
