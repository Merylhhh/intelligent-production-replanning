# Replanification assistée

## Décider après un incident confirmé

Dans **Replanification intelligente**, sélectionner un événement à jour. Le réglage s'applique à cette proposition via `POST /api/events/{id}/replan`.

| Mode | Champ mode | Qui choisit EDD, ATC ou CP-SAT ? |
|---|---|---|
| Observation (défaut) | OBSERVATION | Le planificateur voit les scores avant de choisir. |
| Manuel | MANUAL | Le planificateur choisit sans inférence. |
| Assisté par Double DQN | ASSISTED | Le serveur compare le choix du DQN à CP-SAT sous verrou et propose le meilleur résultat valide. |

Le DQN traite jusqu’à quatre incidents par journée de 1 440 minutes à partir de l’origine du planning. Le rang correspond au nombre d’incidents résolus dans la journée plus un. Les modèles historiques couvrent les rangs 1 et 2, avec une panne machine attendue au premier rang. Trois modèles distincts couvrent les rangs 3 et 4. Le cinquième incident entraîne un repli sur CP-SAT. Il peut s’abstenir si le modèle manque, si le planning de référence est absent ou si plusieurs incidents se cumulent. En assistance, CP-SAT prend le relais en cas d’abstention ou de résultat heuristique invalide. Un échec de CP-SAT reste un échec visible. Les poids et le budget s'appliquent à CP-SAT. PPO et FQI restent consultatifs.

Les scores Q estiment un rendement sur deux décisions. Ils ne garantissent ni le délai ni la stabilité du nouveau planning. Vérifier les KPI, le Gantt et les opérations figées. L'acceptation reste manuelle avec nouvelle validation des contraintes et de la révision. La source de vérité est la méthode enregistrée dans la version.

## Comparaison automatique

Le serveur calcule une seule fois chaque méthode distincte, sur le même parent et la même révision. Il écarte les plannings invalides et maximise `−retard pondéré − 0,1 × makespan − 10 × (1 − stabilité)`. Les égalités sont départagées par le taux de livraison à temps, la stabilité puis la préférence du DQN. Ce score immédiat est distinct des valeurs Q. Les poids du solveur ne le modifient pas. Si aucun candidat ne passe la validation, aucune application n’est possible. Consulter `configuration.rl.comparison` pour les tentatives, les temps et les KPI.

## Estimer une reprise

Dans l’examen d’un arrêt, la première reprise observée prime. Sinon le système examine les 20 derniers arrêts capteur enregistrés comme événements sur la même machine et la même source. Il ne conserve que les reprises antérieures à l’incident et les durées au moins égales à la durée déjà observée. Avec trois exemples ou plus, il propose la médiane supérieure. Sinon il utilise la durée configurée, au moins égale à la durée observée. Le planificateur peut la corriger dans les bornes affichées. Une nouvelle mesure peut invalider la confirmation. Un intervalle entre signaux ne constitue pas une mesure exacte du temps de réparation.

## Entraîner et comparer les décisions 3 et 4

Après installation des dépendances d’entraînement DQN et PPO, lancer depuis la racine du dépôt.

```powershell
.\.venv\Scripts\python.exe -m scripts.train_multi
.\.venv\Scripts\python.exe -m scripts.benchmark_multi
```

Les nouveaux fichiers restent dans `outputs/rl/multi`. Aucun modèle servi ne change automatiquement. Les versions évaluées, leur calibration et la synthèse sont dans [app/rl/multi](../app/rl/multi). Pour évaluer une nouvelle version, conserver les deux premiers modèles de décision et comparer les identifiants avant toute promotion manuelle.

Les deux premiers événements sont simulés sur neuf combinaisons de méthodes. Chaque journée d’apprentissage reçoit un préfixe, puis les neuf suites possibles sont évaluées. Les trois agents utilisent 600 journées (graines 700000 à 700599) et 150 journées de validation (800000 à 800149). Les 200 tests appariés (900000 à 900199) incluent 40 cas difficiles. Chaque stratégie construit son propre parcours, avec les mêmes événements externes. CP-SAT utilise un budget déterministe de 0,08 et une limite de deux secondes. Chaque planning est validé et SimPy rejoue chaque résultat final.

Le score journalier utilise le retard et le makespan finaux et pénalise l’instabilité aux quatre étapes. L’hybride obtient −518,23 contre −535,59 pour CP-SAT seul et −517,33 pour l’ancienne séquence DQN puis CP-SAT. L’écart à cette dernière est incertain (IC bootstrap apparié à 95 % de −32,59 à +28,53). Les durées sont imposées par le scénario. Cette comparaison ne mesure pas la précision de l’estimation de reprise.

## Reproduire le cas M2

Depuis la racine sous PowerShell, avec la base de test PostgreSQL configurée, exécuter la capture archivée et le test synthétique. Les transactions de test sont annulées à la fin.

```powershell
.\.venv\Scripts\python.exe scripts/run_tests.py -q -s tests/test_wokwi_rl_replay.py tests/test_stop_review.py
```

Le CSV de test contient douze mesures importées aux minutes 10, 11 et 12. L'arrêt de M2 apparaît à la minute 11. Les 120 minutes correspondent à une estimation lors de la confirmation. Le test compare deux propositions sur le même parent et la même révision avant de transmettre la reprise de la minute 12. Il rejette les propositions. Le rejet ne retire pas l'événement déjà confirmé du jumeau. Un second test synthétique couvre l'acceptation, SimPy et le bilan.

Pour le parcours en direct, utiliser une API locale dédiée avec usine synthétique vierge initialisée, PostgreSQL migré et prérequis Wokwi installés. Le jeton local doit avoir du quota CI. Adapter le port si nécessaire.

```powershell
.\.venv\Scripts\python.exe scripts/validate_rl_wokwi.py 8000
```

Le script demande l'acceptation d'EDD puis lance 11 minutes sur quatre presses en mode REVIEW. Il attend les 44 mesures et demande la confirmation de l'arrêt avant de calculer les deux propositions. Examiner le résultat dans le tableau de bord avant de répondre. Entrée diffère la décision finale. Le scénario en direct s'arrête à la minute 11. Les versions restent dans cette base. Ne jamais effacer une base existante pour recommencer.

## Suivi et apprentissage hors ligne

Dans **Historique → Suivi RL**, consulter les choix, versions, replis et retards. Une fois toutes les commandes terminées, saisir leur minute de fin depuis l'origine du planning pour la référence appliquée à jour. Le bilan est unique. L'API `POST /api/schedules/{id}/outcome` reçoit `source` et `completion_minutes` indexé par identifiant de commande. Le serveur recalcule retard pondéré, makespan et taux à l'heure. Les mesures Wokwi seules ne certifient pas la fin d'une commande. Les résultats SimPy portent la source SIMULATION. Les résultats de production demandent des fins constatées et une usine non synthétique.

Installer les [prérequis DQN](DQN.md) et préparer les journées de `outputs/rl/v1/days` via `scripts/train_rl.py`. Choisir une seule des deux commandes suivantes.

```powershell
.\.venv\Scripts\python.exe scripts/refresh_dqn.py --source SIMULATION
.\.venv\Scripts\python.exe scripts/refresh_dqn.py --source SIMULATION --weekly
```

La seconde commande tourne au premier plan, immédiatement puis tous les sept jours, jusqu'à Ctrl+C. Relancer après redémarrage. Les sources SIMULATION et PRODUCTION restent séparées. Sans nouveau bilan exploitable, le modèle demeure inchangé.

Le programme renforce les scénarios d'entraînement ressemblant aux incidents acceptés et clôturés (type, durée, impact). Un retard supérieur aux prévisions augmente le poids du cas. Le supplément est plafonné à 25 %. Les récompenses restent issues des branches simulées car on ne connaît pas le résultat industriel des choix non exécutés. Cette adaptation indirecte ne prouve aucun gain en usine.

Chaque candidat passe sur 200 journées appariées dont 40 difficiles, avec des graines renouvelées chaque semaine. Lire `outputs/rl/refresh/SIMULATION/report.json`. La borne inférieure de l'intervalle bootstrap à 95 % du gain doit être positive, sans dégradation du retard, de la stabilité, du taux à l'heure ni du score moyen difficile, sans repli. Ces contrôles concernent la simulation. Après revue humaine, utiliser uniquement pour un candidat éligible la commande suivante en remplaçant VERSION par le champ version du rapport.

```powershell
.\.venv\Scripts\python.exe scripts/refresh_dqn.py --source SIMULATION --approve VERSION
```

La commande vérifie les empreintes du candidat et du modèle actif, conserve la version précédente dans previous.json puis remplace le fichier local. Pour revenir en arrière, restaurer cette sauvegarde dans app/rl/dqn.json. La publication Git reste distincte.

### Résultats de contrôle

Sur la capture de M2, Double DQN a choisi ATC. Le retard pondéré prévu était de 46 contre 44 pour CP-SAT. La stabilité était de 25 % contre 66,7 %. Un seul incident ne permet pas de classer les stratégies. La reprise de M2 à la minute 12 justifie de revoir la durée estimée. Le test en ligne a atteint la limite mensuelle gratuite de Wokwi CI avant la première mesure.

Un essai séparé de réentraînement avec un bilan SimPy a ajouté une journée au jeu d'entraînement. Sur 200 nouvelles journées à partir de la graine 22142000, le score moyen a progressé de −170,52 à −158,16. L'intervalle à 95 % du gain couvre zéro [−8,66 à +33,08] et la stabilité a baissé de 69,42 % à 68,88 %. Le contrôle a écarté le candidat. Cet essai vérifie la chaîne technique avec un seul bilan synthétique.

## Expérience sur les entrées capteurs

```powershell
.\.venv\Scripts\python.exe scripts/benchmark_context.py
```

Le candidat utilise 25 entrées. Aux 16 existantes s'ajoutent les variations de température et de vibration, le courant, le cycle et son indicateur de disponibilité, les quantités restantes estimées, la minute prévue de reprise, le nombre de moules disponibles et le taux d'arrêts antérieurs. Les deux minutes précédant chaque incident sont reconstruites avec le simulateur de capteurs. Les 1 000 journées d'entraînement et les 200 de validation sont distinctes des 200 journées de test historiques.

Le [résultat apparié](dqn-context-results.json) donne −158,79 contre −138,03 pour le modèle actif. Écart de −20,75 points, intervalle à 95 % de −36,33 à −7,11. Le modèle enrichi reste hors ligne. Ce résultat concerne ces scénarios synthétiques et ne permet pas d'isoler l'effet individuel de chaque capteur.
