# Circuit quatre capteurs pour le replay planifié

Ce circuit conserve les composants DS18B20, MPU6050 et interrupteurs, ainsi que
le mode `PLAN_DRIVEN` utilisé par `scripts/run_plan_driven_wokwi.py`. Il sert aux
replays de scénarios planifiés et au connecteur bridge historique.

Pour le sketch MQTT direct fourni par Maryam (topic `ipr-maryam-7391/machines/...`,
mesures toutes les deux secondes, défauts automatiques et commandes série), utiliser
le circuit sans capteurs [`../direct_mqtt`](../direct_mqtt). Le lanceur
[`scripts/run_wokwi_four_demo.py`](../../scripts/run_wokwi_four_demo.py) démarre ce
mode direct ; l’API s’abonne elle-même, sans bridge intermédiaire.
