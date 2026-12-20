# Wokwi direct MQTT (sketch fourni par Maryam)

Ce circuit ESP32 sans composants externes publie quatre mesures synthétiques toutes
les deux secondes sur `broker.hivemq.com:1883` :

```text
ipr-maryam-7391/machines/M1/metrics
ipr-maryam-7391/machines/M2/metrics
ipr-maryam-7391/machines/M3/metrics
ipr-maryam-7391/machines/M4/metrics
```

Le JSON contient `machine`, `temperature`, `vibration`, `cycle_time` et `running`,
au format accepté par le backend. En mode automatique, le sketch produit environ
30 secondes de valeurs normales, puis 20 secondes d’un défaut tiré au hasard
(thermique, vibration ou arrêt), avant le retour à la normale. Les commandes série
permettent de choisir `t2`, `v3`, `s1`, `n` (normal) et `a` (automatique).

Le firmware utilise des valeurs simulées et doit rester sur un broker de test public.
L’API locale s’abonne directement ; ne lancer aucun bridge en parallèle.

Pour reconstruire et lancer depuis la racine du dépôt :

```powershell
.\.venv\Scripts\python.exe scripts\run_wokwi_four_demo.py --timeout-ms 280000
```

Le launcher lit `WOKWI_CLI_TOKEN` depuis l’environnement ou `.env`, met à jour la
copie locale et compile le firmware. Le projet Wokwi ouvert dans un navigateur doit
être mis à jour séparément avec ce `sketch.ino` et `diagram.json`.
