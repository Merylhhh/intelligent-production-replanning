# Refonte du front

La section « Mise en page » décrit l’interface courante. Les premières passes sont conservées ci-dessous comme historique.

## Mise en page — 16 décembre 2026

- L’en-tête global est compact, sans grand bandeau violet ni compteur d’étapes. Le titre et le sous-titre sont à gauche, l’action de page à droite.
- Le parcours affiche seulement les étapes liées au flux de la vue : préparation, planification, surveillance ou perturbation. L’étape active est violette, les suivantes sont grises. Le lien « Étape suivante » reste en bas de page.
- Les liens du menu sont réduits à 33 px, avec des groupes plus compacts afin de montrer les douze entrées sans défilement sur un écran haut.
- Les vues suivent un ordre résumé → action → contenu → détails. L’accueil, les ressources, la planification, la surveillance, les capteurs, l’historique et les paramètres utilisent les cartes KPI réutilisables.
- Ordres de production affiche Total, En cours, En retard et Priorité élevée avant les vues, les filtres et le tableau. Les champs de recherche et filtres restent sur une ligne. Le bouton d’en-tête ouvre directement l’ajout d’ordre.
- Le projet ne définissait pas de niveau « priorité élevée ». La vue utilise le seuil d’affichage 8/10, cohérent avec l’échelle existante de 1 à 10 et le niveau 10 de l’ordre urgent. Ce regroupement ne change ni le modèle ni le calcul de priorité.
- Les couleurs de la passe précédente sont conservées. Aucune route backend, table ou fonctionnalité métier n’a été changée.

Vérification : tests/test_dashboard.py couvre les douze vues, la présence du CSS partagé, l’absence du grand bandeau/compteur et l’ordre des cartes ; 33 tests réussis. La suite rapide compte 146 tests réussis et 13 ignorés faute de TEST_DATABASE_URL. compileall et les contrôles de santé Streamlit/API réussissent. Le rendu a été vérifié avec AppTest sur chaque vue ; aucune capture navigateur pixel par pixel n’a été réalisée.

Fichiers modifiés pour cette mise en page : dashboard/assets/theme.css, dashboard/components/design.py, dashboard/components/presentation.py, dashboard/pages/overview.py, dashboard/pages/resources.py, dashboard/pages/planning.py, dashboard/pages/monitoring.py, dashboard/pages/sensors.py, dashboard/pages/history.py, dashboard/pages/settings.py, tests/test_dashboard.py, docs/refonte_front.md.

## Deuxième passe visuelle — 16 décembre 2026

### Diagnostic

Le point d’entrée servi est dashboard/app.py, qui appelle les vues de dashboard/pages/ et install_design() depuis dashboard/components/design.py. Le changement précédent avait réordonné les groupes de navigation, mais le thème Streamlit et la feuille CSS intégrée dans design.py conservaient la palette marine/bleue. Des couleurs supplémentaires étaient aussi écrites directement dans charts.py (axes, indisponibilités et Gantt) et presentation.py (cellules de statut). Le processus Streamlit étant resté en mémoire, le thème défini dans .streamlit/config.toml ne pouvait de toute façon pas changer sans redémarrage.

### Nouveau design

- .streamlit/config.toml utilise maintenant le violet #6D28D9, le fond #F5F7FB, les cartes blanches et le texte #1F2937.
- dashboard/assets/theme.css est la feuille commune chargée par install_design() sur chaque page. Elle redessine le fond, le menu latéral sombre, les groupes et liens actifs, le bandeau de page, la progression, les cartes, boutons, champs, onglets, tableaux et messages.
- Les composants et graphiques Plotly utilisent les tokens centralisés dans design.py. Les couleurs directement écrites dans les axes, statuts et Gantt ont été remplacées par ces tokens.
- Les logos locaux ont été recolorés pour rester lisibles sur le menu latéral sombre.
- Le tableau de bord est maintenant ordonné ainsi : bandeau d’accueil, contexte de simulation, KPI avec icônes, alertes et action à faire, planning Gantt, état des ressources, ordres, historique et événements.
- Le point d’entrée garde les six groupes de navigation réorganisés de la passe précédente ; toutes les vues passent par le même thème.

### Vérification de cette passe

- tests/test_dashboard.py : 32 réussis. Les douze vues sont rendues par AppTest et vérifient la présence du bandeau et de la palette commune.
- .\.venv\Scripts\python.exe -m compileall -q dashboard : réussi.
- Streamlit redémarré sur le port 8501 après la modification de .streamlit/config.toml ; /_stcore/health répond 200.
- L’API reste joignable sur le port 8000 et retourne une connexion PostgreSQL saine.
- Les fichiers du backend et les schémas/base de données n’ont pas été modifiés.

Fichiers de cette passe : .streamlit/config.toml, dashboard/assets/theme.css, dashboard/assets/brand.svg, dashboard/assets/mark.svg, dashboard/components/design.py, dashboard/components/charts.py, dashboard/components/presentation.py, dashboard/pages/overview.py, tests/test_dashboard.py.

## Changements

- Navigation réorganisée selon l’ordre d’utilisation demandé : Accueil, Préparer, Planifier, Surveiller, Réagir et Espace de travail.
- Progression commune sur les douze vues, liens « Étape suivante » et appels à l’action lorsque la page attend une étape préalable.
- Les liens « Étape suivante » sont placés en bas des vues et n’apparaissent pour les étapes de validation/replanification qu’après une décision enregistrée.
- Le tableau de bord propose une action suivante calculée uniquement à partir du planning courant et des événements renvoyés par l’API.
- L’événement sélectionné et l’identifiant de proposition restent dans la session pendant la navigation. La page de replanification reprend l’événement sélectionné précédemment.
- Les décisions d’acceptation/rejet et les imports CSV/JSON demandent une confirmation visible avant l’appel API. Les actions métier restent exécutées par les routes existantes.
- Les styles partagés déjà présents (fond clair, bleu d’action, statuts colorés, cartes, tableaux et graphiques) sont conservés et utilisés comme langage commun. Les réglages détaillés du solveur et les preuves de détection restent repliés.
- Les écrans métier et leur vocabulaire français sont conservés ; aucune donnée ou fonctionnalité serveur n’a été ajoutée.

## Raisons et choix

- Les groupes du menu suivent le parcours fourni sans changer les vues sous-jacentes ni les contrats backend.
- La progression est représentée par l’ordre stable du parcours. Elle indique la position dans le flux, pas un état d’achèvement métier : les étapes peuvent être revisitées.
- « Étape suivante » ouvre la page suivante. Les identifiants de proposition et d’événement sont conservés en `st.session_state`, sans recopier l’état de l’usine.
- Une case de confirmation précède les mutations d’acceptation, de rejet ou d’import. Le formulaire d’ajout d’ordre demande également confirmation puisqu’il utilise la route d’import existante.
- Les boutons d’action sur les pages d’état vide orientent vers l’étape qui permet de débloquer la suite.

## Fichiers concernés

- `dashboard/app.py` : menu, ordre des groupes et objets `st.Page` partagés.
- `dashboard/components/design.py` : progression, liens de parcours et styles partagés.
- `dashboard/pages/overview.py` : bloc « À faire ensuite » fondé sur les données API.
- `dashboard/pages/planning.py` : reprise de l’événement sélectionné, confirmation de décision et orientation des états vides.
- `dashboard/pages/history.py` et `dashboard/pages/settings.py` : progression en pied de page.
- `dashboard/pages/resources.py` : confirmation avant ajout/import de commandes.
- `dashboard/pages/sensors.py` : confirmation avant import JSON.
- `tests/test_dashboard.py` : scénarios UI adaptés aux confirmations explicites.

## Comment vérifier

Depuis la racine du dépôt, avec l’environnement virtuel du projet :

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
.\.venv\Scripts\python.exe -m pytest tests\test_dashboard.py -q
.\.venv\Scripts\python.exe -m pytest -q --ignore=tests/test_optimizer.py --ignore=tests/test_postgres.py
```

Les tests UI vérifient chaque étape avec un double HTTP isolé : préparation/ajout d’ordre, génération, comparaison, décision, déclaration d’événement, replanification, simulation et conservation des sélections. Pour une recette manuelle, suivre le parcours nominal (Ordres → Machines → Moules → Planning → Comparaison → Validation) et le parcours perturbation (Sources/capteurs → Surveillance/événement → Replanification → comparaison A/B → SimPy → décision). Les tests UI ne modifient pas la base de production.

## Limites de vérification

La progression est un guide de navigation, pas une validation automatique des ressources ni un verrou empêchant de sauter une page. Les capacités non exposées par l’API restent indisponibles dans le front. Vérification effectuée : `tests/test_dashboard.py` (32 réussis) et suite rapide (145 réussis, 13 ignorés car `TEST_DATABASE_URL` n’est pas configurée). Le serveur Streamlit a répondu `200 /_stcore/health`. Le backend local n’était pas démarré ; les deux parcours n’ont donc pas été joués sur une base réelle. Les tests PostgreSQL et CP-SAT ne sont pas validés par cette vérification.
