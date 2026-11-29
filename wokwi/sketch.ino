#include <WiFi.h>
#include <PubSubClient.h>
#include <OneWire.h>
#include <DallasTemperature.h>

// Choisissez un identifiant unique et utilisez exactement le meme dans le connecteur.
const char* TOPIC = "ipr-demo/REMPLACER-PAR-ID-UNIQUE/temperature";
const char* BROKER = "broker.hivemq.com";
WiFiClient wifi;
PubSubClient mqtt(wifi);
OneWire oneWire(15);
DallasTemperature sensors(&oneWire);
unsigned long previous = 0;

void setup() {
  Serial.begin(115200);
  sensors.begin();
  WiFi.begin("Wokwi-GUEST", "", 6);
  while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print('.'); }
  mqtt.setServer(BROKER, 1883);
  Serial.println("\nWiFi connecte. En attente MQTT.");
}

void loop() {
  if (!mqtt.connected()) {
    String id = "wokwi-ipr-" + String((uint32_t)esp_random(), HEX);
    if (!mqtt.connect(id.c_str())) { Serial.println("MQTT indisponible, nouvel essai dans 5 s"); delay(5000); return; }
    Serial.println("MQTT connecte");
  }
  mqtt.loop();
  if (millis() - previous >= 10000) {
    previous = millis();
    sensors.requestTemperatures();
    float temperature = sensors.getTempCByIndex(0);
    if (temperature == DEVICE_DISCONNECTED_C || temperature < -50 || temperature > 125) {
      Serial.println("Capteur invalide ou deconnecte"); return;
    }
    char payload[64];
    snprintf(payload, sizeof(payload), "{\"temperature_c\":%.2f}", temperature);
    if (mqtt.publish(TOPIC, payload, false)) Serial.println(payload);
    else Serial.println("Echec publication MQTT");
  }
}
