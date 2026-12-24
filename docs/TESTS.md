# Vérifier le système de replanification

## Parcours après fusion

Les sept écrans de Maryam restent accessibles, avec **Pilotage automatique** et **Machine Learning** en complément. Le parcours Playwright ML vérifie les quatre machines et l’absence de modification du planning. Les résultats chiffrés en fin de guide correspondent à la campagne de fusion de Maryam, antérieure à l’intégration ML. Appliquer les migrations avec `python -m alembic upgrade head` dans l’environnement de l’application avant de redémarrer la production. Les tests utilisent leur propre base.

- **Planning** permet de générer une référence et de l’accepter, y compris pendant une indisponibilité. **Replanification** conserve la comparaison avant/après, la proposition unique, la recherche d’une alternative et la reprise anticipée. La simulation utilise le calcul de `auto_replanning.py`. La configuration livrée dans `config/validation.toml` demande une validation humaine. Le mode optionnel de Maryam et son annulation restent disponibles pour les scénarios compatibles.
- Le connecteur Wokwi utilise `AUTO_STOP`. Un dépassement numérique isolé ne suffit pas pour bloquer une presse. Un arrêt confirmé déclenche la file de `automation.py`. Double DQN oriente la comparaison EDD, ATC, CP-SAT et GA. Un rejet depuis l’une ou l’autre page réutilise cette file et exclut les solutions rejetées. Une nouvelle révision invalide les anciens calculs. Seule l’acceptation applique cette proposition.
- **Surveillance** regroupe les signaux d’un incident. **Historique** filtre les sections par journée de Paris et propose le CSV complet. Les exports de test sont synthétiques.

## Préparer une session PowerShell

Exécuter depuis la racine avec Python 3.12 et Docker Desktop. Utiliser une base jetable dédiée et garder ces variables dans le terminal de test uniquement. Les identifiants ci-dessous sont ceux de ce conteneur local temporaire. Changer le port dans les trois commandes s’il est occupé.

```powershell
py -3.12 -m venv .venv
$p = '.\.venv\Scripts\python.exe'
& $p -m pip install -r requirements-qa.txt
& $p -m pip install torch --index-url https://download.pytorch.org/whl/cpu
& $p -m pip check
& $p -m playwright install chromium firefox
docker run -d --rm --name ipr-ci-tests -p 127.0.0.1:55739:5432 -e POSTGRES_PASSWORD=ipr_test_only -e POSTGRES_DB=rl_demo postgres:16
docker exec ipr-ci-tests pg_isready -U postgres
# Une fois le serveur disponible
docker exec ipr-ci-tests createdb -U postgres rl_test
$env:DATABASE_URL = 'postgresql+psycopg://postgres:ipr_test_only@127.0.0.1:55739/rl_demo'
$env:TEST_DATABASE_URL = 'postgresql+psycopg://postgres:ipr_test_only@127.0.0.1:55739/rl_test'
$env:PYTHONUTF8 = '1'
New-Item -ItemType Directory -Force reports | Out-Null
```

Le suffixe `_test` et la séparation des bases sont obligatoires. Les tests PostgreSQL appliquent Alembic et annulent les transactions. Chaque test système crée puis supprime son propre schéma. FastAPI et Streamlit démarrent sur des ports de boucle locale libres. La valeur `IPR_SENSOR_INPUT=api-only` est passée aux processus de test pour isoler le broker public et le générateur. Le moteur de calcul reste actif.

## Qualité, tests et couverture

```powershell
& $p -m ruff check --select E9,F821,F822,F823 app dashboard scripts tests qa alembic
& $p -m ruff check qa tests/test_api_contracts.py tests/test_components_history.py tests/test_security_contracts.py tests/test_pilot_integration.py
& $p -m ruff format --check qa tests/test_api_contracts.py tests/test_components_history.py tests/test_security_contracts.py tests/test_pilot_integration.py
& $p -m compileall -q app dashboard scripts alembic qa
& $p -c "from app.main import app; assert '/api/orders' in app.openapi()['paths']"
& $p -m pytest -q
```

Pour une catégorie, utiliser par exemple `& $p -m pytest -p qa.suites --suite integration -q`. La boucle suivante exécute les huit catégories séparément et produit les rapports. Un fichier de test nouvellement ajouté à `tests/` relève de la régression tant qu’il ne figure pas dans `qa/suites.py`. Les tests désélectionnés lors du passage d’une catégorie sont exécutés dans les autres.

```powershell
& $p -m coverage erase
$failed = @()
foreach ($suite in 'unit','integration','api','functional','frontend','regression','database','security') {
  & $p -m coverage run --append -m pytest -p qa.suites --suite $suite -q --junitxml="reports/$suite.xml"
  if ($LASTEXITCODE) { $failed += $suite }
}
& $p -m coverage xml -o reports/coverage.xml
& $p -m coverage json -o reports/coverage.json
& $p -m coverage html -d reports/html
& $p -m coverage report --include="app/*" -m > reports/backend.txt
& $p -m coverage report --include="dashboard/*" -m > reports/frontend.txt
& $p -m qa.report | Tee-Object -FilePath reports/summary.md
if ($failed) { throw "Échecs dans $failed" }
```

## Navigateurs, charge et sécurité

```powershell
foreach ($browser in 'chromium','firefox') {
  $env:BROWSER = $browser
  & $p -m pytest qa/test_browser.py -q --junitxml="reports/$browser.xml"
  if ($LASTEXITCODE) { throw "Échec dans $browser" }
}
& $p -m pytest qa/test_load.py -q --junitxml=reports/load.xml
if ($LASTEXITCODE) { throw 'Échec de charge ou de concurrence' }
& $p -m qa.report | Tee-Object -FilePath reports/summary.md
& $p -m bandit -r app dashboard scripts -ll -f json -o reports/bandit.json
$static = $LASTEXITCODE
& $p -m pip_audit -r requirements.txt --format json --output reports/audit.json
$audit = $LASTEXITCODE
& $p -m qa.security_report reports
if ($static -or $audit) { throw 'Consulter les rapports de sécurité' }
```

Les résultats et les captures en cas d’échec restent dans `reports/`, hors Git. Utiliser un dossier de rapports neuf pour éviter de mélanger les campagnes. À la fin, arrêter uniquement le conteneur jetable avec `docker stop ipr-ci-tests` et fermer ce terminal.

## GitHub Actions

- **CI** vérifie chaque push de branche, chaque pull request, les lancements manuels et les lundis à 04 h 15 UTC. Le job principal dispose de PostgreSQL 16, Python 3.12 et PyTorch CPU. Les étapes de test restent indépendantes après l’installation. Les erreurs restent bloquantes et les résultats partiels sont publiés dans `tests-and-coverage`. Le job de sécurité exécute Bandit et pip-audit hors push, dont les pull requests et le contrôle hebdomadaire.
- **System** exécute les deux navigateurs sur les pull requests. Le lundi à 05 h 30 UTC il ajoute la charge progressive et la concurrence. Dans **Actions → System → Run workflow**, choisir `all`, `chromium`, `firefox` ou `load`. Les rapports sont dans `system-<profil>`.
- Les tests utilisent Streamlit AppTest et Playwright. Le projet ne possède pas de frontend Node séparé. La compilation Python et la génération OpenAPI contrôlent la construction. Aucun CRUD fictif, entraînement RL, accès matériel, WebKit ou test de saturation d’un serveur externe n’est inclus. Les tests de charge bornés ne déterminent pas la capacité maximale d’une usine.

```powershell
git status --short
git add -- app dashboard qa tests scripts .github/workflows docs README.md requirements-qa.txt pyproject.toml
git diff --cached --check
git diff --cached --stat
git commit -m "Add automated tests and CI pipeline"
git push origin main
```

## Résultats locaux de la fusion de maryam (4990c1e)

336 tests réussis, aucun ignoré. Les deux navigateurs vérifient la simulation, le rejet, l’alternative et l’acceptation, puis deux ingestions, le calendrier, les 54 mesures distinctes, les décisions dans le CSV et l’égalité de l’export après redémarrage. Le deuxième parcours rejoue 12 mesures de test pour les quatre presses via HTTP, confirme M2, vérifie la déduplication et la décision du vrai moteur, puis traverse les deux écrans. Il ne certifie pas la disponibilité de Wokwi en ligne.

La charge porte sur 272 lectures locales avec contrôle du contenu et de la latence. Un test distinct envoie deux décisions concurrentes et exige une réussite et un conflit HTTP 409. Les valeurs suivantes sont propres à cette machine. Le résumé indique la couverture en lignes. Les rapports détaillés tiennent également compte des branches. Le solveur isolé tourne dans un sous-processus que le compteur du processus parent ne mesure pas.

| Suite | Réussis | Échecs | Ignorés |
|---|---:|---:|---:|
| api | 6 | 0 | 0 |
| chromium | 2 | 0 | 0 |
| database | 30 | 0 | 0 |
| firefox | 2 | 0 | 0 |
| frontend | 56 | 0 | 0 |
| functional | 33 | 0 | 0 |
| integration | 63 | 0 | 0 |
| load | 2 | 0 | 0 |
| regression | 38 | 0 | 0 |
| security | 3 | 0 | 0 |
| unit | 101 | 0 | 0 |

| Clients | Requêtes | Erreurs | p95 (ms) | Requêtes/s |
|---:|---:|---:|---:|---:|
| 1 | 24 | 0 | 37.5 | 46.2 |
| 4 | 24 | 0 | 44.3 | 114.0 |
| 8 | 32 | 0 | 97.1 | 108.6 |
| 16 | 64 | 0 | 225.5 | 95.0 |
| 32 | 128 | 0 | 314.6 | 108.4 |

app/ · 3782/4259 lignes (88.8 %)
Modules sans ligne exécutée app/optimizer/worker.py

dashboard/ · 1630/2131 lignes (76.5 %)
Modules sans ligne exécutée dashboard/pages/screens.py

### Bandit · 0 signalement(s) de niveau moyen ou élevé
### pip-audit
- pillow 13.0.0 · CVE-2026-137940 · aucun correctif indiqué

Ruff, compilation, OpenAPI, vérification des dépendances installées et actionlint ont réussi. Le contrôle pip-audit reste en échec. La dernière version de Pillow proposée par l’index lors du contrôle est 13.0.0. Aucun avis n’est exclu. Relancer l’audit après publication d’une correction.
