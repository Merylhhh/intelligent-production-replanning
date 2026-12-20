# Double DQN pour la replanification

Après un événement, ouvrir **Replanification intelligente**, calculer une proposition,
puis développer **RL expérimental**. Le [mode](RL-ASSISTED.md) détermine qui choisit la méthode.
Le planificateur conserve la validation finale. Les scores Q indiquent un rendement estimé pour chaque méthode. Ils ne sont
ni des probabilités de succès ni des KPI mesurés sur la proposition.

FastAPI joint le résultat à `configuration.rl.dqn` et à la réponse de
`GET /api/events/{event_id}/recommendation` (champ `dqn`). Les versions antérieures
restent consultables. Le DQN s’abstient en l’absence de référence exploitable, pour
les incidents cumulés sans nouvelle référence, une première décision autre qu’une panne
machine, une troisième décision, une configuration différente de M1 à M4 ou un modèle
manquant ou incompatible. Les décisions humaines et les contrôles de validité sont inchangés.

## Expérience

La politique tabulaire FQI et le DQN choisissent entre EDD, ATC et CP-SAT. La référence
CP-SAT exécute CP-SAT aux deux étapes. Chaque politique suit ses propres branches du
même arbre de simulations SimPy vérifiées. Le score cumule le coût des changements aux
deux étapes et les pénalités finales de retard pondéré et de durée, comme dans [RL.md](RL.md).
La limite CP-SAT du banc est de 2 secondes et 0,08 unité de temps déterministe.
Les temps exportés mesurent les solveurs des branches retenues, hors inférence et API.

Le DQN exploite 16 entrées disponibles avant la décision. Elles codent l’étape, quatre
types d’événements, la durée estimée, la minute, les effectifs en retard, en attente et en
cours, le nombre d’opérations touchées, la priorité urgente et la charge des quatre presses.
Le FQI utilise une clé plus compacte. La comparaison porte donc sur les stratégies complètes.
Les capteurs bruts, les KPI futurs et les étiquettes de défaut restent hors des entrées.

L’entraînement PyTorch utilise exclusivement les 1 000 journées d’apprentissage
(12 000 transitions). Les 200 journées de validation servent à choisir le modèle.
La normalisation est calculée sur les états d’apprentissage. Deux couches de 64 neurones
ReLU alimentent deux sorties, valeur de l’état et avantages des actions centrés.
Le réseau principal choisit la prochaine action et le réseau cible évalue cette action.
La dernière étape ne reçoit aucune valeur future. Le facteur d’actualisation vaut 1.

Chaque mise à jour échantillonne 32 journées avec remise et conserve les trois actions
de chaque état. La couverture complète permet de travailler hors ligne, sans explorer
dans l’usine. Les récompenses sont divisées par 100 pour la perte de Huber puis les
scores sont remis à l’échelle pour l’affichage. AdamW utilise un taux de 0,001 et un
écrêtage de la norme des gradients à 5. Toutes les 100 mises à jour, le réseau cible est
synchronisé et la politique évaluée sur validation. Sur trois graines (11, 42, 97)
et 3 000 mises à jour chacune, la graine 11 à l’étape 1 000 obtient le meilleur score
de validation (-114,80). Le modèle figé est dqn-d8b81b46cad0.

## Comparaison sur des journées synthétiques

| Journées | Politique | Score moyen | Retard pondéré | Fin (min) | Stabilité | À temps |
|---|---|---:|---:|---:|---:|---:|
| 200 initiales | DQN | -138,03 | 89,27 | 429,52 | 70,94 % | 96,87 % |
| 200 initiales | FQI | -150,66 | 102,67 | 432,02 | 76,02 % | 96,79 % |
| 200 initiales | CP-SAT | -144,53 | 96,75 | 431,71 | 76,98 % | 96,95 % |
| 200 nouvelles | DQN | -146,37 | 98,17 | 424,19 | 71,10 % | 96,88 % |
| 200 nouvelles | FQI | -148,08 | 101,17 | 423,10 | 76,98 % | 96,85 % |
| 200 nouvelles | CP-SAT | -150,96 | 103,99 | 424,72 | 77,48 % | 97,10 % |

Les nouvelles graines 400000 à 400199 utilisent le même simulateur, après sélection
du modèle. Chaque groupe contient 40 journées difficiles. Les 40 lignes de scénario
difficile du groupe initial sont un sous-ensemble de celui-ci.
Sur les nouvelles journées, le DQN choisit 167 fois EDD, 57 fois ATC et 176 fois CP-SAT.
Il gagne sur 35 journées face à CP-SAT, fait égalité sur 96 et perd sur 69. Quelques gains
importants compensent les pertes plus fréquentes.

Les intervalles à 95 % des écarts de score moyen sont estimés par 10 000 rééchantillonnages
de journées appariées. Sur les nouvelles journées, DQN moins FQI donne +1,71
[-12,92 à +16,27] et DQN moins CP-SAT donne +4,59 [-8,10 à +19,28].
Les deux intervalles incluent zéro et la stabilité diminue. Conserver les deux agents
en observation. Il reste à évaluer d’autres familles de scénarios et des historiques industriels.

## Reproduire sous Windows

Le backend utilise NumPy et les poids JSON, sans PyTorch. Pour entraîner, utiliser le
dépôt avec ses dépendances habituelles et les journées archivées dans outputs/rl/v1/days.
Si elles manquent, lancer scripts/train_rl.py. De nouvelles données de calibration ou
une version différente du solveur peuvent modifier les résultats.

```powershell
.\.venv\Scripts\python.exe -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.6.0+cpu
.\.venv\Scripts\python.exe scripts/train_dqn.py
```

Le répertoire outputs/rl/dqn contient dqn.json, comparison.csv, report.json
et fresh.json (transitions supplémentaires). Utiliser --out pour changer de destination
ou --fresh 0 pour rejouer uniquement les journées archivées. L’entraînement laisse
app/rl/policy.json et app/rl/dqn.json intacts. Un changement de modèle en service
nécessite une revue du rapport et le remplacement explicite du fichier DQN.
