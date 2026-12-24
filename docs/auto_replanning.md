# Replanification après une panne détectée

Pour les arrêts confirmés du connecteur Wokwi en mode `AUTO_STOP`, la file Double DQN assure le calcul et exige une décision humaine. Voir [le guide de validation](TESTS.md). Les modes décrits ci-dessous concernent le parcours synchrone, notamment la simulation.

## Essai dans l’application

1. Avec PostgreSQL démarré et le bon environnement Python activé, exécuter `python -m alembic upgrade head`. Démarrer l’API et Streamlit comme indiqué dans le README.
2. Générer et accepter un planning initial. Repérer une machine en production.
3. Dans Wokwi, envoyer des mesures normales puis maintenir cette machine à l’arrêt jusqu’à confirmation. Vérifier l’alerte et son événement. Une alerte qui attend encore une confirmation ne déclenche aucun calcul.
4. Ouvrir **Replanification intelligente**. La page vérifie les changements toutes les quatre secondes. Comparer les deux diagrammes et les indicateurs, puis accepter ou rejeter la proposition sélectionnée. Le rejet laisse les autres choix ouverts. L’acceptation remplace les alternatives.
5. Pour tester deux pannes, arrêter une deuxième machine avant de décider. Vérifier que les propositions précédentes sont marquées « Remplacée » et que les deux indisponibilités sont respectées.
6. Rétablir les mesures normales. Une fois la reprise confirmée, utiliser **Recalculer avec** pour demander une nouvelle référence. Ce choix reste facultatif et requiert une validation humaine.
7. Dans l’historique, retrouver l’événement, les dates, les méthodes, la recommandation, les indicateurs avant et après et les décisions.

Les événements industriels saisis directement conservent leur parcours manuel. Le déclenchement automatique concerne les événements issus de la détection, y compris après confirmation humaine d’une alerte.

## Choix du planning

`app/services/telemetry_service.py` relie l’épisode de panne à son événement. `app/services/auto_replanning.py` effectue le calcul dans la transaction protégée par le verrou de l’usine. La même panne conserve son rapport, même en cas d’échec. Le traitement est synchrone et peut retarder les mesures suivantes pendant le calcul.

Le mode assisté existant consulte Double DQN pour choisir EDD, ATC ou CP-SAT. Il peut retenir CP-SAT après comparaison. Dans ce cas, les deux rôles partagent le même résultat. CP-SAT dispose de cinq secondes de résolution, auxquelles s’ajoute le démarrage du processus. Le validateur commun filtre les plannings. Si le modèle manque, sort de son périmètre ou échoue, la référence prend le relais. Si CP-SAT échoue, EDD est essayé. Sans solution valide, le rapport explique l’échec et aucun choix ne peut être accepté.

Le classement minimise, dans l’ordre, le retard total, le nombre d’ordres en retard, la fin de production et les opérations modifiées. Le premier écart explique la recommandation. En cas d’égalité, la référence est privilégiée. Le modèle et ses règles d’éligibilité restent inchangés.

## Validation et annulation

Dans `config/validation.toml`, conserver `mode = "proposition"` pour décider manuellement. Une configuration absente ou invalide impose aussi ce choix. Avec `mode = "automatique"`, la prochaine panne applique directement la recommandation réalisable.

**Annuler** restaure la référence précédente tant que la version automatique est courante, sans nouvelle révision ni bilan. Les pannes restent enregistrées. L’ancien planning peut donc être obsolète. La proposition redevient disponible pour examen.

La migration `0005` autorise les états de remplacement et les décisions d’annulation. Les routes de reprise et d’annulation figurent dans `app/api/routes/production.py`. La comparaison et le journal se trouvent dans `dashboard/pages/planning.py` et `dashboard/pages/history.py`.

## Vérification automatisée

Utiliser une base PostgreSQL de test distincte configurée par `TEST_DATABASE_URL`. Exécuter `python -m pytest -q tests/test_incident_workflow.py tests/test_telemetry_postgres.py`, puis `python -m pytest -q` pour la suite complète.
