// Four simulated machines. Each reading comes from its own Wokwi components.
#include <WiFi.h>
#include <PubSubClient.h>
#include <Wire.h>
#include <OneWire.h>
#include <DallasTemperature.h>
#include <Adafruit_MPU6050.h>
#include <Adafruit_Sensor.h>
#include <math.h>

// Direct mode publishes the API contract. PLAN_DRIVEN retains its legacy bridge format.
#ifdef PLAN_DRIVEN
const char* TOPIC_PREFIX = "ipr-demo/REMPLACER-PAR-ID-UNIQUE";
#else
const char* TOPIC_PREFIX = "ipr-maryam-7391/machines";
#endif
const char* MACHINE_IDS[] = {"M1", "M2", "M3", "M4"};
const int SWITCH_PINS[] = {13, 14, 25, 27};
#ifndef SAMPLE_INTERVAL_MS
#define SAMPLE_INTERVAL_MS 2000
#endif
const unsigned long INTERVAL_MS = SAMPLE_INTERVAL_MS;
#ifdef PLAN_DRIVEN
const int KNOWN_PINS[] = {32, 33, 26, 4};
const int CURRENT_PINS[] = {34, 35, 36, 39};
const int CYCLE_PINS[] = {2, 12, 15, 0};
bool sampleReady = false;

struct CycleContact {
  bool closed = false;
  uint32_t start = 0;
  uint32_t activeMs = 0;
  unsigned int count = 0;

  void poll(int pin) {
    bool pressed = digitalRead(pin) == LOW;
    if (pressed == closed) return;
    closed = pressed;
    if (pressed) {
      start = millis();
    } else {
      activeMs += millis() - start;
      ++count;
    }
  }
};
CycleContact contacts[4];
#endif

WiFiClient wifi;
PubSubClient mqtt(wifi);
TwoWire secondBus = TwoWire(1);
OneWire wire1(18), wire2(19), wire3(23), wire4(5);
DallasTemperature sensor1(&wire1), sensor2(&wire2), sensor3(&wire3), sensor4(&wire4);
DallasTemperature* temperatures[] = {&sensor1, &sensor2, &sensor3, &sensor4};
Adafruit_MPU6050 imus[4];
bool imuReady[4];
unsigned long previous = 0;
bool firstSample = true;
unsigned long sampleIndex = 0;

void setup() {
  Serial.begin(115200);
  Wire.begin(21, 22);
  secondBus.begin(16, 17);
  for (int i = 0; i < 4; i++) {
    pinMode(SWITCH_PINS[i], INPUT_PULLUP);
#ifdef PLAN_DRIVEN
    pinMode(KNOWN_PINS[i], INPUT_PULLUP);
    pinMode(CYCLE_PINS[i], INPUT_PULLUP);
    pinMode(CURRENT_PINS[i], INPUT);
#endif
    temperatures[i]->begin();
    TwoWire* bus = i < 2 ? &Wire : &secondBus;
    uint8_t address = i % 2 == 0 ? 0x68 : 0x69;
    imuReady[i] = imus[i].begin(address, bus);
    if (!imuReady[i]) { Serial.print(MACHINE_IDS[i]); Serial.println(": MPU6050 absent"); }
  }
  WiFi.begin("Wokwi-GUEST", "", 6);
  while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print('.'); }
  mqtt.setServer("broker.hivemq.com", 1883);
  mqtt.setBufferSize(512);
  Serial.println("\nWiFi connected; virtual sensor inputs only.");
}

void loop() {
  if (!mqtt.connected()) {
    String clientId = "wokwi-ipr-" + String((uint32_t)esp_random(), HEX);
    if (!mqtt.connect(clientId.c_str())) { delay(5000); return; }
    Serial.println("MQTT connected");
  }
  mqtt.loop();
#ifdef PLAN_DRIVEN
  for (int i = 0; i < 4; ++i) contacts[i].poll(CYCLE_PINS[i]);
  while (Serial.available()) {
    int command = Serial.read();
    if (command == 'S' || command == 'N') sampleReady = true;
  }
  if (!sampleReady) { delay(1); return; }
#endif
  if (!firstSample && millis() - previous < INTERVAL_MS) { delay(10); return; }
  firstSample = false;
  previous = millis();
#ifdef PLAN_DRIVEN
  sampleReady = false;
#endif
  for (int i = 0; i < 4; i++) {
    temperatures[i]->requestTemperatures();
    float temp = temperatures[i]->getTempCByIndex(0);
    if (temp == DEVICE_DISCONNECTED_C || temp < -50 || temp > 125) {
      Serial.print(MACHINE_IDS[i]); Serial.println(": temperature sensor unavailable");
      continue;
    }
    const bool running = digitalRead(SWITCH_PINS[i]) == HIGH;
#ifdef PLAN_DRIVEN
    const char* runningValue = digitalRead(KNOWN_PINS[i]) == LOW ? (running ? "true" : "false") : "null";
#else
    const char* runningValue = running ? "true" : "false";
#endif
    char payload[384];
    float vibration = 2.0f;
    if (imuReady[i]) {
      sensors_event_t acceleration, rotation, sensorTemp;
      imus[i].getEvent(&acceleration, &rotation, &sensorTemp);
#ifdef PLAN_DRIVEN
      // Virtual drive-current transducer on ADC1, and peak acceleration
      // of a single sinusoid. Remove the static gravity component on Z.
      float amps = analogRead(CURRENT_PINS[i]) * CURRENT_FULL_SCALE_A / 4095.0f;
      float x = acceleration.acceleration.x, y = acceleration.acceleration.y;
      float z = acceleration.acceleration.z - SENSORS_GRAVITY_STANDARD;
      float velocity = 1000.0f * sqrtf(x*x + y*y + z*z) / (2 * PI * VIBRATION_HZ * sqrtf(2));
      CycleContact &contact = contacts[i];
      char cycle[24] = "null";
      if (contact.count) {
        snprintf(cycle, sizeof(cycle), "%.2f", contact.activeMs / (float)(contact.count * PULSE_MS_PER_SECOND));
      }
      snprintf(payload, sizeof(payload),
               "{\"sample_index\":%lu,\"temperature_c\":%.2f,\"acceleration_x_m_s2\":%.3f,"
               "\"acceleration_y_m_s2\":%.3f,\"acceleration_z_m_s2\":%.3f,\"running\":%s,"
               "\"vibration_mm_s\":%.3f,\"current_a\":%.3f,\"cycle_time_s\":%s,\"produced_quantity\":%u}",
               sampleIndex, temp, x, y, acceleration.acceleration.z, runningValue,
               velocity, amps, cycle, contact.count);
#else
      // Legacy scenario vibration is an illustrative severity, not a physical
      // conversion from acceleration to velocity.
      vibration = 2.0f + fabsf(acceleration.acceleration.x) * 40.0f;
      snprintf(payload, sizeof(payload), "{\"sample_index\":%lu,\"temperature_c\":%.2f,\"acceleration_x_m_s2\":%.3f,\"acceleration_y_m_s2\":%.3f,\"acceleration_z_m_s2\":%.3f,\"running\":%s}",
               sampleIndex, temp, acceleration.acceleration.x, acceleration.acceleration.y,
               acceleration.acceleration.z, runningValue);
#endif
    } else {
#ifdef PLAN_DRIVEN
      snprintf(payload, sizeof(payload), "{\"sample_index\":%lu,\"temperature_c\":%.2f,\"running\":%s}", sampleIndex, temp, runningValue);
#endif
    }
#ifndef PLAN_DRIVEN
    const float cycleTime = running ? 30.1f + (vibration > 6.0f ? (vibration - 6.0f) * 2.0f : 0.0f) : 0.0f;
    if (!running) vibration = 0.0f;
    snprintf(payload, sizeof(payload), "{\"machine\":\"%s\",\"temperature\":%.2f,\"vibration\":%.2f,\"cycle_time\":%.2f,\"running\":%s}",
             MACHINE_IDS[i], temp, vibration, cycleTime, running ? "true" : "false");
#endif
#ifdef PLAN_DRIVEN
    String topic = String(TOPIC_PREFIX) + "/" + MACHINE_IDS[i];
#else
    String topic = String(TOPIC_PREFIX) + "/" + MACHINE_IDS[i] + "/metrics";
#endif
    if (mqtt.publish(topic.c_str(), payload, false)) {
      Serial.print(MACHINE_IDS[i]); Serial.print(" "); Serial.println(payload);
    } else { Serial.print(MACHINE_IDS[i]); Serial.println(": publish failed"); }
    mqtt.loop();
  }
#ifdef PLAN_DRIVEN
  for (auto &contact : contacts) contact = CycleContact{};
#endif
  Serial.print("SAMPLE_END:"); Serial.println(sampleIndex);
  sampleIndex++;
}
