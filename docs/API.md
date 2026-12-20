# API REST

Swagger : `/docs`. Routes metier prefixees par `/api`.

| Methode | Route | Fonction |
|---|---|---|
| GET | /health | Sante PostgreSQL ; 503 si indisponible |
| GET | /machines, /molds, /products, /orders | Donnees industrielles |
| POST | /orders/import | CSV UTF-8 multipart, 2 Mo maximum, atomique |
| GET | /twin | Etat, horloge, revision et reference appliquee |
| POST | /monitoring/run | Regles configurables et alertes persistees |
| GET | /alerts | Historique des alertes |
| POST | /schedules/generate | Nouvelle proposition depuis l'etat courant |
| GET | /schedules/current, /schedules/history | Reference et historique |
| GET | /schedules/compare?before_id=...&after_id=... | KPI A/B et changements |
| GET | /schedules/{version_id} | Detail d'une version |
| POST | /schedules/{version_id}/accept | Revalidation et application |
| POST | /schedules/{version_id}/reject | Rejet sans remplacer la reference |
| POST, GET | /events | Recevoir/analyser ou consulter les evenements |
| POST | /events/{event_id}/replan | Proposition depuis un evenement |
| GET | /kpis?version_id=... | KPI d'une version ou de la reference |
| GET | /validations, /machine-history | Decisions et pannes historiques |
| POST | /simulation | Simulation SimPy sans application du scenario |
| GET | /exports/{version_id}/schedule | Planning CSV |
| GET | /exports/{version_id}/kpis | KPI CSV |
| GET | /capabilities | Fonctions implémentées/futures et provenance |
| POST | /diagnostics/cp-sat | Test natif sans modifier l’usine |
| POST | /telemetry/simulate, /telemetry/ingest | Génération/ingestion réellement persistée |
| GET | /telemetry/readings, /telemetry/status, /telemetry/alerts | Mesures, sources et preuves de détection |
| POST | /telemetry/alerts/{alert_id}/event | Confirmation explicite et idempotente d’événement |

Depuis la migration 0002, `/health` vérifie aussi la version du schéma et retourne
503 avec `migration_required` si une mise à niveau est nécessaire. Les alertes
disposent de champs additionnels reading_id/policy. Les sources acceptées pour les
  mesures acceptent les sources SIMULATED, IMPORTED et WOKWI. WOKWI est un simulateur MQTT, pas un capteur physique.
Voir [le guide du pipeline](SENSOR-PIPELINE.md) pour les règles et formules.

Creations : HTTP 201. FAILED est une tentative persistee, pas une erreur de transport :
examiner `state` et `plan.status`. Validation : 422 ; ressource inconnue : 404 ;
revision obsolete : 409 ; PostgreSQL ou dependance indisponible : 503. Les exceptions
de connexion brutes ne sont pas retournees pour eviter d'exposer les identifiants.

Exemple PowerShell, apres demarrage et seed :

```powershell
$body = @{ method = 'CP-SAT'; seconds = 10 } | ConvertTo-Json
$proposal = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/schedules/generate -ContentType application/json -Body $body
if ($proposal.state -eq 'PROPOSED') {
    Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/schedules/$($proposal.id)/accept" -ContentType application/json -Body '{"comment":"Planning initial valide"}'
}
$eventBody = @{ type = 'MACHINE_DOWN'; resource_id = 'M2'; time = 50; duration = 120 } | ConvertTo-Json
$event = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/events -ContentType application/json -Body $eventBody
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8000/api/events/$($event.id)/replan" -ContentType application/json -Body $body
```

Pour garantir un impact, choisir un instant pendant une operation M2.
