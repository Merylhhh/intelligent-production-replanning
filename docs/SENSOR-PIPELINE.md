# Pipeline de mesures et fiabilisation — 18 novembre 2026

## Résultat et périmètre

Le MVP démontre les sept phases avec flux synthétiques, import et simulateur MQTT Wokwi :

`mesures simulées/importées → ingestion validée → PostgreSQL → règles + EWMA →
alerte expliquée → politique d’événement → replanification → comparaison → décision humaine`.

Les imports sont des observations fournies par l’utilisateur. Wokwi fournit un flux
simulé temps réel ; aucun capteur physique, OPC UA ou connecteur ERP/MES n’est déclaré.

## Migration et lancement

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe scripts/seed_database.py
```

La migration 0002 ajoute `sensor_readings` et `sensor_detector_states`, puis les liens
et décisions de politique dans `monitoring_alerts`. La migration 0003 ajoute la source
WOKWI à la contrainte de provenance, sans supprimer de données.
Le seed conserve une usine existante, même si elle contient plus de 12 commandes.
L’endpoint `/api/health` vérifie PostgreSQL et la révision de migration attendue.

Terminal backend :

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

Terminal interface :

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

Ouvrir http://localhost:8501. Après une mise à jour de code déjà chargé, redémarrer les
deux processus pour éviter de conserver d’anciens modules Python en mémoire.

## Mesures

Chaque mesure contient : identifiant, machine, source, horodatage avec fuseau,
minute de simulation, température en °C, vibration en mm/s, courant en A et état
marche/arrêt. Les nombres non finis, ressources inconnues et horodatages incohérents
sont rejetés. Pour les sources SIMULATED et IMPORTED, `timestamp` doit correspondre à
`Factory.origin + time minutes`. WOKWI conserve l’horodatage réel de réception et pointe
`time` sur l’horloge courante de l’usine.
`recorded_at` est la date réelle d’enregistrement, distincte de l’horodatage simulé.
SIMULATED et IMPORTED suivent la résolution d’une minute. WOKWI peut enregistrer les
mesures reçues toutes les deux secondes sans faire avancer l’horloge de production.

Le générateur fournit trois scénarios reproductibles pour une graine, un instant et
une configuration donnés : NORMAL, TEMPERATURE_DRIFT et STOP. Les valeurs par défaut
(cible 60 °C, écart-type de référence 1 °C, courant voisin de 8 A, vibration voisine
de 2 mm/s) sont entièrement fictives et ne constituent pas des seuils industriels.
Un lot trop court ou une configuration peu sensible peut ne pas produire d’alerte.

L’ingestion est atomique dans la transaction HTTP. Le même identifiant et le même
contenu peuvent être rejoués sans redétection. Un identifiant réutilisé avec un autre
contenu ou une observation hors ordre est refusé. Les flux SIMULATED et IMPORTED sont
séparés par machine. Le flux WOKWI est distinct et possède sa configuration MQTT/EWMA.
Il n’y a pas de réécriture silencieuse des anciennes mesures.

## EWMA réellement implémenté

L’état est conservé en PostgreSQL pour chaque couple machine/source : nombre de points,
dernière valeur EWMA, dépassements consécutifs et état des alarmes. Le découpage d’une
séquence en plusieurs requêtes ne réinitialise donc pas le détecteur.

`z_n = λ x_n + (1−λ) z_(n−1)`, avec `z_0 = μ`.

Limites transitoires :

`μ ± L σ sqrt( λ/(2−λ) × [1−(1−λ)^(2n)] )`.

Valeurs par défaut : λ=0,3, L=3, μ=60, σ=1 ; cinq observations de chauffe, puis deux
dépassements consécutifs avant alerte. La phase de chauffe n’est pas un entraînement
ni une estimation de σ. Les paramètres sont des références configurées, non recalibrées
sur le lot anormal. Une alerte est émise au début d’un épisode ; le retour dans les
limites réarme le détecteur. Les paramètres d’un flux existant sont verrouillés pour
éviter de réinitialiser son historique sans trace.

Référence : [NIST/SEMATECH, EWMA Control Charts](https://www.itl.nist.gov/div898/handbook/pmc/section3/pmc324.htm).
Les hypothèses statistiques et une référence représentative devraient être validées
avant un usage sur des données industrielles réelles.

Les règles existantes restent actives. Les mesures ajoutent une règle sur l’état
`running=False` et une règle de seuil thermique. Vibration et courant sont stockés et
affichés ; aucun modèle multi-capteurs ou détecteur vibratoire n’est revendiqué.

## Politique de décision

| Observation | Événement proposé | Création automatique |
|---|---|---|
| SENSOR_STOP, opération touchée | MACHINE_DOWN | Seulement en mode AUTO_STOP et si l’état permet un nouvel événement |
| EWMA_TEMPERATURE | MACHINE_DELAY préventif | Jamais ; confirmation humaine requise |
| SENSOR_TEMPERATURE | MACHINE_DELAY préventif | Jamais ; confirmation humaine requise |
| Aucun chevauchement avec le plan | Aucun besoin de replanification automatique | Confirmation possible pour déclarer l’indisponibilité |
| Référence déjà obsolète | Décision différée | Recalculer et accepter une référence avant un nouvel événement |
| Mesure antérieure à l’horloge | Historique uniquement | Événement antidaté interdit |

La durée initiale est de 120 minutes pour un arrêt et de 15 minutes pour une précaution
thermique. Ces valeurs sont configurables avant le premier point du flux.
Une dérive EWMA ne prouve pas une panne. L’historique relie mesure → alerte → événement → proposition → décision.

REVIEW est le mode par défaut. AUTO_STOP ne peut créer qu’un événement, jamais accepter
un planning. Même après création automatique d’un événement, le plan appliqué reste
la référence précédente jusqu’à une décision explicite d’acceptation. Un rejet la conserve
également, tout en laissant visible son éventuelle obsolescence.

L’horloge industrielle avance lors de l’événement. L’heure de la dernière observation
ne fait pas avancer silencieusement toute la production. Les observations et les
indisponibilités déclarées sont deux états distincts et traçables.

## Examiner un arrêt

1. Dans **Sources et capteurs simulés**, choisir la presse puis **Alertes et politique**.
2. Activer **Examiner l’arrêt** sur une alerte en attente. Vérifier qu’il y a bien une
   panne. Une presse sans travail peut aussi être à l’arrêt.
3. Vérifier la durée et les opérations touchées. Si la référence est à jour et qu’une
   opération est touchée, comparer le retard, la fin de production, la stabilité et les
   livraisons pour EDD et ATC. Ces calculs en mémoire ne créent aucune version.
4. Pour enregistrer cette indisponibilité, cocher la confirmation puis cliquer sur
   **Créer l’événement depuis cette alerte**. Ouvrir **Replanification intelligente**
   pour calculer une proposition et la soumettre à validation.

Pour M2 arrêtée à la minute 11 et en marche à la minute 12, le créneau proposé est
`[11, 12)`, soit une minute. Le serveur cherche le premier `running=true` qui suit
l’arrêt sur la même machine et la même source. Un état absent ne marque aucune reprise.
Le flux `IMPORTED` regroupe les imports manuels et Wokwi. Éviter de mélanger ces deux
origines sur une même machine pendant le scénario.

En supposant un arrêt continu, le dernier signal d’arrêt inclus fixe la durée minimale.
La première reprise fixe la durée maximale. Si les mesures sont espacées, le planificateur
peut ajuster la durée entre ces bornes. Sans reprise, l’estimation reste modifiable
dans l’horizon de production. Un changement des bornes, du planning ou de la révision
impose de revoir la décision. L’estimation initiale et les observations utilisées
sont conservées avec l’événement. Un événement déjà créé, y compris en mode
`AUTO_STOP`, conserve sa durée d’origine.

## Scénario conseillé dans l’interface

1. Générer puis accepter un planning dans Planning de production / Validation et KPI.
2. Ouvrir Sources et capteurs simulés et choisir une machine occupée.
3. Sélectionner Dérive progressive, 18 mesures et le mode REVIEW.
4. Cliquer Simuler et ingérer les mesures.
5. Examiner Mesures et EWMA puis Alertes et politique : valeur EWMA, limites, source,
   motif de la décision et opérations touchées sont affichés.
6. Si une indisponibilité préventive est justifiée, cocher la confirmation puis créer
   l’événement. La mesure ne devient pas automatiquement une panne.
7. Ouvrir Replanification intelligente, calculer, comparer puis accepter ou rejeter.

Pour un arrêt : choisir STOP et éventuellement AUTO_STOP. Pour conserver la maîtrise
du scénario, vérifier l’instant de départ et les opérations prévues sur la machine.
Le générateur poursuit automatiquement après la dernière mesure simulée du flux.
Une observation historique ou sans impact n’impose pas de replanification.

## API ajoutée

| Route | Fonction |
|---|---|
| POST /api/telemetry/simulate | Générer puis ingérer, jamais une réponse simulée sans stockage |
| POST /api/telemetry/ingest | Ingestion atomique de 1 à 500 mesures |
| GET /api/telemetry/readings | Dernières mesures chronologiques, filtre machine, limite 1000 |
| GET /api/telemetry/status | Comptages par source et état des flux |
| GET /api/telemetry/alerts | Alertes, preuves, politique et liens événement |
| GET /api/telemetry/alerts/{id}/review | Examiner un arrêt et son impact avant confirmation |
| POST /api/telemetry/alerts/{id}/event | Confirmer un événement, réévaluation et idempotence |
| GET /api/capabilities | Capacités implémentées/futures, matériel absent, état CP-SAT |
| POST /api/diagnostics/cp-sat | Vérifier le solveur sur un cas synthétique, sans persistance |

Les routes de planning, comparaison, acceptation/rejet et les alertes historiques
restent disponibles. Swagger décrit les contrats complets.

## Fiabilité CP-SAT et versions

OR-Tools 9.10.4067 est vérifié sur ce poste Windows/Python 3.12.1. La version est
épinglée dans requirements.txt et le reste de l’environnement vérifié dans
requirements-lock-windows-py312.txt. Les constats de plantage du 12 novembre sont
historiques ; ils ne sont pas présentés comme les résultats actuels.

Le modèle natif s’exécute dans un processus enfant, via un protocole JSON sans shell.
Le budget natif reste configurable. Un délai supplémentaire de 20 secondes borne
le démarrage et la construction ; le processus est arrêté au dépassement. Crash,
timeout ou réponse invalide donnent UNKNOWN sans tuer le backend et sans substituer
une heuristique. Le temps de calcul affiché inclut maintenant le démarrage du processus.
OPTIMAL ne certifie que le modèle, l’horizon et les poids utilisés.

## Validation reproductible sans toucher à l’usine principale

```powershell
.\.venv\Scripts\python.exe scripts/run_tests.py -q
.\.venv\Scripts\python.exe scripts/demo_sensor_pipeline.py --accept-demo-plans
```

Le premier script prépare une base dont le nom finit par `_test` ; il refuse le nom
de la base principale. Les migrations y sont appliquées et les données de chaque
test sont annulées par rollback. Le second utilise réellement FastAPI et PostgreSQL
dans une transaction de démonstration annulée à la fin. L’option autorise explicitement
les deux décisions ACCEPT de cette démonstration isolée. Les données existantes ne
sont jamais effacées pour forcer le scénario.

Rapports : `outputs/reliability/` (ignoré par Git). Le rapport versionné
`docs/validation-2026-11-19.txt` contient les résultats finaux réellement exécutés.

Le contrôle du 18 novembre a montré : 18 mesures, un événement d’arrêt, deux décisions,
5 opérations modifiées, makespan 262 → 331 minutes et retard pondéré nul. Les deux
calculs de ce scénario ont retourné OPTIMAL. Ces valeurs ne sont pas promises pour
une autre usine ou un autre historique.

La migration de la base principale a conservé les compteurs des onze tables existantes
et l’identifiant du planning appliqué. Aucune mesure de démonstration n’y a été injectée.
