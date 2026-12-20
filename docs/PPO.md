# PPO pour la replanification

Le [rapport de comparaison](../output/pdf/benchmark-ppo-replanification.pdf) présente les
résultats sur 500 journées inédites. Double DQN obtient le meilleur score moyen, PPO arrive
deuxième et CP-SAT offre la meilleure stabilité. Les intervalles de confiance des différences
entre ces trois stratégies incluent zéro. Le choix du planificateur reste prioritaire.

## Entraînement et évaluation

PPO (Proximal Policy Optimization) réutilise les 16 entrées du [DQN](DQN.md) et le
[score à deux décisions](RL.md). Chaque journée du simulateur contient toutes les
transitions possibles. À chaque mise à jour, la politique courante échantillonne ses propres
actions. La seconde observation dépend de la première action. Seuls les rendements des
trajectoires tirées servent aux gradients. Les paramètres de normalisation sont estimés
sur les états du groupe d’apprentissage. Les données de validation et de test sont séparées.

- L’acteur et le critique possèdent chacun deux couches de 64 unités tanh. L’acteur donne
  une distribution catégorielle et le critique estime le rendement attendu.
- 512 journées par mise à jour, 250 mises à jour par graine, quatre passages de mini-lots
  de 256 transitions. Les avantages sont centrés et réduits. Les rendements complets
  équivalent à gamma et lambda de 1, avec des récompenses divisées par 100.
- PPO-Clip à 0,2, entropie à 0,01, poids de la perte de valeur à 0,5, Adam à 0,0005 et
  norme maximale de gradient à 0,5. L’évaluation déterministe a lieu toutes les dix mises à jour.
- 1 000 journées d’apprentissage et 200 de validation. Sur les graines 11, 42 et 97, la
  meilleure politique de validation est la graine 42 à la mise à jour 120. Le réseau est
  figé avant la comparaison. L’acteur exporté est vérifié contre PyTorch.
- Les journées 300000 à 300199 sont celles de l’ancien benchmark. Le groupe principal,
  500000 à 500499, inclut 100 journées difficiles. La règle de durée utilise CP-SAT dès
  60 minutes et EDD sinon. Chaque comparaison réutilise les mêmes arbres de production.
  Les durées de calcul excluent le chargement des modèles et l’inférence. Les intervalles
  de confiance sont descriptifs, sans correction pour comparaisons multiples.

## Reproduction

Utiliser PowerShell à la racine du projet avec Python 3.12 et les dépendances habituelles.
Restaurer les journées originales dans outputs/rl/v1/days ou les générer avec
scripts/train_rl.py. Les nouveaux scénarios peuvent différer si la calibration change.
Utiliser les modèles FQI et DQN du dépôt. L’expérience initiale utilisait OR-Tools 9.15.6755.

```powershell
.\.venv\Scripts\python.exe -m pip install --index-url https://download.pytorch.org/whl/cpu torch==2.6.0+cpu
.\.venv\Scripts\python.exe scripts/train_ppo.py
```

Le programme écrit dans outputs/rl/ppo. L’option --out change la destination. Les fichiers
report.json et comparison.csv présentent les résultats. fresh.json conserve les transitions
des nouvelles journées. ppo.json contient uniquement les paramètres nécessaires à l’inférence.
Le PDF est un rapport figé de cette expérience.

## Application

Le serveur utilise NumPy et app/rl/ppo.json. Aucun entraînement ne se lance au démarrage.
GET /api/events/{event_id}/recommendation renvoie le champ ppo. Après calcul, ouvrir
**Replanification intelligente** puis **RL expérimental**. Les probabilités expriment la
préférence de l’acteur pour les trois méthodes. Elles ne mesurent pas les chances de succès.
La méthode la plus probable est affichée sans exploration. En dehors du périmètre entraîné
ou si le fichier manque, le modèle peut s’abstenir. PPO reste consultatif. En mode assisté, Double DQN choisit la méthode
et le planificateur garde la décision finale.
