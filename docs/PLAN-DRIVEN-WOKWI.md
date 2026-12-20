# Capteurs Wokwi pilotés par le planning

Ce replay lit une copie du planning accepté et du jumeau local, prépare un scénario Wokwi pour M1 à M4, puis transmet les mesures des capteurs virtuels à l'API via MQTT. Il ne modifie pas le planning et n'accepte aucune proposition automatiquement.

## Prérequis

- PostgreSQL est configuré et la base du projet est initialisée. Le lanceur peut redémarrer le conteneur existant `production-replanning-db`, l'API et le tableau de bord.
- Les dépendances Python du projet, PlatformIO et le CLI Wokwi sont installés. Le CLI doit être présent dans `outputs/wokwi-tools/wokwi-cli.exe`.
- `WOKWI_CLI_TOKEN` est configuré dans l'environnement ou dans le fichier local `.env`, sans être partagé ni commité. Le CLI est soumis aux conditions et quotas de Wokwi.
- Un planning valide et accepté correspond à la révision actuelle de l'usine. Après un événement, le planificateur doit calculer puis accepter une nouvelle référence si celle-ci est obsolète.
- Une connexion Internet vers Wokwi et le broker MQTT public est disponible. Seules les données synthétiques sont autorisées dans ce mode.

## Lancer sous PowerShell

Depuis la racine du projet, lancer une simulation normale de quatre minutes avec les profils distincts de M1 à M4.

```powershell
.\.venv\Scripts\python.exe scripts/start_wokwi.py
```

Le lanceur démarre au besoin le conteneur PostgreSQL existant, une API compatible et le tableau de bord. Il affiche les adresses locales et conserve les services après la simulation. Le navigateur Wokwi peut rester fermé. Le programme utilise le circuit local de `wokwi/four_machines/` et le service de simulation en ligne.

### Comparer les quatre presses

1. Ouvrir **Sources et capteurs simulés** puis cliquer sur **Actualiser les mesures**.
2. Dans **Dernières mesures Wokwi**, vérifier que M1 à M4 affichent la même minute. Le tableau retient pour chaque presse le dernier relevé du connecteur Wokwi parmi les 300 observations les plus récentes.
3. Choisir **Machine observée** puis **Mesures et EWMA** et activer **Afficher uniquement les mesures Wokwi**. La mesure la plus récente figure en haut du tableau. Les relevés Wokwi portent la source `IMPORTED` et un identifiant préfixé par `wokwi-`. Le générateur local utilise `SIMULATED`.
4. Consulter **Alertes et politique** et activer **Examiner l’arrêt**. Attendre la mesure de reprise si elle est prévue dans le scénario, puis vérifier la durée et [comparer EDD et ATC](SENSOR-PIPELINE.md#examiner-un-arrêt). La politique `REVIEW` laisse la création d'un événement au planificateur.

### Tester une surchauffe et un arrêt indépendants

Dans cette démonstration, M2 chauffe pendant les trois premières minutes. M3 s'arrête à la deuxième minute pendant une minute puis reprend si le planning le permet. Les conditions de M1 et M4 restent inchangées.

```powershell
.\.venv\Scripts\python.exe scripts/start_wokwi.py --minutes 4 --overheat M2:1:3 --failure M3:2:1
```

**Cette commande enregistre les mesures et les éventuelles alertes de démonstration dans la base configurée.** Elle conserve le planning accepté. Pour préparer les fichiers sans appeler Wokwi ou écrire des mesures, indiquer l'adresse de l'API locale en cours d'exécution.

```powershell
.\.venv\Scripts\python.exe scripts/run_plan_driven_wokwi.py --api http://127.0.0.1:18080/api --minutes 4 --overheat M2:1:3 --failure M3:2:1 --prepare-only
```

Les options suivantes fonctionnent avec les deux scripts.

| Option | Effet |
| --- | --- |
| `--minutes 4` | Entre 1 et 12 minutes simulées. Le lanceur utilise 4 minutes par défaut et le script de replay seul en utilise 8. |
| `--overheat M2` | Simule une perte de refroidissement sur M2 pendant toute la séquence active. |
| `--failure M3:2:1` | Force le signal d'arrêt de M3 à la deuxième minute de la séquence, pendant une minute. |
| `--seed 42` | Reproduit les fluctuations pour un même planning, les mêmes minutes et les mêmes réglages. |

L'état `running` vaut `true` en production, `false` pour une panne machine enregistrée et `null` en cas d'inactivité, de pause ou de fermeture : une absence de production ne signifie pas nécessairement une panne. `AUTO_STOP` est le mode par défaut ; une alerte déjà couverte par une indisponibilité enregistrée ne crée pas de doublon. Une panne capteur nouvelle et admissible peut créer un événement, mais aucun planning ne peut être accepté ou appliqué automatiquement. `--policy-mode REVIEW` rétablit la confirmation humaine pour les arrêts capteurs.

Le format est `MACHINE[:DÉBUT[:DURÉE]]`. Le début se compte à partir de 1 dans la commande, même si la première minute de l'usine est 34. La durée omise prolonge le défaut jusqu'à la fin du replay. Les options sont répétables. Deux défauts sur la même presse doivent occuper des intervalles distincts.

Les défauts s'appliquent uniquement pendant le réglage et la production. Les indisponibilités déjà enregistrées, les pauses et les fermetures restent prioritaires. Si aucun instant d'un défaut ne correspond à une activité planifiée, le lancement s'arrête avant la compilation. Les défauts de démonstration prennent fin avec la commande. Une nouvelle commande reconstruit l'état thermique à partir du planning et des indisponibilités enregistrées.

## Modèle des presses

Chaque capteur thermique virtuel suit sa propre courbe. Pour une référence de surveillance de 60 °C et une charge de 0,45, les températures de régime ci-dessous donnent les points d'équilibre du modèle. La chauffe et le refroidissement indiquent la fraction de l'écart à la cible corrigée chaque minute.

| Presse | Régime de référence | Chauffe | Refroidissement | Coefficient d'accélération X |
| --- | ---: | ---: | ---: | ---: |
| M1 | 59,28 °C | 18 % | 11 % | 0,021 g |
| M2 | 60,24 °C | 24 % | 14 % | 0,032 g |
| M3 | 59,76 °C | 15 % | 9 % | 0,026 g |
| M4 | 60,72 °C | 21 % | 12 % | 0,037 g |

- La charge combine la racine carrée du rapport quantité/capacité (45 %), la durée nominale du cycle du produit (35 %) et la vitesse de la presse (20 %). Le cycle et la vitesse sont rapportés à 1,5 et plafonnés à 1. Le réglage du moule utilise 55 % de la charge calculée.
- En activité, la cible varie de `1,25 × (charge − 0,45)` °C autour du régime. La veille régulée réduit la cible de 0,5 °C et un arrêt la réduit de 3 °C. Chaque mesure reçoit une fluctuation indépendante d'au plus 0,07 °C en activité et 0,025 °C au repos.
- L'accélération X est proportionnelle à `0,35 + charge`, avec une variation maximale de 5 %. Le modèle applique 35 % de cette amplitude à Y et 18 % à Z, en plus de la gravité. Au repos, les trois composantes dynamiques s'annulent.
- La surchauffe accélérée résorbe 65 % de l'écart par minute vers une cible de 6 °C au-dessus du seuil configuré, plafonnée à 125 °C. Avec le seuil par défaut de 80 °C, prévoir au moins deux minutes actives. Une alerte dépend de la valeur effectivement lue. La température peut rester élevée après la fin du défaut.
- Le signal `running` vaut `true` en réglage et en production, `false` pendant une panne enregistrée ou simulée et `null` en attente, en pause ou hors calendrier. L'arrêt simulé agit sur le contact virtuel de la presse concernée.

Ces paramètres décrivent une usine synthétique. Une utilisation industrielle demanderait des historiques de production et un étalonnage sur chaque presse. Les arrondis des capteurs peuvent donner deux valeurs identiques consécutives.

## Courant, vibration et production

La commande `scripts/start_wokwi.py` génère automatiquement les composants supplémentaires pour les quatre presses. Aucun fichier du simulateur en ligne ne doit être modifié. Le circuit fixe historique et le projet navigateur à un capteur restent indépendants.

| Champ MQTT et API | Origine dans la simulation | Interprétation |
|---|---|---|
| `current_a` | Lecture ADC1 d'un [potentiomètre Wokwi](https://docs.wokwi.com/parts/wokwi-potentiometer) par presse, sur GPIO 34, 35, 36 et 39 | Le signal simule un transducteur linéaire de 0 à 16 A. Il dépend de la charge et tombe à zéro à l'arrêt. |
| `vibration_mm_s` | Calcul de l'ESP32 à partir des trois axes du [MPU6050](https://docs.wokwi.com/parts/wokwi-mpu6050) | Estimation de vitesse efficace pour une sinusoïde synthétique de 12 Hz. Cette hypothèse limite son usage à la démonstration. |
| `produced_quantity` | Comptage des impulsions terminées sur les contacts virtuels GPIO 2, 12, 15 et 0 | Nombre de pièces terminées **pendant la minute**. Additionner les minutes pour obtenir un total. Une pièce est supposée par cycle. |
| `cycle_time_s` | Chronométrage des impulsions par l'ESP32 | Moyenne des durées actives des cycles terminés pendant la minute, en secondes de production simulées. Sans pièce terminée, le champ vaut `null`. |

Le simulateur encode l'amplitude de crête d'une vibration harmonique sur les axes du MPU6050. Le programme retire la gravité de Z puis estime la vitesse efficace en mm/s avec `1000 × norme(ax, ay, az − g) / (2π × 12 × √2)`. Une lecture instantanée sur une presse physique ne suffit pas pour une telle estimation sans connaître le signal vibratoire.

La durée nominale d'un cycle vaut `60 × minutes_par_unité / vitesse_machine`. Deux cycles successifs varient en sens opposé de 1 à 3 % pour conserver la durée du lot. Le modèle reporte les fractions de cycle entre les minutes. Une interruption suspend la progression. Le réglage et les pauses ne produisent aucune pièce. La quantité est plafonnée à celle de la commande. Une panne de démonstration peut laisser un lot incomplet à la fin du créneau. Seule une replanification peut prolonger ce créneau.

Les [scénarios Wokwi](https://docs.wokwi.com/wokwi-ci/automation-scenarios) rejouent chaque cycle achevé sous la forme d'une impulsion de 25 ms par seconde active. La durée mesurée par le microcontrôleur est donc celle d'une impulsion simulée. La plage prévue est de 2 à 200 secondes par cycle. Les quantités servent à la surveillance et ne modifient pas les commandes. Les anciennes lignes PostgreSQL conservent leurs champs manquants. Les nouvelles valeurs sont conservées dans le JSONB des mesures, sans migration.

## Exécution et contrôles

Le script lit le jumeau, la version acceptée du planning et les réglages de surveillance des flux importés. Il commence à la prochaine minute disponible commune aux quatre machines. Il calcule tout le scénario et compile le programme une seule fois, puis le découpe en sessions Wokwi de deux minutes au maximum. Les courbes thermiques et la durée des défauts se poursuivent d'une session à l'autre.

Le scénario pilote les composants virtuels. L'ESP32 publie sur quatre topics MQTT distincts. Les connecteurs locaux envoient les lectures à FastAPI. Après chaque session, le programme vérifie via l'API les valeurs de PostgreSQL. La machine, la minute, la quantité et l'état doivent correspondre exactement. Les tolérances sont de 0,07 °C, 0,005 m/s² par axe, 0,05 A, 0,05 mm/s et 0,25 s pour le cycle moyen.

Le dossier `outputs/wokwi-plan-driven/<identifiant>/` contient le scénario complet, les scénarios de chaque session et `replay-manifest.json`. Le manifeste conserve la révision, le planning, les profils, la graine, les défauts, le produit, la phase et la charge par minute. Il documente les **entrées** transmises au simulateur. Les résultats arrondis sont les **lectures** disponibles dans le tableau de bord.

Une minute de production correspond par défaut à dix secondes simulées dans Wokwi. La durée réelle dépend du service. Le script `run_plan_driven_wokwi.py` accepte `--seconds-per-minute` de 10 à 20 et utilise par défaut `http://127.0.0.1:8000/api`. En cas de déconnexion 1006 avant le démarrage, le programme réessaie une fois. Les quotas et délais du service restent applicables.

Le replay conserve l'horloge du jumeau. Si la révision, l'horloge ou le planning accepté change, il s'interrompt. Les mesures déjà enregistrées restent en base. Vérifier la dernière minute de chaque presse avant de relancer.
