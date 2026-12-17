# Architecture, modele industriel et KPI

> Mise à jour : mesures horodatées, EWMA, politique et validation complète sont
> décrites dans [SENSOR-PIPELINE.md](SENSOR-PIPELINE.md). La migration courante est 0002.

## Perimetre

L'image represente la cible fonctionnelle. Le MVP implemente des regles de detection,
des comparateurs EDD/ATC, CP-SAT et la validation humaine. Les composants avances de
l'image ne sont pas presentes comme operationnels. Le cahier des charges utilisateur
prime sur toute instruction figurant dans un document de reference.

```mermaid
flowchart LR
    A[Donnees synthetiques / CSV] --> B[Pydantic et compatibilites]
    B --> C[(PostgreSQL)]
    C --> D[Jumeau numerique]
    D --> E[Regles de surveillance]
    E --> F[Event Manager]
    F --> D
    F --> G[CP-SAT / EDD / ATC]
    G --> H[Validateur et KPI]
    H --> I[Proposition versionnee]
    I --> J[Acceptation ou rejet humain]
    J --> C
    C --> K[FastAPI]
    K --> L[Streamlit / Plotly / CSV]
    I --> M[SimPy What-if]
```

## Modules

- `schemas/domain.py` : contrats Pydantic et validation inter-entites.
- `services/data_service.py` : donnees reproductibles et import CSV atomique.
- `models/entities.py` : schema SQLAlchemy PostgreSQL.
- `repositories/factory_repository.py` : acces SQL isole et reconstruction du jumeau.
- `services/workflow.py` : orchestration transactionnelle et decisions humaines.
- `monitoring/rules.py` : alertes a seuils configurables.
- `monitoring/ewma.py` et `policy.py` : détection statistique incrémentale et décision expliquée.
- `services/telemetry_service.py` : ingestion, sources, stockage, alertes et événements liés.
- `services/event_service.py` : analyse et application pure des perturbations.
- `optimizer/` : CP-SAT, EDD, ATC, ressources et operations figees.
- `validation/plans.py` : verification independante du solveur.
- `kpis/metrics.py` : indicateurs et differences de versions.
- `simulation/factory.py` : simulation SimPy avec ressources et precedences.
- `api/routes/production.py` : REST et exports ; `main.py` : application et erreurs.
- `dashboard/` : interface HTTP uniquement, aucun acces SQL direct.

## Modele PostgreSQL

| Table | Donnees et relations |
|---|---|
| machines | Etat, vitesse, capacite, calendrier dans payload JSONB |
| molds | Etat, quantite, compatibilites dans payload JSONB |
| products | FK molds, cycle unitaire, setup et machines compatibles |
| orders | FK products, quantite, reception, deadline et priorite |
| production_operations | FK orders unique, precedences validees en JSONB |
| schedules | Usine unique, revision, horloge, indisponibilites et FK version appliquee |
| schedule_versions | FK usine, parent et evenement ; plan, KPI et dataset par version |
| events | NEW/ANALYZED/RESOLVED, charge utile, impact et justification |
| machine_history | FK machines et events, historique des perturbations |
| planning_validations | FK version, ACCEPT/REJECT, commentaire et date |
| monitoring_alerts | FK evenement optionnelle, type, gravite, date et recommandation |
| sensor_readings | FK machine, source, horodatage, minute, valeurs et analyse EWMA |
| sensor_detector_states | État et configuration EWMA persistants par machine/source |

Les attributs industriels JSONB sont valides par Pydantic avant ecriture. Les liens
structurants disposent de contraintes relationnelles ; les compatibilites internes
aux payloads ne sont pas des FK SQL. Une ecriture SQL manuelle contourne cette validation.
Les migrations sont explicites, sans `create_all` au demarrage. La migration 0001 est
figee et ne depend pas des classes ORM futures.

Chaque version garde son dataset : une commande ajoutee ne modifie pas les KPI des
anciennes versions. La methode, les poids et le budget de calcul sont aussi conserves.
PROPOSED devient ACCEPTED ou REJECTED ; FAILED garde une tentative
sans solution exploitable. ACCEPTED signifie accepte dans l'histoire ; seule la FK
`schedules.applied_id` indique la reference actuellement appliquee.

## Transactions et versions

Les mutations prennent un verrou consultatif PostgreSQL transactionnel sur l'usine.
Le solveur reste dans la transaction, pendant son budget de calcul (10 secondes par
defaut, configurable jusqu'a 300). Une file de taches sera preferable a grande echelle.

Une proposition capture la revision des donnees et sa version parente. L'acceptation
verifie ces references et valide une seconde fois les contraintes. Une proposition
obsolete renvoie HTTP 409. Un echec ou rejet conserve la reference. Si un evenement la
rend obsolete, elle reste visible mais n'est pas presentee comme executable dans le
nouvel etat. Le seed ne detruit ni commandes ni historique.

## Calendrier et durees

Origine fictive : **5 janvier 2026, 08:00 UTC+01:00**. Temps en minutes entieres depuis
cette origine ; horizon 2880 minutes. Calendriers : `[0,720[` et `[780,2880[` pour
chaque machine. `[720,780[` est une fermeture planifiee.

`duree = setup + ceil(quantite * minutes_par_unite / vitesse_machine)`.

La capacite machine est la taille maximale d'un lot, pas le nombre d'operations
simultanees. Une machine execute un lot a la fois ; le moule a une capacite globale
egale a sa quantite. Un lot reserve un moule et la machine, setup compris.
Le setup est forfaitaire par lot, meme si le moule precedent est identique : pas
d'economie ni de matrice dependante de la sequence dans ce MVP.

## Passe fige

- Fin <= instant : operation terminee integralement inchangee.
- Debut < instant < fin : debut et ressources conserves ; travail suspendu pendant
  l'union des indisponibilites machine/moule/calendrier, puis repris sans recommencer.
- Debut >= instant : operation future, reaffectable et deplacable, jamais antidatee.
- Les ressources restent reservees pendant les pauses d'une operation en cours.
- MACHINE_DELAY immobilise la machine pendant la duree declaree.
- MOLD_UNAVAILABLE affecte tous les exemplaires du moule concerne.
- Les evenements antidates ou hors horizon sont rejetes.
- L'horloge avance uniquement aux evenements, sans connexion au temps reel.
- Une proposition rejetee peut etre recalculee pour le meme evenement ; une reference
  a jour est requise avant un nouvel evenement/import.

NEW est intermediaire dans la transaction, puis devient ANALYZED. RESOLVED signifie
qu'un plan tenant compte de cet evenement a ete accepte, pas que la panne est deja
terminee a l'horloge simulee. Les alertes sont historiques ; les nouveaux passages
de surveillance ajoutent des observations sans effacer les anciennes.

## Optimisation

CP-SAT : intervalles optionnels par machine compatible, affectation exacte, NoOverlap,
Cumulative, calendriers, indisponibilites, precedences et historique fige.
Les deadlines sont souples, penalisees par le retard.

Objectif par defaut :

`100 * somme(priorite * retard) + makespan + 2 * somme(|nouveau_debut-ancien_debut|)
+ 50 * nombre_reaffectations_machine`.

Les deplacements concernent les operations futures communes a la reference. Les
poids sont configurables via API/dashboard, en unites abstraites, pas en euros.
Le setup influence les durees ; forfaitaire, il n'est pas un cout variable de sequence.

EDD classe les operations disponibles par deadline puis fin au plus tot et priorite.
ATC classe les couples operation/machine par
`priorite/duree * exp(-max(deadline-duree-debut_possible,0)/(2*p_moyen))`.
Pour ATC, les couples sont compares au meme instant de decision, le plus petit debut
possible ; `p_moyen` est la moyenne des durees de ces couples. Les deux methodes inserent
les operations dans les calendriers et les capacites reelles, sans garantir une
amelioration du planning precedent.

Les heuristiques renvoient FEASIBLE apres validation ; un blocage est UNKNOWN, sans
preuve d'irrealisabilite. CP-SAT retourne OPTIMAL, FEASIBLE, INFEASIBLE, UNKNOWN ou
MODEL_INVALID. Seul OPTIMAL prouve l'optimalite du modele. INFEASIBLE concerne le
modele et son horizon fini. Aucune proposition non valide n'est appliquee.

## KPI

| Indicateur | Formule |
|---|---|
| Retard pondere | Somme `priorite_i * max(0,fin_i-deadline_i)` |
| Commandes en retard | Nombre de commandes avec fin > deadline |
| Makespan | Maximum des fins depuis l'origine |
| Utilisation machine | Travail avec setup / (minutes ouvertes dans [0,makespan[ moins union des pannes machine) |
| Temps d'arret | Union des pannes machine intersectee avec calendrier et [0,makespan[ |
| Stabilite | 1 - operations communes modifiees / operations communes |
| Modifications | Ajouts, retraits, changements de ressource, debut, fin ou pauses |
| Calcul | perf_counter autour du calcul et du processus CP-SAT, hors persistance et rendu |
| Livraison a temps | Commandes finissant avant ou a deadline / commandes du snapshot |

Les arrets superposes ne sont pas comptes deux fois. Une fermeture de calendrier
n'est pas une panne. Une indisponibilite de moule peut baisser l'utilisation sans
etre comptabilisee comme panne machine. Une nouvelle commande est un ajout, exclu
du denominateur de stabilite des operations communes. Comparer des snapshots avec
des commandes differentes demande aussi d'examiner les differences par operation.

`future_reward()` fournit le score final de [l'expérience RL hors ligne](RL.md).
Le choix de la méthode dans l'application reste manuel.

## Simulation et extensions

SimPy execute les lots avec ressources, precedences et travail a pas d'une minute.
Le journal contient START, END, DELAY, STOP, RESUME et RESOURCE_DOWN/UP. La simulation
what-if ne modifie pas le jumeau ou le planning applique. Les operations non terminees
a l'horizon sont signalees.

`monitoring.interfaces.Detector` est un contrat d'extension. EWMA est implémenté dans
le pipeline de mesures ; CUSUM, Isolation Forest, Gymnasium, PPO/DQN, capteurs physiques,
OPC UA et ERP ne sont pas implementes.
Leurs futurs adaptateurs devront fournir les memes contrats de donnees valides.

## References techniques

- [OR-Tools : Job Shop](https://developers.google.com/optimization/scheduling/job_shop)
- [SQLAlchemy PostgreSQL/Psycopg](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html#module-sqlalchemy.dialects.postgresql.psycopg)
- [Alembic](https://alembic.sqlalchemy.org/en/latest/tutorial.html)
- [SimPy : ressources](https://simpy.readthedocs.io/en/latest/simpy_intro/shared_resources.html)
- [Streamlit : navigation](https://docs.streamlit.io/develop/api-reference/navigation/st.navigation)
