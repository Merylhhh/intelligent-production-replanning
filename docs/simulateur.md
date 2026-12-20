# Intégration Wokwi / MQTT

## Messages attendus

L’ESP32 publie un message toutes les deux secondes sur `ipr-maryam-7391/machines/{M1..M4}/metrics` via `broker.hivemq.com:1883` (MQTT sans TLS, port public 1883). Le topic contient l’alias machine et le JSON doit contenir les mêmes valeurs :

```json
{"machine":"M1","temperature":65.3,"vibration":2.0,"cycle_time":30.1,"running":true}
```

Les champs sont obligatoires. Température, vibration et cycle sont des nombres finis et bornés ; `running` doit être un booléen. Les clés supplémentaires, JSON invalide, alias/topic incohérents et machines inconnues sont ignorés et consignés dans les logs.

## Correspondance des machines

La correspondance est définie dans [`config/wokwi.toml`](../config/wokwi.toml) : `M1 → M1`, `M2 → M2`, `M3 → M3`, `M4 → M4`. Ces identifiants sont les machines déjà présentes dans les données de l’usine ; le connecteur ne crée aucune machine. Si les identifiants de l’usine changent, modifier cette table avec les IDs existants.

## Détection

Les mesures sont stockées dans PostgreSQL avec la source `WOKWI`, y compris la durée de cycle. L’horodatage réel de réception est conservé, tandis que les événements utilisent l’instant courant de l’usine ; ainsi, les messages reçus toutes les deux secondes ne font pas avancer artificiellement l’horloge de production. L’EWMA existant tourne avec une cible de 65 °C. La configuration et les règles sont centralisées dans `config/wokwi.toml` :

- température : alerte si elle atteint 85 °C, ou si l’EWMA confirme une dérive à la hausse ; retour sous 82 °C pour lever le signal ;
- vibration : alerte au-dessus de 6 mm/s, retour sous 5,5 mm/s ;
- arrêt : `running=false` ;
- trois mesures consécutives confirment chaque défaut ; trois mesures normales ferment l’alerte. Une seule alerte reste ouverte par métrique et épisode.

Une panne confirmée crée un événement machine avec la métrique, la valeur mesurée, le seuil, la gravité et la preuve des mesures. Un événement rend la référence de planning obsolète et permet de lancer une replanification. Il ne valide ni n’applique le nouveau planning : cette décision reste humaine dans l’écran de validation.

## Lancer l’application avec Wokwi

1. Configurer `DATABASE_URL` dans `.env` et démarrer PostgreSQL.
2. Appliquer la migration : `alembic upgrade head`.
3. Démarrer l’API : `uvicorn app.main:app --host 127.0.0.1 --port 8000`.
4. Démarrer le front : `streamlit run dashboard/app.py`.
5. Dans le sketch Wokwi, configurer le broker `broker.hivemq.com`, port `1883`, et publier les JSON ci-dessus sur le topic de l’alias. Au démarrage de l’API, son client MQTT s’abonne à `ipr-maryam-7391/machines/+/metrics`; Paho réessaie automatiquement après une coupure.
6. Ouvrir **Sources et capteurs simulés**. Les quatre cartes affichent l’état et l’âge du dernier message. Les graphes température/EWMA et seuils, alertes, événements et mesures se mettent à jour automatiquement pendant que la page est ouverte.

L’API écrit dans son journal les tentatives et résultats de connexion, l’abonnement confirmé, chaque message (topic et JSON), les mesures enregistrées et les erreurs de validation ou de stockage. Avec Uvicorn, ces lignes apparaissent dans le terminal backend avec le préfixe `[WOKWI]`.

La page indique **Données simulées via Wokwi**. Après cinq secondes sans message, l’état devient **Pas de données**. Une machine devient **En panne** ou **Attention** après les confirmations successives, pas sur une mesure isolée.

## Vérification locale

Les scénarios pytest PostgreSQL ajoutés simulent les JSON Wokwi normaux, la dérive thermique, les vibrations fortes et l’arrêt ; ils vérifient également la confirmation en trois mesures, la création d’événement et la fermeture au retour à la normale :

```powershell
pytest tests/test_telemetry_postgres.py -k wokwi
```

Les tests nécessitent `TEST_DATABASE_URL` pointant vers une base PostgreSQL de test dont le nom se termine par `_test`. Ils ne publient pas sur le broker public.

Pour tester la connectivité du broker et écouter le topic pendant 20 secondes :

```powershell
.\.venv\Scripts\python.exe scripts/test_mqtt.py
```

Le script affiche séparément l’état réseau, l’abonnement confirmé, chaque message reçu et le nombre total reçu. Un retour sans messages avec connexion OK signifie que le topic n’a rien publié pendant la fenêtre d’écoute ; un échec TCP/DNS signifie que le broker/port est inaccessible depuis le réseau d’exécution.

Pour vérifier aussi l’ingestion, ajouter `--publish-normal` : le script publie trois mesures normales synthétiques vers M1 près de la fin de l’écoute. Cela teste le backend abonné ; ne pas utiliser cette option si l’on veut mesurer uniquement les publications de l’ESP32.

## Diagnostic effectué le 20 décembre 2026

- Le test simple s’est connecté à HiveMQ, a obtenu le SUBACK sur le topic wildcard et n’a reçu aucune publication spontanée en 20 secondes. TCP/1883 n’est donc pas bloqué sur le réseau externe utilisé pour le test ; la connexion depuis l’environnement sandbox local, elle, échouait.
- Une exécution avec `--publish-normal` a reçu les trois messages de test. Les logs Uvicorn `[WOKWI]` confirment leur topic/payload et leur stockage. L’API indique `wokwi_connected=true`; M1 apparaît `NORMAL` pendant les dix secondes suivant un message, puis `Pas de données` sans nouveau message.
- Le sketch fourni par Maryam correspond au contrat backend : topic par machine, cinq champs JSON attendus, publication toutes les deux secondes. Il est maintenant la source du mode direct dans `wokwi/direct_mqtt`, avec les commandes série et l’alternance automatique entre normal et panne. Le circuit à capteurs et le replay `PLAN_DRIVEN` historique restent séparés dans `wokwi/four_machines`.
- Le firmware de ce sketch a compilé avec PlatformIO. Une simulation courte a publié quatre tours de mesures, soit 16 messages : quatre par machine. Les logs backend confirment les topics/payloads, leur stockage et zéro alerte sur ces valeurs normales. La compilation Windows utilise un lecteur temporaire court pour éviter la limite de longueur de commande de `CreateProcess`.
- Le lanceur `scripts/run_wokwi_four_demo.py` synchronise le sketch fourni dans le projet local Wokwi et utilise l’abonnement direct de l’API, sans bridge intermédiaire. Après l’arrêt de la simulation, les cartes reviennent à `Pas de données` dix secondes plus tard ; les mesures restent disponibles dans l’historique.
- Lors de ce diagnostic, la page capteurs était accessible (`/_stcore/health = ok`) et son fragment se rafraîchissait toutes les cinq secondes; la cadence courante de 2 secondes est documentée dans la section « Cadence Wokwi accélérée ».

Pour un projet Wokwi déjà ouvert dans le navigateur, utiliser [`wokwi/direct_mqtt/sketch.ino`](../wokwi/direct_mqtt/sketch.ino) et [`wokwi/direct_mqtt/diagram.json`](../wokwi/direct_mqtt/diagram.json). Les fichiers locaux ne modifient pas automatiquement le projet distant.
## Diagnostic des mesures invisibles et état MQTT

Le consommateur MQTT direct valide le JSON et l'alias machine, puis enregistre la mesure avec `source=WOKWI` via `TelemetryService.ingest`. Il n'envoie ni ne vérifie `expected_revision` / `expected_plan_id`, et ne dépend pas de l'existence ou de la fraîcheur du planning appliqué. Un planning obsolète n'empêche donc ni le stockage ni le calcul EWMA et des seuils. Le bridge historique `scripts/wokwi_mqtt_bridge.py` passe par `POST /api/telemetry/ingest` avec `source=IMPORTED`; il envoie les gardes de révision/plan uniquement lorsque les options `--expected-revision` et `--expected-plan-id` sont fournies. Le replay `PLAN_DRIVEN` fournit ces gardes, car son scénario est calculé depuis un instantané de planning.

Les JSON illisibles, alias inconnus, alias/topic incohérents et machines absentes des données usine sont ignorés avec un avertissement. Les erreurs de stockage sont aussi journalisées, car la mesure ne peut pas être annoncée enregistrée si sa transaction échoue. Une panne capteur confirmée ouvre son événement même si la référence appliquée est obsolète; si une indisponibilité couvre déjà l'arrêt, l'événement existant reste la référence. L'événement peut être replanifié; la nouvelle proposition doit ensuite être comparée et acceptée humainement avant de devenir le planning appliqué. L'ingestion MQTT ne valide jamais un planning.

`GET /health/mqtt` (également `GET /api/health/mqtt`) expose la connexion, l'heure et le topic du dernier message, les compteurs reçus, enregistrés et ignorés, ainsi que le dernier motif et le décompte par motif. Les compteurs sont en mémoire et repartent à zéro au redémarrage du backend. La page « Sources et capteurs simulés » les affiche et lit les mesures des quatre machines sans filtre machine ou source (SIMULATED, IMPORTED et WOKWI); elle affiche jusqu'aux 10 000 observations les plus récentes, et les courbes distinguent machine et source.

Pour redémarrer manuellement sous PowerShell, depuis la racine du dépôt :

```powershell
Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force }
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Dans un autre terminal pour le front :

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py --server.address 127.0.0.1
```

Vérifier `http://127.0.0.1:8000/health/mqtt` et les lignes `[WOKWI]` du terminal backend. `messages_received` compte les publications arrivées; `messages_recorded` et `messages_ignored` donnent les résultats, avec `last_ignored_reason` et `ignored_reasons` pour expliquer les messages non enregistrés.

## Tests du chemin MQTT direct

Les tests du listener injectent les payloads normaux, thermiques, vibratoires et d'arrêt par le callback MQTT. Ils vérifient l'enregistrement sans planning, l'ingestion et les événements malgré une référence obsolète, ainsi que les compteurs d'ignorés pour JSON invalide et alias inconnu. Les tests d'intégration PostgreSQL nécessitent `TEST_DATABASE_URL` vers une base dédiée dont le nom finit par `_test`; les tests de dashboard utilisent un faux client HTTP.

Commande utilisée avec la base de test locale configurée :

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_telemetry_postgres.py tests/test_wokwi_unit.py tests/test_dashboard.py -q
```

Résultat précédent : 62 tests réussis. Le test UI confirme que les appels de lecture ne transmettent aucun filtre machine ou source. Le parcours existant de génération, comparaison et acceptation humaine confirme aussi que l'événement ne met jamais son planning à jour tout seul.

Lors du redémarrage final, le backend s'est connecté à HiveMQ et a reçu le SUBACK sur le wildcard. Aucun message spontané du navigateur Wokwi n'est arrivé pendant la fenêtre de vérification de 20 secondes; les compteurs sont restés à zéro. Les tests MQTT simulés ci-dessus valident donc l'ingestion et les quatre scénarios côté callback/PostgreSQL, mais cette dernière fenêtre n'a pas permis de confirmer une publication live du navigateur.

## Cadence Wokwi accélérée

Le sketch navigateur envoie maintenant une mesure par machine chaque seconde, après cinq secondes de valeurs normales puis dix secondes de panne. Les délais utilisés par l'application sont dans `config/wokwi.toml` : `mqtt.message_interval_seconds=1`, `stream.ui_refresh_seconds=2`, `stream.stale_after_seconds=5`, `thresholds.confirm_samples=3` et `thresholds.clear_samples=3`. La page lit ces paramètres pour actualiser le fragment à 2 secondes et affiche ce rythme; le backend marque **Pas de données** au-delà de cinq secondes depuis la dernière mesure.

Le détecteur confirme chaque métrique sur trois mesures consécutives. Il maintient une seule alerte ouverte pour un épisode, puis la ferme après trois mesures normales consécutives. Pour la dérive thermique progressive, le compteur commence lorsque la mesure dépasse le seuil de 85 °C ou que l’EWMA confirme la hausse; selon la vitesse de montée, les trois mesures confirmatrices peuvent donc survenir après le début des dix secondes de panne. Les alertes créent les événements capteur, sans appliquer de planning; replanification et validation humaine restent nécessaires.

Le test PostgreSQL `test_direct_mqtt_one_second_cycles_confirm_and_clear_each_fault_once` injecte 80 messages au callback MQTT selon le rythme par machine d'une seconde : cinq tours normaux, dix tours avec dérive thermique sur M1, vibration forte sur M2 et arrêt sur M3, puis cinq tours normaux. Il vérifie trois alertes (une par défaut), leurs événements, l’absence de doublon, leur fermeture au retour à la normale, les compteurs du listener, et le statut **Pas de données** après 5 secondes mais **Normal** avant le seuil. Il utilise une horloge simulée, sans attendre 20 secondes réelles ni publier sur le broker public.

Après ajout du scénario de cadence rapide et des contrôles de seuil, la suite ciblée a passé 63 tests PostgreSQL, listener et interface.

## Consulter la base PostgreSQL locale

Pour afficher les tables publiques et leurs effectifs, le schéma des mesures, les dernières mesures et anomalies, les alertes/événements et l’état MQTT courant, exécuter depuis la racine :

```powershell
.\.venv\Scripts\python.exe scripts/voir_mesures.py
```

Le script lit la `DATABASE_URL` de `.env` dans une transaction PostgreSQL `READ ONLY`; il n’insère, ne modifie et ne supprime aucune donnée. Il ne révèle ni identifiant sensible ni valeur de connexion. La table télémétrie est `public.sensor_readings`; le champ JSONB `payload` conserve les mesures Wokwi.

## Tableau des mesures dans le tableau de bord

Dans « Sources et capteurs simulés » → « Mesures et EWMA », les graphiques et le tableau utilisent les mêmes filtres : source (WOKWI par défaut), machine (Toutes) et fenêtre (3 minutes par défaut, 1 min, 10 min, 1 h ou Tout). Les lignes sont triées par horodatage d’observation décroissant; seules les colonnes métier lisibles sont présentées. Les anomalies (température au seuil configuré ou supérieur, vibration au-dessus du seuil, ou machine arrêtée) sont signalées par texte/icône et fond rouge clair; les températures proches du seuil sont indiquées en orange.

Le tableau présente 50 mesures par page, conserve ses filtres et son numéro de page lors de l’actualisation automatique configurée (2 s par défaut), indique le nombre affiché et permet d’exporter en CSV les lignes filtrées. Quatre cartes donnent la dernière mesure disponible par machine pour la source sélectionnée. Ces changements ne touchent pas aux données PostgreSQL.

## Générateur local de secours

`scripts/generate_sensor_data.py` peut produire des mesures sans broker, Wokwi ni accès Internet. Il appelle `TelemetryService.ingest` directement dans le processus Python : les mesures `GENERATOR` sont stockées dans `sensor_readings`, puis parcourent EWMA, les règles de confirmation, les alertes et la politique habituelle de création d’événements. Le générateur ne modifie ni ne supprime les lignes existantes. La vérité terrain est isolée dans les colonnes `fault_label` (`normal`, `thermique`, `vibration`, `arret`) et `fault_id`; les payloads de mesure restent au format télémétrie et le détecteur ne consulte pas ces colonnes.

La séquence commence par 5 à 10 secondes normales, puis alterne avec des épisodes aléatoires de 8 à 15 secondes sur une ou deux machines; température, vibration et cycle conservent les amplitudes du sketch Wokwi avec du bruit reproductible. Les horodatages sont simulés, à une seconde d’intervalle. Exemple de lancement (60 minutes simulées, 60 fois plus vite que le temps réel) :

```powershell
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe scripts/generate_sensor_data.py --minutes 60 --machines M1,M2,M3,M4 --seed 42 --speed 60
```

Options disponibles : `--minutes` (défaut 60), `--machines` (défaut M1 à M4), `--seed` (défaut 42), `--speed` (défaut 60 secondes simulées par seconde réelle) et `--dry-run` (simulation sans connexion ni écriture). L’historique préexistant n’est jamais remplacé. La migration ajoute la source `GENERATOR` et les deux colonnes de vérité terrain, sans transformer ni supprimer les anciennes mesures.

La génération automatique au sein du backend est activée dans la configuration locale actuelle (`[fallback].fallback_generator = true`; mettre `false` pour la désactiver). Elle démarre après 30 secondes sans message MQTT et s’interrompt au retour d’un message Wokwi. L’endpoint `/health/mqtt` et la page « Sources et capteurs simulés » indiquent son état. La page affiche également l’âge du dernier message Wokwi, les causes possibles d’une interruption et les compteurs du jour par source (`WOKWI`, `GENERATOR`, `IMPORTED`, `SIMULATED`).

Vérification locale : migration `0004` appliquée, puis 5 minutes simulées générées pour M1–M4 (1 200 mesures). Les quatre étiquettes de vérité terrain étaient présentes; l’ingestion a créé les alertes et événements du pipeline. `scripts/voir_mesures.py` a confirmé les lignes et les colonnes ajoutées dans PostgreSQL. HiveMQ était inaccessible depuis le réseau lors du redémarrage; avec le secours activé, après 30 secondes `/health/mqtt` est passé à `fallback_active=true` et le compteur journalier `GENERATOR` a continué à augmenter.

## Mesures Wokwi enrichies

Le sketch `wokwi/direct_mqtt/sketch.ino` publie maintenant chaque seconde un objet contenant `machine`, `temperature`, `vibration`, `accel_x`, `accel_y`, `accel_z`, `current`, `cycle_time`, `pieces_per_min` et `running`. En régime normal, l’intensité est proche de 12 A, Z reste proche de 9,81 m/s², et le nombre de pièces/min est calculé à partir du cycle. À l’arrêt, la cadence est zéro et Z conserve la gravité. La panne par vibration allonge le cycle et augmente vibration, accélération dynamique et courant.

Exemple complet; les cinq nouveaux champs sont facultatifs pour accepter les sketches plus anciens :

```json
{"machine":"M1","temperature":65.3,"vibration":2.05,"accel_x":0.1,"accel_y":-0.2,"accel_z":9.8,"current":12.1,"cycle_time":30.1,"pieces_per_min":1.99,"running":true}
```

Les cinq champs ajoutés au protocole MQTT sont optionnels dans le validateur; les anciens messages et les messages partiels restent acceptés et gardent des valeurs nulles/absentes. Les trois axes bruts sont enregistrés dans le payload JSONB. `accel_amplitude` est calculée à l’ingestion lorsque les trois axes existent : `sqrt(accel_x² + accel_y² + (accel_z - 9.81)²)`. Sinon elle reste absente. Aucune migration n’est nécessaire pour ces mesures (JSONB); les colonnes `fault_label`/`fault_id` du générateur existent depuis la migration `0004`.

Dans `config/wokwi.toml`, les nouveaux seuils sont `current_high_a=16`, `current_low_a=1`, `accel_amplitude_high_m_s2=3`, `production_low_pieces_per_min=1.5` et `metric_confirm_samples=2`. Courant faible et production faible ne sont évalués que si `running=true`. Les valeurs manquantes ne font progresser ni la confirmation ni la fermeture d’une alerte. Les métriques ajoutées ont un EWMA par flux, stocké avec l’analyse; une alerte de seuil demande deux mesures consécutives, reste unique tant qu’elle est active et se ferme après trois mesures normales. Les confirmations existantes de température, vibration et arrêt restent inchangées. Aucun seuil de temps de cycle n’existait dans la configuration précédente; le graphique de cycle n’invente donc pas de limite.

| Métrique | Seuil d’alerte | Confirmation |
|---|---|---|
| Température | ≥ 85 °C, seuil existant | règle/EWMA préexistante |
| Vibration | > 6 mm/s, seuil existant | trois échantillons selon la configuration existante |
| Courant haut | > 16 A | 2 échantillons |
| Courant bas | < 1 A et machine en marche | 2 échantillons |
| Accélération dynamique | > 3 m/s² | 2 échantillons |
| Production basse | < 1,5 pièce/min et machine en marche | 2 échantillons |

La page des capteurs affiche six graphiques (température, vibration, accélération dynamique, courant, cycle et production) avec les filtres source/machine/fenêtre communs; les points qui dépassent leurs seuils sont rouges. Le tableau conserve les colonnes antérieures et ajoute les trois axes, l’amplitude, le courant et les pièces/min; les champs anciens absents apparaissent `N/A`. Les cartes machine affichent aussi courant et production.

Pour exporter le dataset PostgreSQL en CSV :

```powershell
.\.venv\Scripts\python.exe scripts/export_dataset.py
.\.venv\Scripts\python.exe scripts/export_dataset.py --output data/exports/equipe_ml.csv
```

L’export conserve les colonnes d’origine et les aliases demandés (`accel_x/y/z`, `accel_amplitude`, `current`, `pieces_per_min`). Les absences restent des cellules vides. Voir [dataset_info.md](../dataset_info.md) et [partage_donnees.md](partage_donnees.md).
