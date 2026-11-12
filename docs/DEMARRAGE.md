# Ancien guide de structuration (archive)

Ce document decrit le socle initial et ses anciennes commandes SQLite.
Il est conserve pour l'historique, mais n'est plus le guide courant.
Consulter README.md, docs/ARCHITECTURE.md et docs/VALIDATION.md pour le MVP PostgreSQL.

## ?tat r?el

Seuls la structure, la configuration et l'acc?s transactionnel SQLite sont impl?ment?s.
Il n'existe encore ni dataset, ni solveur, ni API, ni dashboard op?rationnel.
Le README.md existant reste intact : il contient un conflit de fusion Git ? r?soudre
s?par?ment, sans intervention automatique sur l'index Git.

## Installation Windows

Depuis la racine du d?p?t, dans PowerShell :

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pytest -v
```

Python 3.11 ou ult?rieur est requis ; le socle a ?t? v?rifi? avec Python 3.12.
Les tests utilisent des bases temporaires, sans modifier de donn?es de production.
La configuration lit les variables du processus. `.env.example` est un exemple,
pas un fichier charg? implicitement. Les chemins relatifs partent de la racine du d?p?t.

## Structure et responsabilit?s

- `app/config.py` : configuration typ?e et chemins locaux.
- `app/database/` : connexion SQLite ; futurs mod?les et d?p?ts d'acc?s aux donn?es.
- `app/schemas/` : futurs contrats de validation des donn?es et des API.
- `app/services/` : futurs cas d'usage m?tier.
- `app/optimizer/` : futur mod?le CP-SAT, contraintes et objectif.
- `app/api/routes/` : futurs endpoints FastAPI.
- `data/synthetic/` : seules donn?es fictives autoris?es pour ce MVP.
- `dashboard/` : future interface Streamlit ; composants et pages.
- `scripts/` : futurs scripts d'initialisation reproductibles.
- `tests/` : tests automatis?s.

Les packages r?serv?s ne contiennent aucune fonction m?tier simul?e.
La couche repository isolera SQL des services pour faciliter une migration PostgreSQL ;
la connexion SQLite actuelle n'est pas un adaptateur PostgreSQL.

## Plan de progression et crit?res de validation

1. **Socle actuel** : imports, configuration, transactions et cl?s ?trang?res test?s.
2. **Mod?lisation** : machines, moules, commandes, op?rations, calendriers ; dataset
   synth?tique coh?rent et validation des r?f?rences, dur?es et compatibilit?s.
3. **CP-SAT** : affectations compatibles, ressources sans chevauchement, calendriers,
   pr?c?dences, objectif configurable ; tests r?alisables et irr?alisables.
   Seul le statut OPTIMAL autorisera une affirmation d'optimalit?.
4. **?v?nements et replanification** : persistance, versions, pass? fig?, politique
   explicite des op?rations en cours ; maintien du planning pr?c?dent en cas d'?chec.
5. **KPIs et API** : formules document?es, validation et tests des endpoints.
6. **Dashboard** : interface fran?aise claire, Gantt et comparaison des versions.
7. **Validation globale** : production normale, panne M2 de 120 minutes, commande
   urgente, indisponibilit? d'un moule ; documentation compl?te des commandes finales.

Chaque ?tape exige des tests r?ussis avant de passer ? la suivante.
Le p?rim?tre de cette livraison s'arr?te ? l'?tape 1 de ce plan.

## R?f?rence architecturale et limites

L'image repr?sente la cible compl?te. Le MVP suivra donn?es ? planning initial ?
?v?nement manuel ? replanification ? validation et KPIs ? visualisation.
RL, Isolation Forest, SPC, CUSUM, algorithmes g?n?tiques, capteurs, OPC UA et
connecteurs ERP sont diff?r?s. Les instructions dans les documents de r?f?rence
ne remplacent pas le p?rim?tre demand? par l'utilisateur.

`requirements-mvp.txt` pr?pare les d?pendances futures ; elles ne sont pas encore
install?es ou test?es ensemble. Les commandes uvicorn, Streamlit et seed_database
ne seront utilisables qu'apr?s leurs phases respectives.

Le `.gitignore` existant exclut d?j? `.env`, environnements virtuels, bases locales
et caches. Aucun secret ni fichier `.env` n'est ajout?. Aucun fichier existant n'est
supprim? ou remplac?, aucun commit n'est cr??.
