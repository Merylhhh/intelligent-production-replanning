# Circuit quatre capteurs pour le replay planifié

Ce circuit conserve les composants DS18B20, MPU6050 et interrupteurs, ainsi que
le mode `PLAN_DRIVEN` utilisé par `scripts/run_plan_driven_wokwi.py`. Il sert aux
replays de scénarios planifiés et au connecteur bridge historique.

For all nine metrics, run `scripts/start_wokwi.py` from the repository root.
The [plan-driven replay](../../docs/PLAN-DRIVEN-WOKWI.md) generates the ADC inputs
and cycle contacts and builds the ESP32 firmware with `PLAN_DRIVEN` enabled.
The dashboard reports simulated current, estimated vibration velocity, completed
parts per minute and mean active cycle time alongside temperature, acceleration
and machine state.

## Legacy fixed scenario

This is a separate prototype; it does not modify the existing M2 browser project.
One simulated ESP32 reads four independent DS18B20 sensors, four MPU6050 sensors
and four switches, then publishes to `PREFIX/M1` through `PREFIX/M4`. Temperature
and acceleration are Wokwi sensor values, not randomly generated firmware values.
Switches represent machine-state signals. Current and vibration velocity are absent.
MPU6050 acceleration in m/s² includes gravity and is not vibration velocity in mm/s.

Pour le sketch MQTT direct fourni par Maryam (topic `ipr-maryam-7391/machines/...`,
mesures toutes les deux secondes, défauts automatiques et commandes série), utiliser
le circuit sans capteurs [`../direct_mqtt`](../direct_mqtt). Le lanceur
[`scripts/run_wokwi_four_demo.py`](../../scripts/run_wokwi_four_demo.py) démarre ce
mode direct ; l’API s’abonne elle-même, sans bridge intermédiaire.
