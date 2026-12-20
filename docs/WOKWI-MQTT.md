# Capteur de température Wokwi et connecteur MQTT

Le prototype utilise un DS18B20, un MPU6050 et un interrupteur **simulés** avec un ESP32 virtuel :

`Wokwi → broker MQTT public → connecteur Python local → FastAPI → PostgreSQL → EWMA / alertes → Streamlit`.

## Configuration Wokwi actuelle

Pour le contrat à quatre machines avec les champs `machine`, `temperature`,
`vibration`, `cycle_time` et `running`, l’API s’abonne elle-même à
`ipr-maryam-7391/machines/+/metrics`. Aucun bridge séparé n’est nécessaire.
Le broker, les alias, les seuils, les états des cartes et les étapes de lancement
sont décrits dans le guide actuel [simulateur.md](simulateur.md). Les instructions
ci-dessous correspondent à l’ancien prototype à une machine et à son ancien topic.

Il ne connecte aucun capteur physique. Le MPU6050 fournit une accélération en m/s²,
pas une vitesse vibratoire en mm/s. Le commutateur représente un état marche/arrêt.
Courant et vitesse vibratoire restent absents (`null`), pas inventés. Une température élevée ne crée pas une
panne automatiquement. La politique `REVIEW` exige une décision humaine.

## Préparation locale

Dans PowerShell, depuis la racine du projet :

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe scripts/seed_database.py
```

Démarrer PostgreSQL, puis l'API et Streamlit dans deux terminaux différents :

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard/app.py --server.address 127.0.0.1
```

Vérifier `http://127.0.0.1:8000/api/health` avant de continuer. Un planning accepté
permet d'examiner l'impact d'un événement ; il n'est pas requis pour enregistrer la température.

## Préparer le circuit en ligne

1. Ouvrir https://wokwi.com et créer un projet ESP32 Arduino. Le plan gratuit
   Community concerne les projets open source et rend les projets publics.
2. Copier le contenu de `wokwi/sketch.ino` dans `sketch.ino`, puis celui de
   `wokwi/diagram.json` dans `diagram.json`.
3. Ajouter un fichier `libraries.txt` et y copier le contenu de `wokwi/libraries.txt`
   si l'éditeur n'en présente pas encore. Il installe les bibliothèques listées pour MQTT,
   DS18B20 et MPU6050.
4. Dans `sketch.ino`, remplacer `REMPLACER-PAR-ID-UNIQUE` par une chaîne aléatoire
   propre à la démonstration (lettres/chiffres, pas un mot de passe). Noter le topic
   complet. Ce topic est public et ne protège pas les messages.
5. Dans un troisième terminal local, démarrer le connecteur avec le même topic :

```powershell
.\.venv\Scripts\python.exe scripts/wokwi_mqtt_bridge.py --topic ipr-demo/VOTRE-ID/temperature --machine M2
```

6. Lancer la simulation Wokwi, puis attendre `MQTT connecte` et une publication
   dans le moniteur série. Le connecteur affiche la température enregistrée.
7. Dans le tableau de bord, ouvrir **Sources et capteurs simulés**, sélectionner
   M2 et consulter **Mesures et EWMA**. Actualiser la page si nécessaire.
8. Cliquer sur le commutateur de la machine dans Wokwi pour signaler `running=false`.
   Vérifier **Alertes et politique** : si le planning accepté comporte une opération
   touchée, l'événement `MACHINE_DOWN` est créé automatiquement. Le DS18B20 peut
   aussi produire une alerte thermique, mais celle-ci reste à confirmer humainement.
   Arrêter le connecteur avec Ctrl+C à la fin.

Le MPU6050 fournit X, Y et Z en m/s², y compris la gravité ; il ne mesure pas
directement les mm/s. Le commutateur représente l'état machine : non relié à la
masse = marche, relié à la masse = arrêt. Les lectures sont automatiques, mais
les valeurs des composants restent réglées par l'utilisateur dans le navigateur.
Le connecteur MQTT utilise `AUTO_STOP` par défaut : un message `running=false`
crée automatiquement un événement `MACHINE_DOWN` uniquement si un planning accepté
est appliqué, qu'une opération de cette machine chevauche l'arrêt estimé et qu'aucune
indisponibilité ou perturbation obsolète ne bloque la décision. La durée estimée
provient de `stop_minutes` (120 minutes par défaut), pas d'une durée mesurée.
Pour conserver l'examen manuel, lancer le connecteur avec `--policy-mode REVIEW`.
Une alerte thermique ou EWMA n'est jamais convertie automatiquement en panne.
L'événement peut rendre le planning appliqué obsolète : il faut ensuite générer,
comparer et accepter ou rejeter humainement le nouveau planning. Aucun planning
n'est appliqué automatiquement.

Le replay planifié (`scripts/run_plan_driven_wokwi.py`) utilise aussi `AUTO_STOP` par
défaut. Ses valeurs `running=false` représentent une panne déjà enregistrée dans le
planning et les indisponibilités, donc l'API évite de créer un événement en double.
Pour tester des arrêts capteur sur les quatre machines, lancer le scénario fixe avec
`scripts/run_wokwi_four_demo.py` ; il peut aussi être lancé en mode `REVIEW` avec
`--policy-mode REVIEW`.

Chaque publication acceptée avance d'une minute **simulée**, même si les envois
sont espacés de 10 secondes réelles. Le connecteur reprend après la dernière
observation IMPORTED de la machine, en tenant compte de l'horloge de l'usine.
Il ne change pas directement l'horloge de production. Un horizon atteint bloque
l'ingestion ; les messages trop rapprochés et les messages MQTT retenus sont ignorés.
Les messages perdus pendant une déconnexion ne sont pas remis en file.

Le connecteur accepte aussi `vibration_mm_s`, `current_a`, `running`, `cycle_time_s`
et `produced_quantity` si la source les fournit. Le [replay des quatre presses](PLAN-DRIVEN-WOKWI.md)
utilise ces champs et les trois axes d'accélération. Le cycle moyen est vide
lorsqu'aucune pièce ne se termine pendant la minute.
L'application stocke et affiche vibration et courant ; elle ne dispose pas encore
de détecteur vibratoire ou électrique. Les indicateurs de planning, comme le retard
et l'utilisation des machines, sont calculés à partir du planning, pas des capteurs.

## Limites et sécurité

- Le broker `broker.hivemq.com:1883` est public et non chiffré ; toute personne peut
  publier ou lire un topic. Le topic aléatoire évite seulement les collisions.
  Utiliser uniquement des données synthétiques, sans secret ni données industrielles.
- Ne pas exposer l'API locale sur Internet. Ce prototype ne vérifie pas l'identité
  du simulateur ; il ne convient pas à la production. Pour une installation réelle,
  prévoir un broker privé, TLS, authentification, contrôle d'accès et reconnexion fiable.
- Les seuils de détection sont fictifs. Une alerte thermique n'est pas une preuve
  de panne. La connexion MQTT seule ne rend pas le flux fiable ou industriel.
- La disponibilité du service public et les conditions de gratuité peuvent changer.
  Tester le parcours avant une présentation et prévoir le générateur local en secours.
- Les flux `IMPORTED` sont partagés avec les imports manuels pour une machine. Le
  connecteur reprend la configuration EWMA existante et la chronologie du flux.

Références : https://wokwi.com/pricing ; https://docs.wokwi.com/guides/esp32-wifi ;
https://docs.wokwi.com/parts/wokwi-ds18b20 ; https://www.hivemq.com/mqtt/public-mqtt-broker/.
