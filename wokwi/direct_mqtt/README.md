# Wokwi direct MQTT

Le projet ESP32 fourni par Mounim publie une mesure par presse et par seconde sur
`ipr-mounim-7391/machines/+/metrics` via HiveMQ. Les quatre presses sont simulées par le sketch.
Pour démarrer depuis la racine du projet sous PowerShell, exécuter la commande suivante.

```powershell
.\.venv\Scripts\python.exe scripts/start_wokwi.py --direct
```

Le [guide de pilotage](../../docs/PILOTAGE.md) décrit les modes CLI et navigateur, le câblage logiciel, les seuils et l’essai de rejet.
