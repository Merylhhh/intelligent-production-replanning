# Partager les mesures de capteurs

## Export PostgreSQL vers CSV

Depuis la racine du projet, après configuration de `.env` et migration de la base :

```powershell
.\.venv\Scripts\python.exe scripts/export_dataset.py
```

Le fichier par défaut est `data/exports/sensor_readings.csv`. Pour choisir un chemin :

```powershell
.\.venv\Scripts\python.exe scripts/export_dataset.py --output data/exports/equipe_ml.csv
```

L’export est en lecture seule et comprend les mesures historiques et nouvelles, la source, les informations de détection et les colonnes `accel_x`, `accel_y`, `accel_z`, `accel_amplitude`, `current` et `pieces_per_min`. Les valeurs absentes restent vides pour que les outils ML/RL puissent les distinguer de zéro. Les deux formes de nommage d’accélération/courant sont conservées pour compatibilité (`accel_x` et `acceleration_x_m_s2`; `current` et `current_a`).

Les formules, seuils, unités, scénarios et règles de rétrocompatibilité sont détaillés dans [dataset_info.md](../dataset_info.md) et [simulateur.md](simulateur.md).
