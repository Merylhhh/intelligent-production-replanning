# Fiche 1 — Workflow de replanification

Détecter un arrêt machine à partir de mesures simulées, proposer un nouveau planning et le soumettre à validation humaine.

```text
Mesures → validation → stockage → règles + EWMA → alerte → politique
→ événement → jumeau / passé figé → calcul → validation / KPI
→ comparaison → décision humaine → historique
```

Branches : données invalides → rejet ; absence d’impact ou référence obsolète → conservation/différé ; EWMA → confirmation ; arrêt impactant en AUTO_STOP → événement ; échec de calcul ou rejet humain → référence conservée.

Convergence : règles et EWMA alimentent la même politique ; acceptation et rejet alimentent le même historique. Le parallélisme est logique : les analyses restent séquentielles dans le MVP.

Préconditions : usine initialisée et référence appliquée.

Valeur métier : réagir à une perturbation sans effacer le travail déjà réalisé.
