#include <WiFi.h>
#include <PubSubClient.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <Wire.h>
#include <Adafruit_MPU6050.h>
#include <Adafruit_Sensor.h>

// Choisissez un identifiant unique et utilisez exactement le meme dans le connecteur.
const char* TOPIC = "ipr-demo/REMPLACER-PAR-ID-UNIQUE/temperature";
const char* BROKER = "broker.hivemq.com";
WiFiClient wifi;
PubSubClient mqtt(wifi);
OneWire oneWire(15);
DallasTemperature sensors(&oneWire);
Adafruit_MPU6050 mpu;
bool mpuReady = false;
const int MACHINE_PIN = 27;
unsigned long previous = 0;

void setup() {
  Serial.begin(115200);
  sensors.begin();
  pinMode(MACHINE_PIN, INPUT_PULLUP);
  mpuReady = mpu.begin();
  if (!mpuReady) Serial.println("MPU6050 indisponible : acceleration absente");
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
    char payload[220];
    bool running = digitalRead(MACHINE_PIN) == HIGH;
    if (mpuReady) {
      sensors_event_t acceleration, rotation, sensorTemperature;
      mpu.getEvent(&acceleration, &rotation, &sensorTemperature);
      snprintf(payload, sizeof(payload), "{\"temperature_c\":%.2f,\"acceleration_x_m_s2\":%.3f,\"acceleration_y_m_s2\":%.3f,\"acceleration_z_m_s2\":%.3f,\"running\":%s}",
               temperature, acceleration.acceleration.x, acceleration.acceleration.y,
               acceleration.acceleration.z, running ? "true" : "false");
    } else {
      snprintf(payload, sizeof(payload), "{\"temperature_c\":%.2f,\"running\":%s}", temperature, running ? "true" : "false");
    }
    if (mqtt.publish(TOPIC, payload, false)) Serial.println(payload);
    else Serial.println("Echec publication MQTT");
  }
}
