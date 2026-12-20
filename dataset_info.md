# Dataset de télémétrie industrielle

Le dataset est exporté depuis PostgreSQL par `scripts/export_dataset.py`. Une ligne représente une observation horodatée d’une machine. Les sources `WOKWI`, `GENERATOR`, `SIMULATED` et `IMPORTED` restent identifiées dans la colonne `source`.

| Colonne | Unité | Description |
|---|---|---|
| `accel_x` | m/s² | Accélération sur l’axe X; alias d’export de `acceleration_x_m_s2`. |
| `accel_y` | m/s² | Accélération sur l’axe Y; alias d’export de `acceleration_y_m_s2`. |
| `accel_z` | m/s² | Accélération sur l’axe Z, incluant la gravité terrestre (environ 9,81 m/s²). |
| `accel_amplitude` | m/s² | Amplitude dynamique, gravité retirée : `sqrt(accel_x² + accel_y² + (accel_z - 9.81)²)`. Calculée uniquement si les trois axes sont présents. |
| `current` | A | Courant électrique; alias d’export de `current_a`. |
| `pieces_per_min` | pièces/min | Cadence mesurée/calculée. En marche, `60 / cycle_time_s`; à l’arrêt, zéro. |

## Valeurs et règles

En régime normal, les valeurs Wokwi attendues sont environ 65 °C, 2 mm/s de vibration, 12 A, 30 s par cycle, 2 pièces/min et une accélération Z proche de 9,81 m/s²; l’accélération dynamique reste faible. L’acquisition Wokwi est d’une mesure par machine et par seconde.

Les seuils de détection configurables dans `config/wokwi.toml` sont : température ≥ 85 °C, vibration > 6 mm/s, courant > 16 A ou < 1 A si la machine tourne, amplitude dynamique > 3 m/s², production < 1,5 pièce/min si elle tourne. Les nouvelles métriques demandent deux anomalies consécutives; le retour à la normale est confirmé après trois mesures normales. Température, vibration et arrêt conservent leur confirmation existante.

| Scénario | Comportement attendu |
|---|---|
| Dérive thermique | Température en hausse progressive; les autres mesures évoluent légèrement avec la charge. |
| Vibration forte | Vibration et accélération dynamique augmentent; cycle plus long, cadence réduite et courant plus élevé. |
| Arrêt | `running=false`, courant proche de zéro, cadence zéro, vibration et accélération dynamique faibles; Z conserve la gravité. |

Les anciens messages MQTT sans les nouveaux champs restent valides. Les valeurs inconnues sont exportées comme champs CSV vides; elles ne sont pas remplacées par zéro. Pour les mesures d’accélération, l’amplitude n’est calculée que lorsque X, Y et Z sont tous disponibles. Les colonnes `fault_label` et `fault_id` identifient la vérité terrain des lignes `GENERATOR`; elles ne participent pas à la détection.
