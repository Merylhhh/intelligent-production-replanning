# Fiche 4 — Justification technologique

| Choix | Justification pour le MVP | Alternative non nécessaire à ce stade |
| --- | --- | --- |
| Python 3.12 | Même langage pour services, détection, simulation et optimisation. | Ajouter plusieurs langages complexifierait l’intégration. |
| FastAPI + Pydantic | API partagée, contrats validés et documentation des endpoints. | Des microservices séparés ne sont pas requis pour cette usine locale. |
| PostgreSQL | Transactions, historique relationnel, JSONB et coordination des écritures. | SQLite n’est pas retenu ; une base distribuée ajouterait une complexité inutile. |
| SQLAlchemy + Psycopg + Alembic | Accès aux données isolé, transactions et migrations versionnées. | Éviter du SQL dispersé dans l’interface ou une réinitialisation au démarrage. |
| Règles + EWMA | Arrêt explicite et dérive progressive détectés de manière explicable. | CUSUM et Isolation Forest ne sont pas indispensables à cette première chaîne. |
| OR-Tools CP-SAT | Modèle de contraintes et objectif pondéré ; optimalité seulement si prouvée. | Un algorithme génétique n’est pas nécessaire au premier moteur sous contraintes. |
| EDD + ATC | Comparateurs concrets, rapides et explicables. | Aucune nécessité immédiate d’ajouter de nombreuses heuristiques. |
| SimPy | Simulation temporelle des opérations, ressources et perturbations. | Gymnasium et un agent RL ne sont pas requis pour simuler ce workflow. |
| Streamlit + Plotly | Interface locale, Gantt et mesures interactives reliés à l’API. | Un frontend React séparé n’est pas indispensable à la démonstration. |
| Pytest | Vérification des contraintes, échecs, API, persistance et interface. | Les essais manuels seuls ne couvrent pas les régressions. |

Architecture : Streamlit → FastAPI → services métier → PostgreSQL ; CP-SAT dans un processus isolé.

Capteurs physiques, OPC UA, ERP/MES et RL restent futurs. Kafka et Kubernetes ne sont pas nécessaires au volume du MVP.
