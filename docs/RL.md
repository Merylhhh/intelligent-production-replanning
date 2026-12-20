# Apprentissage par renforcement pour la replanification

**Décision à apprendre** — Lorsqu'un incident confirmé perturbe le planning, quelle stratégie faut-il essayer en premier pour livrer à temps et limiter les changements lors des prochains incidents ?

L'agent choisit **EDD, ATC ou CP-SAT**. Les solveurs construisent le planning. Le validateur contrôle les contraintes. Le planificateur accepte ou rejette la proposition. Cette séparation reprend les phases 4 à 7 du schéma du projet.

Consulter le [guide des trois modes, du test Wokwi et du réentraînement](RL-ASSISTED.md).
Les résultats ci-dessous décrivent les expériences historiques.

## Sélecteur tabulaire en observation

Le modèle `app/rl/policy.json` est lu avant le calcul d’une proposition liée à un événement.
Le choix manuel reste celui du solveur exécuté. L’API conserve les deux choix, la version,
la révision, le plan parent et les scores dans `configuration.rl`. Dans **Replanification
intelligente**, ouvrir **RL expérimental** après calcul. Pour un diagnostic en lecture seule,
utiliser `GET /api/events/{event_id}/recommendation` sur un événement en attente à jour.
Un refus ou une acceptation suit le circuit de validation habituel. Aucun apprentissage en ligne.

La première table couvre le premier incident et la seconde le suivant. Une journée dure
1 440 minutes depuis l’origine du planning. Le serveur compte les événements résolus du jour.
Au-delà de deux décisions, en cas de révisions cumulées, sans référence ou sans modèle valide,
il laisse le choix manuel. Une clé inconnue donne EDD comme repli expérimental.
Les trois méthodes restent proposées au planificateur même si le modèle préfère une autre option.

### Reproduire le modèle

Dans PowerShell à la racine du dépôt, utiliser Python 3.12 avec les dépendances du projet.
La première commande génère ou reprend les journées. La seconde réentraîne uniquement
à partir du dossier `days` complet, y compris sur le poste d’un coéquipier sans les CSV initiaux.

```powershell
.\.venv\Scripts\python.exe scripts/train_rl.py
.\.venv\Scripts\python.exe scripts/train_rl.py --from-days
```

Les résultats vont dans `outputs/rl/v1/`. Pour une nouvelle expérience, utiliser un nouveau
répertoire avec `--output outputs/rl/v2`, notamment après tout changement de simulation.
Les fichiers de sortie du répertoire choisi sont remplacés. Le modèle livré reste inchangé.
Après revue, le remplacement manuel de `app/rl/policy.json` déploie une version en observation.

- `days/manifest.json` contient les hypothèses de calibration et la taille des groupes.
  Les fichiers par graine conservent l’usine, les commandes, les deux événements, le planning
  de départ, les branches et les indicateurs de chaque action.
- `transitions.csv` contient 3 premières décisions et 9 suites par journée. Pour retrouver
  une trajectoire, joindre sur la graine et l’action précédente. Les branches partagent la
  même journée et restent ensemble dans un seul groupe.
- `sensors.csv` fournit des instantanés synthétiques à chaque incident pour les quatre presses.
  La branche initiale est commune, les trois suivantes dépendent du premier choix.
  Les accélérations sont en m/s². Un cycle vide signifie qu’aucune pièce n’a été terminée.
- `policy.json` contient les tables et les effectifs. `report.json` conserve les références
  fixes, la règle de durée (CP-SAT dès 60 minutes, EDD sinon), la validation et les tests.

### Données et limites

Ce premier entraînement utilise 44 lignes de replays Wokwi locaux pour la température
médiane en marche et une plage de variation de vitesse par presse. La demi-étendue
des cycles divisée par la médiane est bornée entre 1 et 5 %. Sans mesures, les valeurs
par défaut sont 60 °C et 2 %. Les huit commandes CSV guident les tailles, échéances et
priorités des six premiers lots. Les autres lots viennent de l’usine synthétique du projet.
Ces exemples ne permettent pas d’estimer la fréquence industrielle des pannes.

Les journées ont un premier arrêt de presse, puis une panne, un retard, un blocage de moule
ou une commande urgente. Les durées sont des hypothèses connues à la décision. Les mesures
brutes et les étiquettes de défaut restent hors des entrées de l’agent. Le score reprend
les formules du prototype ci-dessous. Le modèle détaillé ajoute le nombre d’opérations
touchées (0, 1 ou 2 et plus). La validation choisit entre les deux variantes avant le test.

### Résultats du modèle ipr-q1-9ddd73c2d0f4

1 000 journées d’apprentissage, 200 de validation et 200 de test avec des graines disjointes.
Les 40 journées difficiles du test augmentent les quantités de 25 % et allongent les
indisponibilités du second incident. Chaque planning final est vérifié par SimPy.
CP-SAT utilise un seul fil, une limite de 2 s et 0,08 unité de temps déterministe dans les
processus d’entraînement. Les temps excluent le démarrage de l’API et de ses sous-processus.
Le solveur interactif garde son budget habituel. Les résultats dépendent de la version
d’OR-Tools (9.15.6755 sur ce poste). Pour reproduire exactement les tables, utiliser les journées archivées.

| Stratégie | Score moyen | Retard pondéré | Stabilité | Livraison à temps |
|---|---:|---:|---:|---:|
| EDD | -166,70 | 117,39 | 73,27 % | 95,90 % |
| ATC | -171,01 | 122,84 | 59,33 % | 94,84 % |
| CP-SAT | -144,53 | 96,75 | 76,98 % | 96,95 % |
| Règle de durée | -149,18 | 100,69 | 74,94 % | 96,60 % |
| RL détaillé | -150,66 | 102,67 | 76,02 % | 96,79 % |

Le RL gagne face à CP-SAT sur 5 jours, fait égalité sur 179 et perd sur 16.
Le gain en validation ne se confirme pas en test. Garder le mode observation.
Le [Double DQN hors ligne](DQN.md) est désormais entraîné et comparé sur les mêmes
journées et sur 200 journées supplémentaires. Les deux modèles restent en observation.

## 1. Prototype historique à deux décisions

Depuis la racine du projet, avec les dépendances habituelles du MVP, lancer le banc d'essai local.

```powershell
.\.venv\Scripts\python.exe scripts/experiment_rl.py
```

Le fichier `outputs/rl/benchmark.json` contient les deux tables de valeurs apprises, les graines, les décisions et les KPI. Pour vérifier rapidement le parcours avec EDD et ATC, ajouter `--quick`. Le résultat est alors écrit dans `outputs/rl/quick.json`. Chaque exécution remplace le rapport du mode correspondant.

Ces essais se déroulent en mémoire. Ils n'utilisent ni PostgreSQL, ni le jeton Wokwi, ni le planning en service. Le tableau de bord de production conserve ses méthodes manuelles.

### Une journée simulée, deux décisions

1. Générer une usine synthétique avec `synthetic_factory(seed)`, puis un planning EDD commun aux stratégies.
2. À la minute 11, appliquer une panne de M2 de 1 ou 120 minutes. Ces durées représentent deux hypothèses connues au moment de la décision dans le simulateur.
3. Recalculer avec chaque méthode. La proposition valide devient la référence de sa branche de simulation. Les tâches terminées restent figées et les tâches en cours gardent leurs ressources.
4. À la minute 150, introduire un retard de M3, une indisponibilité de MO4, une commande urgente ou une panne de M4. Le premier choix conditionne les opérations déjà engagées à cet instant.
5. Essayer à nouveau les trois méthodes dans chaque branche. Exécuter chaque planning final dans SimPy, puis calculer ses KPI. L'expérience s'interrompt en cas de proposition inexploitable, de tâche inachevée ou de retard d'exécution par rapport au planning simulé.

Les neuf chemins par journée servent à apprendre et à comparer les méthodes hors ligne. En utilisation interactive, une recommandation doit pouvoir être produite **avant** de calculer les plannings candidats.

| Élément | Prototype |
|---|---|
| État observable | Étape, type d'événement, indisponibilité d'au moins 60 minutes, présence d'une commande prévue en retard sur la référence |
| Actions | EDD privilégie les échéances, ATC tient compte des priorités, des durées et de l'urgence, CP-SAT optimise sous contraintes avec un budget de deux secondes |
| Transition | `apply_event()` actualise le jumeau, `generate()` construit et contrôle la proposition, la branche avance jusqu'à l'événement suivant |
| Récompense | Pénaliser les changements à chaque décision et compter une seule fois les coûts de livraison en fin de journée |
| Apprentissage | Calcul tabulaire des valeurs Q en remontant de la deuxième décision vers la première, avec un facteur d'actualisation de 1 |
| Évaluation | Politique figée sur des graines distinctes. Même scénario pour chaque méthode fixe et pour l'agent. Repli EDD en cas d'état inconnu |

La formule utilise les conventions de `app/kpis/metrics.py`. Un score plus élevé est préférable.

```text
r1 = −10 × (1 − stabilité₁)
r2 = −retard_pondéré_final − 0,1 × makespan_final − 10 × (1 − stabilité₂)
score = r1 + r2

Q₂(état, action) = moyenne des r2 observés
Q₁(état, action) = moyenne de [r1 + max Q₂(état suivant, action suivante)]
```

Le temps de calcul est suivi séparément. Le score ne représente pas l'objectif interne de CP-SAT, qui pénalise aussi les déplacements et les réaffectations. Les états agrégés peuvent confondre deux situations différentes. Les résultats restent exploratoires.

### Premier résultat sur le projet

L'essai complet utilise 24 journées d'entraînement (graines 1000 à 1023) et 8 journées de test (1024 à 1031). Les lots changent entre les deux groupes. Les huit combinaisons d'incidents restent les mêmes. Chaque ligne donne la moyenne sur les huit journées de test.

| Politique | Retard pondéré | Fin du dernier lot (min) | Stabilité moyenne | Score | Calcul des deux plans (s) |
|---|---:|---:|---:|---:|---:|
| EDD | 202,13 | 405,13 | 68,23 % | −248,99 | 0,0023 |
| ATC | 256,88 | 415,00 | 58,33 % | −306,71 | 0,0021 |
| CP-SAT | 94,00 | 394,50 | 71,88 % | −139,08 | 1,5273 |
| Sélecteur RL | 94,00 | 392,75 | 71,88 % | −138,90 | 1,0431 |

L'agent a choisi CP-SAT 11 fois et EDD 5 fois, sans état inconnu. Il a obtenu le même score que CP-SAT seul sur sept journées et un meilleur score sur une journée. Les égalités entre actions sont départagées selon l'ordre EDD, ATC, CP-SAT. Le temps indiqué additionne les temps des solveurs choisis, démarrage du processus CP-SAT compris. Il exclut l'exploration des autres branches, SimPy, l'API et le rendu. Ces mesures dépendent de la machine.

**Décision proposée** — Conserver le choix manuel et évaluer la recommandation en parallèle. Les huit journées ne suffisent pas à démontrer un gain généralisable. Avant toute activation, vérifier notamment si une simple règle de durée obtient le même résultat.

## 2. Parcours recommandé dans l'application

| Phase | Point d'intégration | Comportement attendu |
|---|---|---|
| 1–3 · Acquisition et détection | Wokwi → MQTT → FastAPI → PostgreSQL, `app/monitoring/ewma.py` | Conserver les mesures et détecter un arrêt ou une dérive thermique. Une surchauffe seule demande un diagnostic. |
| 4 · Événement | `app/monitoring/policy.py`, `app/services/telemetry_service.py`, `event_service.py` | Vérifier l'état de la presse, l'impact et la durée estimée avant confirmation. Actualiser le jumeau une seule fois. |
| 5 · Sélection | Futur `app/rl/selector.py` appelé depuis `Workflow.propose()` | Lire la révision de l'événement et la référence antérieure. Recommander une méthode, garder le choix manuel, puis transmettre une méthode existante à `generate()`. |
| 6 · Validation | `app/validation/plans.py`, `app/kpis/metrics.py`, `app/simulation/factory.py` | Vérifier les ressources, le passé figé et les KPI. Si le résultat est inexploitable, essayer un repli validé ou signaler l'échec. |
| 7 · Décision | `dashboard/pages/planning.py`, `POST /api/events/{event_id}/replan`, `Workflow.decide()` | Afficher la méthode recommandée et celle retenue, comparer le Gantt et les KPI, puis laisser la décision finale au planificateur. |

### Point de vigilance sur le cas M2

Le test Wokwi a signalé un arrêt à la minute 11 puis une reprise à la minute 12. À la minute 11, le système ne connaît pas encore cette reprise. La politique actuelle propose **120 minutes** par défaut. La lecture suivante ne corrige pas automatiquement cette estimation.

Sur une copie en mémoire du planning EDD accepté de révision 3, les trois méthodes ont produit des plannings valides terminés dans SimPy. Pour une interruption d'une minute, EDD et CP-SAT ont obtenu zéro retard pondéré et 75 % de stabilité. Pour l'hypothèse de 120 minutes, le retard pondéré était de 45 pour les deux méthodes, avec 25 % de stabilité pour EDD et 66,7 % pour CP-SAT. Ce cas isolé illustre l'importance de la durée et reste distinct de l'entraînement synthétique.

En mode `REVIEW`, [l’examen de l’arrêt](SENSOR-PIPELINE.md#examiner-un-arrêt) utilise les signaux disponibles avant confirmation. L’API vérifie à nouveau les mesures et le planning à la création de l’événement. Le champ `stop_review` conserve l’estimation initiale, la reprise éventuelle et la durée retenue. Pour évaluer un agent qui décide à la minute 11, exclure de ses entrées toute observation arrivée à la minute 12.

## 3. Plan initial et pistes pour un environnement interactif

1. **Consolider les données.** Journaliser l'heure de décision, la révision, la durée estimée, la disponibilité des quatre presses, la charge restante, les échéances, les ordres prioritaires, les moules bloqués et les opérations figées. Garder les événements futurs hors des observations.
2. **Étendre le simulateur.** Isoler les fonctions de scénario, d'observation et de récompense dans `app/rl/`. Varier les dates, durées, lots et incidents successifs. Séparer entraînement, validation et test par journée complète et réserver aussi des situations inédites.
3. **Tester DQN si le modèle tabulaire atteint ses limites.** Créer un environnement [Gymnasium](https://gymnasium.farama.org/api/env/) où un pas correspond à un incident nécessitant une décision. Utiliser une observation numérique normalisée et trois actions discrètes. Vérifier le contrat avec [check_env](https://stable-baselines3.readthedocs.io/en/master/guide/custom_env.html), puis entraîner [DQN](https://stable-baselines3.readthedocs.io/en/master/modules/dqn.html) localement avec des dépendances séparées. SimPy exécute les scénarios, Gymnasium fournit l'interface d'apprentissage.
4. **Comparer avant activation.** Sur les mêmes incidents, comparer l'agent à EDD, ATC, CP-SAT et à une règle simple selon la durée. Mesurer retard pondéré, stabilité, livraison à temps, durée de calcul au 95e centile, échecs, contradictions et replis. Exiger zéro proposition invalide appliquée et un avantage reproductible sur la meilleure stratégie fixe selon le budget de calcul retenu.
5. **Commencer en observation.** Afficher une recommandation facultative sans exploration en exploitation. Conserver dans la configuration de la version le modèle, les entrées disponibles, la méthode recommandée, la méthode réellement utilisée et tout repli. Contrôler la révision à l'acceptation. Un modèle absent ou incompatible laisse le parcours manuel disponible.

Le réentraînement reste hors ligne. Une décision humaine de refus est une information à analyser avec son motif. Elle ne constitue pas à elle seule une mesure de la qualité du planning.
