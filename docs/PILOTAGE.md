# Pilotage automatique de la production

## Démarrage sous Windows

Depuis la racine du dépôt, utiliser la base PostgreSQL migrée, le fichier .env local et l’environnement Python du projet. Pour une démo de replanification, partir d’un planning déjà accepté. Sans parent appliqué, le système peut proposer un premier plan, mais il ne dispose pas du contexte nécessaire pour consulter le DQN.

```powershell
.\.venv\Scripts\python.exe scripts/start_wokwi.py --direct
```

La commande vérifie PostgreSQL, lance ou réutilise FastAPI, ouvre Streamlit sur Pilotage automatique, compile le sketch avec PlatformIO et lance Wokwi CLI. Le chemin et le port affichés dans le terminal font foi. Utiliser une seule API par usine. Si une ancienne instance est déjà active, la redémarrer après mise à jour du code et du fichier TOML. Le lanceur initial sans option reste destiné au rejeu dépendant du planning.

| Élément | Emplacement |
|---|---|
| Jeton CI | Variable WOKWI_CLI_TOKEN du processus ou .env local, jamais dans Git |
| Programme source | wokwi/direct_mqtt/sketch.ino |
| Circuit et dépendances | diagram.json, libraries.txt et platformio.ini dans ce même dossier |
| Binaire CLI Windows | outputs/wokwi-tools/wokwi-cli.exe |
| Projet de compilation régénéré | outputs/wokwi-four-machines |
| MQTT, seuils et machines | config/wokwi.toml |
| Journaux de démarrage | outputs/wokwi-launch |

La session CLI est limitée à 280 secondes de simulation par défaut. Les services locaux continuent à écouter après sa fin. Le quota du compte Wokwi et la disponibilité du réseau conditionnent le direct. Ouvrir [le projet Wokwi de Mounim](https://wokwi.com/projects/484142318600393729) dans une fenêtre visible séparée. Un navigateur peut suspendre une simulation masquée. Pour utiliser le projet web avec le même programme, lancer la commande suivante puis démarrer uniquement cet ESP32 dans Wokwi.

```powershell
.\.venv\Scripts\python.exe scripts/start_wokwi.py --listen-only
```

Le programme fourni par l’utilisateur simule les mesures de quatre presses dans un ESP32. Il publie chaque seconde sur broker.hivemq.com, port 1883, filtre ipr-mounim-7391/machines/+/metrics. Le nom de la presse dans le JSON doit correspondre au segment du sujet. L’ancien préfixe peut être restauré en modifiant conjointement BASE dans le sketch et topic dans la configuration, puis en redémarrant l’API. Le générateur de secours reste disponible sur option explicite. Il est désactivé par défaut.

Ce broker public sans authentification convient aux données synthétiques de démonstration. Des tiers peuvent publier sur ce canal. Pour un atelier réel, isoler et authentifier le broker avant toute connexion. Le mode QoS 0 ne garantit pas la livraison. Paho se reconnecte avec temporisation. L’API ignore les messages conservés et les doublons signalés par MQTT. Une coupure de plus de cinq secondes grise les dernières valeurs sans inventer de mesure ni déclarer de panne.

## Essai fonctionnel

1. Vérifier la présence de la référence dans Pilotage automatique. Si l’usine est vierge, créer puis accepter une référence dans Planning de production et Validation et KPI pour tester les décisions sur un parent.
2. Observer M1 à M4. Le mode automatique du sketch alterne 5 à 10 secondes normales et 8 à 15 secondes de défaut. Dans 30 % des épisodes, une seconde machine est concernée. Chaque défaut aléatoire ne provoque donc pas nécessairement un arrêt.
3. Pour un essai déterministe dans le moniteur série, envoyer n, puis t2 pour une dérive. Vérifier WARNING, sans indisponibilité. Envoyer n et attendre la clôture. Envoyer s2 pour un arrêt. La commande v3 simule une vibration. La commande a réactive le mode automatique.
4. Après trois signaux d’arrêt consécutifs, vérifier DOWN et le calcul automatique. Le plan affiché indique la méthode, le retard, la stabilité, les affectations et les dates. L’encart de comparaison montre les scores, sans sélecteur d’algorithme.
5. Rejeter avec un commentaire. Vérifier que la référence reste identique et que l’alternative change au moins une affectation ou un horaire. Accepter la nouvelle proposition. Vérifier la référence et la trace dans Historique. Rétablir n pour observer la récupération du signal.

Les secondes de télémétrie et les minutes du planning sont distinctes. Le direct utilise la minute courante du jumeau. Un retour de signal clôt l’alerte et n’annule pas rétroactivement le bloc de planning confirmé. Un arrêt entièrement couvert ne crée pas de deuxième indisponibilité. Un ancien bloc de précaution plus court ne masque pas une panne plus longue. Le travailleur réexamine aussi ces alertes actives au redémarrage. Pour les tests à la minute 11 sur captures, conserver le parcours de rejeu séparé.

## Diagnostic et exploitation

Les seuils Wokwi sont configurés dans le TOML. Température à partir de 85 °C ou dérive EWMA ascendante, vibration supérieure à 6 mm/s et arrêt utilisent trois confirmations. Courant supérieur à 16 A, courant inférieur à 1 A en marche, amplitude supérieure à 3 m/s² et production inférieure à 1,5 pièce/min en marche utilisent deux confirmations. Trois retours normaux clôturent l’épisode. Une alerte numérique seule laisse le planning inchangé. Seul un arrêt Wokwi confirmé déclenche ce circuit. Le diagnostic reste une hypothèse du simulateur.

La durée de l’arrêt vient de la politique existante, 120 minutes par défaut, avec estimation historique si les durées observées sont comparables. Les événements et mesures sont enregistrés dans la même transaction PostgreSQL. Le champ analysis.automation de l’événement porte la file durable. Le travailleur FastAPI réserve une révision sous verrou, libère le verrou pendant les calculs et revérifie le jeton de réservation, le parent et la révision avant publication. Une réservation interrompue peut être reprise après 120 secondes. Un incident plus récent rend le résultat précédent inapplicable. Les indisponibilités simultanées sont toutes conservées dans le jumeau.

Le mode assisté manuel reste disponible séparément. En pilotage automatique, le Double DQN propose la première méthode et départage les égalités. Les trois actions apprises restent EDD, ATC et CP-SAT. Le GA est un quatrième candidat indépendant. Son chromosome ordonne les opérations. Le décodeur respecte les précédences et recherche les premiers créneaux compatibles. Sélection élitiste, croisement par préfixe et mutation par permutation explorent jusqu’à six générations de dix individus, avec une limite de deux secondes. CP-SAT reçoit également deux secondes de recherche. EWMA reste exclusivement un détecteur.

Chaque plan passe par validate_plan. Le score est maximisé sur les propositions admissibles.

```text
score = -retard_pondéré - 0,1 × fin - 10 × (1 - stabilité)
        - 0,25 × retard_total - 0,2 × exposition
        + 10 × fraction_à_temps + 2 × utilisation_moyenne_hors_panne
```

L’exposition additionne, pour chaque commande, les minutes de retard supplémentaires qu’ajouterait un décalage de cinq minutes de sa fin. Il s’agit d’une mesure de sensibilité. Les coefficients du comparateur sont des choix de démonstration. Les scores de cette comparaison diffèrent du rendement appris. Une recherche bornée ne démontre pas l’optimalité globale.

Le rejet enregistre le commentaire via la validation existante. L’empreinte triée utilise opération, presse, moule, début et fin. Changer simplement le solveur ne rend pas une proposition différente. Le moteur recommence sur la même révision avec une nouvelle graine génétique. Il s’arrête si aucun autre candidat n’est trouvé, après 12 propositions, ou après trois erreurs internes répétées. Le planning appliqué reste inchangé. Consulter les contraintes si la recherche est épuisée. L’acceptation revalide les contraintes avant application.

## Modèle, suivi et tests

Le modèle du pilotage ajoute aux 16 entrées existantes quatre indicateurs d’indisponibilité, la capacité disponible, la somme des priorités, la marge minimale, le travail restant, les dépendances ouvertes, les couples opération-presse admissibles, les moules disponibles et la priorité affectée. Les temps et les contraintes détaillées restent contrôlés par les solveurs. Les poids hors ligne sont dans app/rl/workshop.json. Les avis historiques restent consultables dans configuration.rl.baseline_dqn. Le mode assisté historique garde sa limite de quatre incidents. En pilotage automatique, les arrêts suivants utilisent le DQN enrichi sur des paires glissantes, hors du périmètre évalué. Le champ rolling le signale. Sans poids disponibles, la comparaison reste possible sans avis appris.

```powershell
.\.venv\Scripts\python.exe -m scripts.train_workshop
.\.venv\Scripts\python.exe scripts/run_tests.py -q tests/test_automation.py
.\.venv\Scripts\python.exe scripts/run_tests.py -q
```

L’entraînement PyTorch utilise 1 000 fenêtres synthétiques, 200 de validation et 200 de test, avec graines distinctes. Il écrit dans outputs/rl/workshop. Les résultats de référence dans [workshop-results.json](workshop-results.json) comparent le DQN enrichi aux deux modèles initiaux sur 100 cas par fenêtre. Gains moyens de 2,37 puis 2,88 points. Les deux intervalles à 95 % incluent zéro. Ces chiffres concernent les agents seuls et ne prouvent pas un gain industriel du comparateur automatique.

GET /api/automation/live fournit les diagnostics. GET /api/automation restitue la proposition courante et les 25 dernières versions automatiques. POST /api/schedules/{id}/accept ou /reject conserve le contrat existant. GET /health/mqtt expose la connexion, les compteurs et la dernière erreur. Les tests PostgreSQL nécessitent une base distincte dont le nom se termine par _test.
