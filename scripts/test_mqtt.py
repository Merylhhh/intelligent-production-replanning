"""Écoute MQTT Wokwi pendant 20 s pour vérifier le broker, le port et le topic."""
from __future__ import annotations

import argparse
import json
import logging
from pathlib import Path
import sys
import threading
import time
import uuid

import paho.mqtt.client as mqtt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.wokwi import load_wokwi_config


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=int, default=20, help="Durée d'écoute (défaut : 20 s)")
    parser.add_argument("--publish-normal", action="store_true",
                        help="Publier 3 mesures normales de test vers M1 en fin d'écoute")
    args = parser.parse_args()
    cfg = load_wokwi_config()["mqtt"]
    connected = threading.Event()
    subscribed = threading.Event()
    finished = threading.Event()
    stopping = threading.Event()
    messages: list[tuple[str, str]] = []
    failures: list[str] = []
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                         client_id=f"ipr-wokwi-test-{uuid.uuid4().hex[:8]}")
    client.reconnect_delay_set(min_delay=1, max_delay=5)

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            print(f"CONNEXION OK {cfg['host']}:{cfg['port']}")
            result, mid = client.subscribe(cfg["topic"], qos=0)
            if result != mqtt.MQTT_ERR_SUCCESS:
                failures.append(f"Échec de subscribe() : code {result}")
                finished.set()
            else:
                print(f"ABONNEMENT demandé {cfg['topic']} (mid={mid})")
                connected.set()
        else:
            failures.append(f"Connexion refusée : {reason_code}")
            print(f"CONNEXION REFUSÉE {reason_code}")
            finished.set()

    def on_connect_fail(client, userdata):
        failures.append(f"Échec de connexion TCP/DNS vers {cfg['host']}:{cfg['port']}")
        print("ÉCHEC CONNEXION TCP/DNS — broker/port inaccessible depuis ce réseau")

    def on_subscribe(client, userdata, mid, reason_codes, properties):
        if any(getattr(code, "is_failure", False) for code in reason_codes):
            failures.append(f"Abonnement refusé : {reason_codes}")
            print(f"ABONNEMENT REFUSÉ {reason_codes}")
            finished.set()
        else:
            print(f"ABONNEMENT CONFIRMÉ {reason_codes}")
            subscribed.set()

    def on_message(client, userdata, message):
        content = message.payload.decode("utf-8", errors="replace")
        messages.append((message.topic, content))
        try:
            parsed = json.loads(content)
            print(f"MESSAGE {message.topic} {json.dumps(parsed, ensure_ascii=False)}")
        except json.JSONDecodeError:
            print(f"MESSAGE {message.topic} {content}")

    def on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
        if reason_code != 0 and not stopping.is_set():
            failures.append(f"Déconnexion MQTT : {reason_code}")
            print(f"DÉCONNEXION {reason_code}")

    client.on_connect = on_connect
    client.on_connect_fail = on_connect_fail
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    client.on_disconnect = on_disconnect

    print(f"Écoute {args.seconds}s · {cfg['host']}:{cfg['port']} · {cfg['topic']}")
    client.connect_async(cfg["host"], cfg["port"], keepalive=30)
    client.loop_start()
    deadline = time.monotonic() + args.seconds
    if args.publish_normal:
        send_at = deadline - 6
        while time.monotonic() < send_at and not finished.wait(timeout=0.2):
            pass
        if not subscribed.wait(timeout=5):
            failures.append("Impossible de publier le test avant confirmation de l’abonnement")
        else:
            sample = {"machine":"M1", "temperature":65.3, "vibration":2.0,
                      "cycle_time":30.1, "running":True}
            sample_topic = cfg["topic"].replace("+", "M1", 1)
            for index in range(3):
                info = client.publish(sample_topic,
                                      json.dumps(sample,separators=(",",":")), qos=0, retain=False)
                if info.rc != mqtt.MQTT_ERR_SUCCESS:
                    failures.append(f"Publication de test refusée : code {info.rc}")
                else:
                    print(f"TEST PUBLIÉ M1 mesure {index+1}/3")
                time.sleep(2)
    while time.monotonic() < deadline and not finished.wait(timeout=0.2):
        pass
    stopping.set()
    client.disconnect()
    client.loop_stop()
    print(f"RÉSULTAT : {len(messages)} message(s) reçu(s) en {args.seconds}s")
    for failure in failures:
        print(f"ERREUR : {failure}")
    return 0 if connected.is_set() and not failures else 1


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    raise SystemExit(main())
