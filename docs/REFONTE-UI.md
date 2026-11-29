# Refonte UI/UX — 12 novembre 2026

> État de la refonte initiale. La douzième page Sources et capteurs simulés et les
> vérifications complètes plus récentes sont décrites dans [SENSOR-PIPELINE.md](SENSOR-PIPELINE.md).

## Périmètre

Refonte du frontend Streamlit/Plotly, sans migration, modification des modèles,
écriture directe dans PostgreSQL, changement de règles de production ou de contrat API.
Le thème reste clair. Les couleurs sont centralisées : bleu marine pour la structure,
bleu pour les actions, vert pour la disponibilité, orange pour l’attention, rouge pour
les pannes. La typographie utilise les polices système ; aucun CDN n’est nécessaire.

## Organisation

| Fichier | Responsabilité |
|---|---|
| `dashboard/app.py` | Navigation en trois groupes et logo natif Streamlit |
| `.streamlit/config.toml` | Thème clair et barre d’outils minimale |
| `dashboard/components/design.py` | Couleurs, cartes, en-têtes, statuts et confirmations |
| `dashboard/components/presentation.py` | Tables françaises, recherche, statuts, différences et segments du Gantt |
| `dashboard/components/charts.py` | Gantt Plotly et graphiques cohérents |
| `dashboard/assets/brand.svg`, `mark.svg` | Identité vectorielle locale, sans image externe |
| `dashboard/pages/overview.py` | KPI, référence appliquée, machines, ordres, évolution et derniers événements |
| `dashboard/pages/resources.py` | Machines, moules, ordres, produits, ajout et import CSV |
| `dashboard/pages/planning.py` | Calcul, replanification, comparaison, décision et simulation |
| `dashboard/pages/monitoring.py` | Alertes, seuils, déclaration des quatre types d’événement et journal |
| `dashboard/pages/history.py` | Versions, décisions, événements, historique machine et exports |
| `dashboard/pages/settings.py` | Préférences de session et diagnostic de connexion |
| `tests/test_dashboard.py` | Rendu des pages et câblage des interactions |

L’ancien `dashboard/pages/screens.py` est conservé. Ses fonctionnalités sont reprises
dans les nouvelles vues et ses composants Gantt/KPI restent compatibles.

## Navigation et parcours

1. **Tableau de bord** : six indicateurs, planning appliqué, répartition des ordres,
   état des machines, historique des performances et événements récents.
2. **Machines** : recherche, filtre d’état, activité, utilisation, arrêts et calendriers.
3. **Moules** : disponibilité, produits/machines compatibles et affectations.
4. **Ordres de production** : recherche, statut, priorité, ajout, import et catalogue produits.
5. **Planning de production** : calcul, versions, KPI, Gantt et détail des opérations.
6. **Surveillance et événements** : surveillance, alertes et déclaration d’événements.
7. **Replanification intelligente** : problème, opérations touchées, calcul, A/B et décision.
8. **Comparaison des algorithmes** : EDD, ATC et CP-SAT sélectionnables, résultats conservés
   dans la session et contrôle d’un périmètre de révision/référence identique.
9. **Validation et KPI** : acceptation/rejet, commentaire, différences et simulation SimPy.
10. **Historique** : versions, décisions, événements et téléchargements CSV.
11. **Paramètres** : méthode, budget, poids et seuils préremplis pour la session.

Le chemin recommandé est : générer → examiner → accepter → déclarer une perturbation
→ replanifier → comparer → accepter ou rejeter. Les changements de planning restent
des décisions serveur, jamais une simple substitution dans la session du navigateur.

## Exactitude des données et limites explicites

- Les pages de production lisent exclusivement les réponses de l’API existante.
  Aucun chiffre fictif, courbe historique artificielle ou planning décoratif n’est injecté.
- Sans planning appliqué, les KPI de planning sont indisponibles et un état vide explique
  l’étape suivante. L’origine synthétique est affichée si le backend la déclare.
- L’utilisation moyenne est une moyenne de présentation des taux par machine renvoyés
  par le backend. Les KPI métier d’une version ne sont pas recalculés ou remplacés.
- Le Gantt découpe les plages de travail en configuration, production et pauses à partir
  des horaires, durées et interruptions du planning. Le setup peut traverser une pause.
  Les états terminé/en cours/planifié utilisent l’horloge simulée, pas l’heure Windows.
- Les indisponibilités machine connues sont superposées au Gantt. Une ancienne référence
  visualisée après un événement reste historique ; cette superposition ne la rend pas valide.
- L’état occupée des machines est déduit des opérations en cours ; aucune maintenance
  n’est inventée, car cet état n’est pas pris en charge par le modèle actuel.
- L’ajout manuel d’un ordre produit une ligne CSV envoyée à `POST /api/orders/import`.
  Il conserve donc toutes les validations et restrictions de l’import existant.
- La modification d’un ordre existant n’a pas d’endpoint. Son interface est explicitement
  indisponible ; aucun bouton ne simule une sauvegarde.
- Les préférences Paramètres sont limitées à la session Streamlit. Elles alimentent les
  formulaires suivants sans modifier le serveur, les fichiers secrets ou la base.
- La criticité du journal d’événements est un classement d’affichage documenté. Les
  alertes conservent la gravité fournie par l’API.
- EDD et ATC sont proposés par défaut pour tenir compte du problème CP-SAT déjà constaté
  sur ce poste. CP-SAT reste sélectionnable, sans prétendre que son plantage est corrigé.

## Vérifications exécutées

- **28 tests UI** : rendu des onze pages et du point d’entrée, recherche, import d’un
  nouvel ordre, panne et ordre urgent, seuils de surveillance, génération, replanification,
  acceptation/rejet, comparaison persistante dans la session, préférences, états vides,
  édition désactivée et représentation fidèle du setup/pauses.
- **90 tests réussis** au total avec la commande ci-dessous, incluant le métier et SimPy.
- Les tests UI utilisent un double HTTP isolé avec des données de test : ils n’écrivent
  jamais dans l’usine de l’utilisateur. Ce double n’est pas utilisé par l’application.
- Navigation réelle des **onze pages** dans Chromium headless contre le backend et
  PostgreSQL déjà lancés : aucune exception Streamlit observée, aucune action métier
  exécutée pendant cette revue en lecture seule.
- Contrôle visuel à **1440 × 1080** et **390 × 844** ; aucun débordement horizontal
  du document mobile détecté. La navigation se replie sur petit écran.
- Empreintes SHA-256 inchangées pour les fichiers critiques de configuration, connexion,
  schémas, modèles, routes, workflow et CP-SAT.

Commande de validation exécutée :

```powershell
.\.venv\Scripts\python.exe -m pytest -q --ignore=tests/test_optimizer.py --ignore=tests/test_postgres.py
```

Les tests CP-SAT sont exclus de cette vérification car le plantage natif demeure hors
périmètre de la refonte. Les tests d’intégration PostgreSQL ne sont pas relancés sur
la base de production ; les pages sont vérifiées en lecture seule sur l’application réelle.
Ce résultat ne constitue pas une validation complète de CP-SAT ou des mutations serveur.

Captures et journal de navigation sont disponibles localement dans `outputs/ui-review/`
(répertoire ignoré par Git). La prévisualisation de la refonte utilise le port 8502.

## Afficher la refonte sur le port habituel

Le serveur Streamlit lancé avant la refonte peut conserver l’ancien module de graphiques
en mémoire et signaler une erreur d’import. Un redémarrage du frontend suffit :

```powershell
# Dans le terminal Streamlit : Ctrl+C, puis
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

Ouvrir ensuite http://localhost:8501. Le backend peut rester lancé pendant ce redémarrage.
