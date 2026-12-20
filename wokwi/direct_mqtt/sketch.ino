#include <WiFi.h>
#include <PubSubClient.h>
#include <math.h>

const char* BROKER = "broker.hivemq.com";
const char* BASE = "ipr-maryam-7391/machines/";

WiFiClient net;
PubSubClient mqtt(net);

enum Fault { NORMAL, THERMIQUE, VIBRATION, ARRET };
Fault fault[4] = {NORMAL, NORMAL, NORMAL, NORMAL};
float drift[4] = {0, 0, 0, 0};
bool autoMode = true;
unsigned long lastSend = 0, lastChange = 0;
bool faultActive = false;

float noise(float a) { return random(-100, 101) / 100.0f * a; }

void reset() {
  for (int i = 0; i < 4; i++) { fault[i] = NORMAL; drift[i] = 0; }
  faultActive = false;
}

void setFault(int m, Fault f) {
  fault[m] = f;
  drift[m] = 0;
  Serial.printf(">>> M%d : %s\n", m + 1,
    f == THERMIQUE ? "derive thermique" : f == VIBRATION ? "vibration forte" : "arret");
}

// Commandes série : t2 (thermique M2), v3 (vibration M3), s1 (arrêt M1), n (normal), a (auto).
void readCommand() {
  if (!Serial.available()) return;
  String c = Serial.readStringUntil('\n');
  c.trim();
  if (c == "n") { autoMode = false; reset(); Serial.println(">>> Tout normal"); return; }
  if (c == "a") { autoMode = true; reset(); lastChange = millis(); Serial.println(">>> Mode auto"); return; }
  if (c.length() != 2) return;
  int m = c[1] - '1';
  if (m < 0 || m > 3) return;
  Fault f = c[0] == 't' ? THERMIQUE : c[0] == 'v' ? VIBRATION : c[0] == 's' ? ARRET : NORMAL;
  if (f == NORMAL) return;
  autoMode = false;
  setFault(m, f);
}

// En automatique : 5 s normales, puis 10 s de défaut sur une machine aléatoire.
void autoFaults() {
  if (!autoMode) return;
  unsigned long wait = faultActive ? 10000 : 5000;
  if (millis() - lastChange < wait) return;
  lastChange = millis();
  if (faultActive) { reset(); Serial.println(">>> Retour à la normale"); }
  else { setFault(random(4), (Fault)random(1, 4)); faultActive = true; }
}

void sendMetrics() {
  for (int i = 0; i < 4; i++) {
    float temp = 65 + noise(2);
    float vib = 2.0f + noise(0.3f);
    float cycle = 30 + noise(1);
    float accelX = noise(0.15f);
    float accelY = noise(0.15f);
    float accelZ = 9.81f + noise(0.10f);
    float current = 12.0f + noise(0.5f);
    bool running = true;

    if (fault[i] == THERMIQUE) {
      drift[i] = min(drift[i] + 3.0f, 35.0f);
      temp += drift[i];
      current += min(drift[i] * 0.04f, 2.0f);
    }
    if (fault[i] == VIBRATION) {
      vib = 8.0f + noise(1.5f);
      cycle += 15.0f;
      accelX = 4.5f + noise(0.6f);
      accelY = noise(0.6f);
      current = 17.0f + noise(1.0f);
    }
    if (fault[i] == ARRET) {
      temp = 40 + noise(1);
      vib = 0;
      cycle = 0;
      accelX = noise(0.03f);
      accelY = noise(0.03f);
      accelZ = 9.81f + noise(0.03f);
      current = fabsf(noise(0.03f));
      running = false;
    }
    cycle = roundf(cycle * 10.0f) / 10.0f;
    float piecesPerMin = running && cycle > 0 ? 60.0f / cycle : 0.0f;

    char topic[64], msg[320];
    snprintf(topic, sizeof(topic), "%sM%d/metrics", BASE, i + 1);
    snprintf(msg, sizeof(msg),
      "{\"machine\":\"M%d\",\"temperature\":%.1f,\"vibration\":%.2f,\"accel_x\":%.3f,\"accel_y\":%.3f,\"accel_z\":%.3f,\"current\":%.2f,\"cycle_time\":%.1f,\"pieces_per_min\":%.3f,\"running\":%s}",
      i + 1, temp, vib, accelX, accelY, accelZ, current, cycle, piecesPerMin,
      running ? "true" : "false");
    if (mqtt.publish(topic, msg)) Serial.printf("PUBLIÉ %s %s\n", topic, msg);
    else Serial.printf("ÉCHEC MQTT topic=%s\n", topic);
  }
}

void connectAll() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("Connexion Wi-Fi Wokwi...");
    WiFi.begin("Wokwi-GUEST", "", 6);
    while (WiFi.status() != WL_CONNECTED) delay(200);
    Serial.println("Wi-Fi connecté");
  }
  while (!mqtt.connected()) {
    String id = "ipr-" + String(random(100000));
    if (mqtt.connect(id.c_str())) Serial.println("MQTT connecté au broker HiveMQ");
    else { Serial.printf("Échec MQTT rc=%d, nouvelle tentative\n", mqtt.state()); delay(1000); }
  }
}

void setup() {
  Serial.begin(115200);
  randomSeed(esp_random());
  mqtt.setServer(BROKER, 1883);
  mqtt.setKeepAlive(30);
  connectAll();
  lastChange = millis();
}

void loop() {
  connectAll();
  mqtt.loop();
  readCommand();
  autoFaults();
  if (millis() - lastSend >= 1000) { lastSend = millis(); sendMetrics(); }
}
