# Replanifier après une panne

Le tableau de bord présente le planning appliqué. La décision se prend dans **Replanification**. L’application conserve les anciennes versions dans **Historique**.

## Essai en cinq étapes

1. Vérifier les ordres, les machines et les moules dans **Ordres et ressources**. Pour ajouter des ordres, choisir la saisie ou l’import CSV dans l’onglet Ordres.
2. Dans **Planning**, sélectionner **Générer le planning**. Vérifier les délais et le diagramme, puis choisir **Accepter ce planning** ou **Régénérer**. Par défaut, CP-SAT dispose de cinq secondes de résolution. EDD prend le relais si le calcul échoue ou expire.
3. Dans **Replanification**, utiliser **Simuler une panne**. La machine et l’heure prévues apparaissent avant le clic. Le bouton enregistre de vraies mesures simulées dans l’usine sélectionnée. Pour une démonstration isolée, utiliser une base de démonstration. Le scénario évite les arrêts déjà enregistrés. Un planning accepté et une opération à venir sont nécessaires.
4. Depuis **Tableau de bord**, choisir **Voir le nouveau planning**. Dans **Replanification**, consulter l’onglet recommandé et l’autre solution si elle est disponible. Les contours violets indiquent les opérations modifiées. Les quatre écarts comparent le retard total, le nombre d’ordres en retard, la fin de production et les changements. Une diminution apparaît en vert et une hausse en rouge. **Vérifier par simulation** lance SimPy sans changer le planning.
5. Cocher la confirmation puis cliquer sur **Accepter le nouveau planning**. **Rejeter** conserve la décision et lance la recherche d’une nouvelle proposition. L’acceptation rend les autres solutions obsolètes. Retrouver les décisions et exports dans **Historique**.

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

## Surveillance et cycle des alertes

La page **Surveillance** actualise ses quatre cartes et les courbes toutes les deux secondes. Le formulaire de déclaration reste hors de cette actualisation. La sélection reste en mémoire. Le voyant se base sur l’heure de réception en base. Une connexion au broker seule ne signifie pas que les capteurs envoient des mesures. Après cinq secondes sans données, les valeurs périmées disparaissent. Une panne confirmée reste signalée tant qu’aucune reprise n’est établie.

La vue interroge `GET /api/telemetry/live?machine_id=M2`. Elle récupère la dernière mesure de chaque machine, les alertes ouvertes et trois minutes de mesures pour la machine sélectionnée. Les pointillés indiquent les seuils configurés dans `config/wokwi.toml`. Dans **Paramètres → Mode expert → Capteurs, simulation et import JSON**, les filtres s’appliquent côté serveur selon l’heure d’observation. La fenêtre « Tout » est consultable par lots de 1 000 mesures. Le CSV exporte la sélection chargée.

### Diagnostic du 23 décembre 2026

La base locale contenait 52 840 alertes et 3 706 événements. Les règles de planification avaient créé 48 396 lignes sans mesure associée, dont 18 563 arrêts prolongés, 14 846 pannes machine, 11 244 retards et 3 743 risques de retard. Chaque événement et chaque acceptation réinséraient les résultats pour toute l’usine. Plusieurs indisponibilités superposées sur une même machine produisaient plusieurs alertes de durée. Le générateur était à l’origine de 3 694 événements. Une même vibration pouvait déclencher plusieurs seuils, notamment courant, accélération et cadence. Ces comptages ne permettent pas de déduire le nombre exact de pannes physiques passées.

Les états persistés du planning reprenaient les indisponibilités estimées à une horloge simulée souvent figée à la minute 34. Accepter un planning résolvait la décision sans signaler la reprise de la machine. L’affichage des machines utilise désormais les incidents ouverts. Le planning conserve ses contraintes et l’utilisateur peut demander le recalcul de reprise.

### Une alerte par épisode

- `app/services/telemetry_service.py` conserve les signaux confirmés dans une alerte par machine. Le verrou existant de l’usine protège la création de l’alerte et de l’événement. Le détecteur travaille sur les mesures. Les annotations d’apprentissage sont conservées.
- `app/services/incident_state.py` sépare le retour physique, daté par `closed_at`, de la décision du planificateur. La reprise ferme l’alerte quand les signaux de l’épisode sont revenus à la normale. Une déclaration manuelle expire à la fin de sa durée ou après une reprise mesurée. La disparition d’un capteur ne prouve pas la reprise.
- `app/services/workflow.py` conserve les règles de surveillance à la demande. Les contrôles répétés réutilisent les alertes ouvertes. Les validations ne dupliquent plus les alertes de l’usine.
- `dashboard/pages/monitoring.py` affiche les incidents actifs. **Replanifier** ouvre la comparaison déjà calculée. Les réglages et les données détaillées restent dans le mode expert.

### Archivage reproductible

Après mise à jour de la base, lancer dans l’environnement Python du projet les commandes suivantes.

```powershell
python -m alembic upgrade head
python scripts/archive_old_alerts.py --dry-run
python scripts/archive_old_alerts.py
```

La migration `0006` ajoute les dates de clôture et d’archivage ainsi que les index. Le mode à blanc compte les candidats sans modifier les tables métier ni créer de CSV. Le script écrit les deux tables intégrales avant tout marquage dans un nouveau dossier UTC sous `data/archive/`. Il vérifie les nombres de lignes avant de renseigner `archived_at`. Les CSV locaux sont exclus de Git.

Le script cible les anciens instantanés de règles sans cycle de vie, les événements résolus avant aujourd’hui sans épisode encore suivi, les alertes liées à ces événements et les anciennes alertes sans événement ou dépassées par une panne plus récente. Les décisions en attente restent visibles. Le premier passage a archivé 52 838 alertes et 3 704 événements. Les deux arrêts simulés récents sur M1 et M2 ont été conservés. La table `sensor_readings` comptait 111 016 lignes avant et après l’opération. Aucun relevé n’a été supprimé.

Les archives sont incluses dans la journée sélectionnée sous **Historique → Événements et machines**. La colonne d’archivage permet de les repérer.

### Tests ciblés

`python -m pytest -q tests/test_surveillance.py tests/test_dashboard.py tests/test_telemetry_postgres.py` couvre les mesures normales, la panne à plusieurs signaux, l’unicité de l’événement, le calcul automatique, la reprise, le rendu des cartes et l’archivage dans la base de test.

## Historique quotidien

Exécuter `python -m alembic upgrade head` avant de relancer l’API. La migration `0007` crée le journal PostgreSQL des exécutions, des traces SimPy, des fins de tâches et des imports de commandes. Les mesures restent dans leur table d’origine. Les traces SimPy qui ont disparu avant cette migration ne peuvent pas être reconstituées.

Un calendrier commun à tous les onglets s’ouvre sur aujourd’hui. La journée va du minuit local inclus au prochain minuit exclu, en Europe/Paris. Cette borne couvre les fractions de seconde et les changements d’heure.

- **Enregistrement** utilise les heures d’écriture réelles. Choisir cette horloge pour retrouver tous les essais lancés aujourd’hui.
- **Simulation** utilise les heures des mesures, les minutes de production et les traces simulées. Les versions et les décisions suivent la mesure liée ou l’horloge de l’usine sauvegardée. Leurs dates réelles restent affichées. L’usine de démonstration commence le 5 janvier 2026.
- **Exporter CSV** télécharge toute la sélection, y compris les archives et les pages qui ne sont pas visibles. Le fichier utilise UTF-8 avec signature et le séparateur point-virgule. La colonne Section distingue mesures, événements, alertes, décisions, ordres, opérations et traces. Les champs complémentaires sont dans Données JSON. Les exports par version sont toujours disponibles.
- Pour vérifier la persistance, lancer deux séquences de capteurs et deux vérifications SimPy, redémarrer le serveur, puis consulter la même journée. Les résultats restent associés à leur identifiant d’exécution.

## Redemander un planning

Dans **Replanification**, **Rejeter** appelle `POST /api/schedules/{version_id}/reject-and-replan`. Le serveur verrouille la révision, enregistre le rejet et relance CP-SAT pendant cinq secondes au maximum hors démarrage du processus. Au moins une affectation ou une heure de début doit changer par rapport à chaque planning déjà présenté sur cet incident. Le passé reste figé. ATC et EDD peuvent fournir une autre solution si elle est distincte et validée.

Le tableau **Propositions successives** conserve les statuts et les identifiants. Le refus d’une proposition écarte aussi sa copie éventuelle dans l’autre onglet. La référence appliquée reste inchangée jusqu’à confirmation. Si aucune alternative n’est trouvée, la page l’indique sans présenter de résultat invalide. Le rejet simple de l’API reste disponible pour les outils experts.

Vérification ciblée avec `python -m pytest -q tests/test_daily_history.py tests/test_dashboard.py`. Les tests utilisent la base de test et les doubles d’interface. Ils couvrent notamment la pagination, les limites de journée, les rejets successifs, le cas où toutes les opérations sont figées et l’acceptation finale.

## Créer un planning pendant une perturbation

Dans **Planning**, une perturbation en attente affiche un bandeau et le bouton **Aller à Replanification**. La page reste utilisable. S’il existe déjà une référence, son diagramme et ses quatre indicateurs précèdent le bouton **Générer un nouveau planning**. Sans référence, utiliser **Générer le planning**.

1. Vérifier les machines signalées comme indisponibles. En l’absence d’ordres ou de machine disponible sur l’horizon, ouvrir **Ordres et ressources**.
2. Conserver CP-SAT avec cinq secondes de résolution ou enregistrer une autre méthode, un budget et des poids dans **Réglages avancés**. Le démarrage du processus de calcul s’ajoute au budget. Si CP-SAT ne fournit aucune solution exploitable, EDD prend automatiquement le relais.
3. Vérifier la méthode utilisée, la faisabilité, le diagramme, le retard total, le nombre d’ordres en retard, la fin de production et le nombre d’opérations. **Régénérer** demande un nouveau calcul sans modifier la référence.
4. Pour appliquer le planning, lire l’avertissement de remplacement, cocher la confirmation puis cliquer sur **Accepter ce planning**. Cette page exige toujours une décision humaine, même si la validation automatique des pannes est activée. L’acceptation est journalisée dans **Historique → Décisions**. Les propositions de replanification devenues obsolètes sont remplacées.

### Règles de disponibilité

Le service `app/services/workflow.py` détermine les machines indisponibles sous verrou à partir des incidents ouverts. Pour les calculs initiaux, les trois méthodes excluent ces machines des nouvelles affectations sur tout l’horizon, même si la durée estimée de l’arrêt est courte. Les opérations terminées sont conservées. Les opérations déjà commencées restent sur leur machine avec les pauses et reprises prévues par le moteur. Ces règles évitent de déplacer un travail déjà engagé. Le service recontrôle les affectations et la faisabilité avant l’acceptation. Un changement de révision impose un nouveau calcul.

Le moteur de replanification après incident conserve sa gestion habituelle des durées de panne. Une nouvelle panne confirmée après acceptation utilise la référence nouvellement appliquée.

### Vérification

Exécuter `python -m pytest -q tests/test_initial_planning.py tests/test_dashboard.py` avec PostgreSQL de test configuré. Les scénarios couvrent la première acceptation, la génération avec une panne en attente, le remplacement explicite, les trois méthodes sur une machine arrêtée, le repli EDD, les échecs et les ressources manquantes. Le test de parcours vérifie aussi le bandeau du tableau de bord et les propositions automatiques de **Replanification**.

**Reprise anticipée.** Si une machine redémarre avant la fin estimée de son arrêt, la partie future de la pause peut être retirée. Les pauses déjà écoulées, le début, les ressources et la durée de travail restent inchangés. Le validateur contrôle cette distinction pour éviter le rejet injustifié des plannings après reprise.


## Planning actif et interface du planificateur

Le planning actif est celui que désigne `ScheduleRow.applied_id`. Les pages Tableau de bord, Planning et Replanification lisent `/schedules/current` et partagent le rendu du Gantt. Les ordres et leurs retards sont recalculés à partir des opérations du planning actif lors de la consultation. Les pannes peuvent faire avancer l’heure de production et modifier les disponibilités. Elles ne réécrivent pas les opérations acceptées.

### Décisions

- `Workflow.decide` verrouille l’usine et vérifie le parent, l’état de l’usine et les contraintes avant de changer le planning actif. L’ancien planning reste accepté dans le journal et apparaît comme « Ancien planning actif » le jour de sa création.
- Une panne crée des propositions séparées. La page retient la plus avantageuse selon le retard total, les ordres en retard, la fin de production, puis les changements. En cas d’égalité elle conserve le choix enregistré. Un seul couple de boutons permet de décider.
- Rejeter garde le planning actif et demande une autre solution. Les anciennes propositions ne sont plus acceptables. La méthode et les autres résultats sont regroupés dans « Détails techniques ». Les réglages de calcul sont dans Paramètres → Mode expert → Planification.
- Le mode par défaut de `config/validation.toml` est `proposition`. Le service contrôle de nouveau ce réglage au moment de toute acceptation automatique. L’autre écriture de `applied_id` est l’annulation explicite de la dernière application automatique. Elle restaure le planning déjà accepté et inscrit une annulation dans le journal.

### Ancien texte → nouveau texte

| Ancien texte | Nouveau texte |
|---|---|
| Planning appliqué actuellement, Plan A · référence appliquée | Planning actif |
| Plan B · version examinée, Planning proposé | Nouveau planning proposé |
| Cette action remplace le planning de référence. | Cette action remplace le planning actif. |
| Recommandation · CP-SAT. Seule proposition réalisable après vérification des contraintes. | Nouveau planning proposé |
| Assisté par l’IA (Double DQN), CP-SAT | Détails techniques, replié |
| Méthode retenue | Détails techniques |
| Fin de production (min) | Fin de production avec date et heure |
| Aucune panne à traiter. Le planning appliqué est à jour. | Aucune panne à traiter. Le planning actif est à jour. |
| Le moteur de calcul n’a pas répondu. | Impossible de trouver un planning. Vérifiez les machines, les moules et les horaires disponibles. |
| Simuler ce scénario avec SimPy | Lancer la simulation |
| Versions des plannings | Plannings |
| Mesures et simulations | Mesures |
| Événements et machines | Pannes et événements |
| État · Marche ou Arrêt | En marche · Oui ou Non |
| Télécharger le modèle CSV | Télécharger un exemple CSV |
| Backend inaccessible | Connexion interrompue. Vérifiez votre connexion puis actualisez la page. |

### Historique

Choisir la journée (heure de Paris), la date d’enregistrement ou de production simulée et la machine. La machine filtre les mesures uniquement. La requête SQL trie par date décroissante puis par identifiant avant de paginer par 200. Les alertes ont leur propre pagination. Le tableau comporte onze colonnes, avec une colonne par axe d’accélération. Une valeur de marche absente est indiquée par un tiret.

L’export CSV journalier conserve toutes les pages et le contenu JSON complet. Il expose aussi les champs de mesure et les étiquettes dans des colonnes distinctes, dont `source`, `fault_label` et `fault_id`. Paramètres → Mode expert → Mesures complètes affiche les champs détaillés. La détection et le RL restent inchangés.

### Fichiers et vérification

- `app/services/workflow.py`, `app/services/daily_history.py` et `app/api/routes/production.py` contrôlent les décisions, le tri, les filtres et l’export.
- `dashboard/pages/` et `dashboard/components/` regroupent les libellés, le Gantt, les décisions et les erreurs de connexion.
- Lancer `python -m pytest -q`. Les scénarios de `test_daily_history.py`, `test_incident_workflow.py`, `test_initial_planning.py` et `test_dashboard.py` couvrent la panne, le rejet, l’acceptation, l’ancien planning, les colonnes, l’export et les termes interdits.
- Dans une usine de test, accepter un premier planning puis simuler une panne. Vérifier que les trois pages affichent le même planning actif. Rejeter puis accepter une autre proposition et contrôler les décisions dans Historique.
