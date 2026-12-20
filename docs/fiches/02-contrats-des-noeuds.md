# Fiche 2 — Contrats des nœuds

| Nœud / objectif | Entrées | Sorties | Technologie | Validation |
| --- | --- | --- | --- | --- |
| N1 · Acquisition
Obtenir les observations | Machine, scénario ou import | Mesures horodatées et source | Python / FastAPI | SIMULATED ou IMPORTED ; aucun matériel déclaré connecté |
| N2 · Validation
Écarter les incohérences | Mesures + paramètres | Lot accepté ou erreur | Pydantic | Machine connue, valeurs finies et bornées, fuseau, cohérence temps/origine |
| N3 · Stockage
Conserver le flux | Lot valide + état précédent | Mesures et état persistant | PostgreSQL / SQLAlchemy | Transaction atomique, chronologie et doublons contrôlés |
| N4 · Détection
Identifier arrêt ou dérive | Mesure + état + seuils | Règles, EWMA, limites | Python / EWMA | Chauffe et dépassements consécutifs ; dérive ≠ panne |
| N5 · Alerte
Expliquer l’anomalie | Résultat + preuves | Alerte liée à la mesure | Service / PostgreSQL | Déduplication et émission au début d’un épisode |
| N6 · Politique
Justifier l’action | Alerte + plan + horloge | Décision, impact et motif | Politique Python | Horizon, référence à jour, absence d’antidatage, chevauchements |
| N7 · Événement
Déclarer la perturbation | Décision + confirmation si requise | Événement analysé et lié | Event Manager | Ressource/durée valides ; confirmation répétée sans duplication |
| N8 · Préparation
Préserver l’historique | Jumeau, événement et référence | Contraintes et passé figé | Services métier | Terminé inchangé ; en cours : début et ressources conservés |
| N9 · Calcul
Construire une proposition | Contraintes, poids, budget | Affectations, horaires et statut | CP-SAT / EDD / ATC | Compatibilités, capacités, calendriers, durées et précédences |
| N10 · Contrôle
Vérifier indépendamment | Proposition + référence | Erreurs, KPI, version | Validateur / PostgreSQL | Aucun planning invalide applicable |
| N11 · Comparaison
Éclairer la décision | Plans A/B et KPI | Gantt, différences, explications | Streamlit / Plotly | Versions identifiées ; périmètres différents signalés |
| N12 · Décision
Appliquer ou rejeter | Proposition, décision, commentaire | Référence ou rejet enregistré | FastAPI / PostgreSQL | Révision et parent à jour ; revalidation avant acceptation |

Invariant : aucun nouveau planning appliqué sans acceptation explicite.
