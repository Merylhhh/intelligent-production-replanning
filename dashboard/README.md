# Interface Streamlit

Lancement depuis la racine :

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py
```

La navigation de `app.py` expose onze pages, réparties dans `pages/overview.py`,
`resources.py`, `planning.py`, `monitoring.py`, `history.py` et `settings.py`.
Le système visuel se trouve dans `components/design.py`, les transformations
d’affichage dans `presentation.py`, et les graphiques Plotly dans `charts.py`.
Les SVG locaux de `assets/` fournissent le logo, sans téléchargement externe.

Le client HTTP de `components/client.py` reste l’unique accès au backend. Les modèles,
API, règles industrielles et connexions PostgreSQL ne sont pas modifiés par la refonte.
L’ancien `pages/screens.py` est conservé, mais n’est plus le point de navigation actif.

Après cette refonte, redémarrer le processus Streamlit une fois (Ctrl+C, puis la
commande ci-dessus) pour évacuer les anciens modules Python restés en mémoire.
Le backend n’a pas besoin d’être redémarré pour charger le design.

Guide, périmètre et vérifications : [docs/REFONTE-UI.md](../docs/REFONTE-UI.md).
