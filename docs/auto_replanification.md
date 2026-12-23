# Replanifier après une panne

Le tableau de bord présente le planning appliqué. La décision se prend dans **Replanification**. L’application conserve les anciennes versions dans **Historique**.

## Essai en cinq étapes

1. Vérifier les ordres, les machines et les moules dans **Ordres et ressources**. Pour ajouter des ordres, choisir la saisie ou l’import CSV dans l’onglet Ordres.
2. Dans **Planning**, sélectionner **Générer le planning**. Vérifier les délais et le diagramme, puis choisir **Accepter ce planning** ou **Régénérer**. Par défaut, CP-SAT dispose de cinq secondes de résolution. EDD prend le relais si le calcul échoue ou expire.
3. Dans **Replanification**, utiliser **Simuler une panne**. La machine et l’heure prévues apparaissent avant le clic. Le bouton enregistre de vraies mesures simulées dans l’usine sélectionnée. Pour une démonstration isolée, utiliser une base de démonstration. Le scénario évite les arrêts déjà enregistrés. Un planning accepté et une opération à venir sont nécessaires.
4. Depuis **Tableau de bord**, choisir **Voir le nouveau planning**. Dans **Replanification**, consulter l’onglet recommandé et l’autre solution si elle est disponible. Les contours violets indiquent les opérations modifiées. Les quatre écarts comparent le retard total, le nombre d’ordres en retard, la fin de production et les changements. Une diminution apparaît en vert et une hausse en rouge. **Vérifier par simulation** lance SimPy sans changer le planning.
5. Cocher la confirmation puis cliquer sur **Accepter le nouveau planning**. **Rejeter** écarte uniquement la proposition affichée. L’acceptation rend les autres solutions obsolètes. Retrouver les décisions et exports dans **Historique**.

## Détection et déclaration

**Surveillance** permet de suivre les mesures et de consulter les alertes actives. Une panne confirmée par la détection déclenche le [calcul automatique existant](auto_replanning.md). L’interface lit les résultats enregistrés. Double DQN conseille une méthode et le mode assisté peut retenir CP-SAT. Les deux onglets peuvent donc présenter le même planning. Si l’assistance est indisponible, la page indique la raison et affiche les solutions valides disponibles.

La déclaration manuelle crée un événement industriel et demande à l’API une référence et un calcul assisté. Elle nécessite un planning à jour. La validation reste humaine pour ces saisies. À la reprise d’une machine, le bouton de recalcul est facultatif. Les propositions d’une autre révision, déjà acceptées, rejetées ou remplacées restent accessibles dans l’historique.

## Paramètres

**Réglages avancés** et **Paramètres → Mode expert → Planification** partagent les préférences de session. Le budget et les poids concernent le calcul initial et la référence manuelle. La détection conserve son propre budget.

**Mode de validation** utilise `config/validation.toml` sur une installation locale partagée avec le serveur. Par défaut, `proposition` attend une décision humaine. En mode `automatique`, la recommandation issue de la détection est appliquée et l’action **Annuler** reste disponible tant que la version est courante, sans bilan ni nouvelle perturbation. Sur un serveur distant, ce réglage est consultatif.

Le mode expert regroupe les règles, les seuils, la simulation, l’import JSON, la validation détaillée, les connexions et le diagnostic CP-SAT. La comparaison des méthodes lit les résultats enregistrés dans `app/rl/multi/benchmark.json`. Les modèles et leurs paramètres sont en lecture seule. La comparaison sur les ordres courants utilise les trois méthodes classiques. Le mode assisté nécessite un événement.

## Fichiers et vérification

- `dashboard/app.py`, `dashboard/components/design.py` et `dashboard/assets/theme.css` organisent la navigation et conservent la charte graphique.
- `dashboard/pages/overview.py`, `resources.py`, `monitoring.py` et `sensors.py` regroupent la préparation, les quatre cartes et les alertes. `dashboard/components/telemetry.py` dirige vers la page de décision.
- `dashboard/pages/planning.py`, `dashboard/components/charts.py` et `client.py` gèrent les actions, les écarts, les diagrammes et les délais d’attente.
- `dashboard/pages/settings.py` et `history.py` regroupent les outils experts et les archives.
- `tests/test_dashboard.py` et `tests/test_incident_workflow.py` vérifient le rendu et les appels à l’API.

Avec PostgreSQL de test configuré, lancer `python -m pytest -q`. Pour la vérification visuelle, lancer l’API puis `python -m streamlit run dashboard/app.py` et ouvrir les sept pages. Le parcours de décision peut être testé sans capteur physique.
