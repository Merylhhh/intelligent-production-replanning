# Fiche 3 — Plan de fiabilité

| Dimension | Protection implémentée | Limite / suite proposée |
| --- | --- | --- |
| Timeout | Connexion PostgreSQL : 5 s. Budget CP-SAT configurable ; processus limité au budget + 20 s. HTTP métier : 330 s. | Ce ne sont pas des garanties de latence totale : les attentes en base et la persistance s’ajoutent. |
| Retry | Pas de relance automatique des mutations. Rejeu des mesures avec mêmes identifiants ; confirmation d’alerte rejouable. | Ajouter des clés d’idempotence aux autres commandes avant des retries automatiques. |
| Fallback | Échec natif, timeout ou résultat invalide : UNKNOWN / FAILED, référence conservée. EDD et ATC sélectionnables explicitement. | Aucune substitution silencieuse de CP-SAT. Une référence obsolète reste à revalider. |
| Idempotence | Mesure identique déjà reçue : ignorée sans redétection. Identifiant avec contenu différent : conflit. Même alerte confirmée : même événement. | Les générations de planning et événements manuels ne sont pas tous idempotents. Consulter l’historique en cas de réponse perdue. |
| Atomicité / concurrence | Transaction par requête ; lot annulé à l’erreur ; verrou PostgreSQL ; contrôle de révision et parent avant acceptation. | Le calcul garde le verrou ; prévoir une file de tâches si le volume augmente. |
| Journalisation | Mesures, preuves, politiques, événements, versions et décisions conservés avec leurs liens. | Traçabilité métier disponible ; logs techniques structurés et identifiant de requête à compléter. |

Preuve : rapport du 19 novembre, 138 tests réussis, aucun ignoré, un avertissement de dépréciation HTTP.

Chaîne auditée : mesure → alerte → événement → proposition → décision.
