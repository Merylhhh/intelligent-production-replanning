#include <WiFi.h>
#include <PubSubClient.h>

const char* BROKER = "broker.hivemq.com";
const char* BASE = "ipr-mounim-7391/machines/";

// ---- Reglages (en millisecondes) ----
const unsigned long SEND_EVERY = 1000;      // une mesure par machine chaque seconde
const unsigned long NORMAL_MIN = 5000;      // duree normale : 5 a 10 s
const unsigned long NORMAL_MAX = 10000;
const unsigned long FAULT_MIN = 8000;       // duree de panne : 8 a 15 s
const unsigned long FAULT_MAX = 15000;

WiFiClient net;
PubSubClient mqtt(net);

enum Fault { NORMAL, THERMIQUE, VIBRATION, ARRET };
Fault fault[4] = {NORMAL, NORMAL, NORMAL, NORMAL};
float drift[4] = {0, 0, 0, 0};
float driftStep[4] = {0, 0, 0, 0};
float vibLevel[4] = {0, 0, 0, 0};
float cycleExtra[4] = {0, 0, 0, 0};
float currentExtra[4] = {0, 0, 0, 0};

bool autoMode = true;
bool faultActive = false;
unsigned long lastSend = 0, lastChange = 0;
unsigned long waitTime = 5000;

float noise(float a) { return random(-100, 101) / 100.0 * a; }

void reset() {
  for (int i = 0; i < 4; i++) { fault[i] = NORMAL; drift[i] = 0; }
  faultActive = false;
}

void setFault(int m, Fault f) {
  fault[m] = f;
  drift[m] = 0;
  driftStep[m] = random(30, 61) / 10.0;
  vibLevel[m] = random(70, 111) / 10.0;
  cycleExtra[m] = random(40, 91) / 10.0;
  currentExtra[m] = random(30, 71) / 10.0;
  Serial.printf(">>> M%d : %s\n", m + 1,
    f == THERMIQUE ? "derive thermique" : f == VIBRATION ? "vibration forte" : "arret");
}

// Commandes : t2 (thermique M2), v3 (vibration M3), s1 (arret M1), n (normal), a (auto)
void readCommand() {
  if (!Serial.available()) return;
  String c = Serial.readStringUntil('\n');
  c.trim();
  if (c == "n") { autoMode = false; reset(); Serial.println(">>> Tout normal"); return; }
  if (c == "a") {
    autoMode = true; reset(); lastChange = millis();
    waitTime = random(NORMAL_MIN, NORMAL_MAX + 1);
    Serial.println(">>> Mode auto");
    return;
  }
  if (c.length() != 2) return;
  int m = c[1] - '1';
  if (m < 0 || m > 3) return;
  Fault f = c[0] == 't' ? THERMIQUE : c[0] == 'v' ? VIBRATION : c[0] == 's' ? ARRET : NORMAL;
  if (f == NORMAL) return;
  autoMode = false;
  setFault(m, f);
}

void autoFaults() {
  if (!autoMode) return;
  if (millis() - lastChange < waitTime) return;
  lastChange = millis();
  if (faultActive) {
    reset();
    waitTime = random(NORMAL_MIN, NORMAL_MAX + 1);
    Serial.println(">>> Retour a la normale");
  } else {
    int first = random(4);
    setFault(first, (Fault)random(1, 4));
    if (random(100) < 30) {
      int second = (first + random(1, 4)) % 4;
      setFault(second, (Fault)random(1, 4));
    }
    faultActive = true;
    waitTime = random(FAULT_MIN, FAULT_MAX + 1);
  }
}

void sendMetrics() {
  for (int i = 0; i < 4; i++) {
    // ---- Valeurs normales ----
    float temp = 65 + noise(2);          // degres C
    float vib = 2.0 + noise(0.3);        // mm/s
    float cycle = 30 + noise(1);         // secondes
    float current = 12 + noise(0.5);     // amperes
    bool running = true;

    if (fault[i] == THERMIQUE) {
      drift[i] = min(drift[i] + driftStep[i], 40.0f);
      temp += drift[i];
      current += drift[i] * 0.05;        // la surchauffe augmente un peu le courant
    }
    if (fault[i] == VIBRATION) {
      vib = vibLevel[i] + noise(1.0);
      cycle += cycleExtra[i];
      current += currentExtra[i];
    }
    if (fault[i] == ARRET) {
      temp = 40 + noise(1);
      vib = 0;
      cycle = 0;
      current = 0.2 + noise(0.1);
      running = false;
    }

    // ---- Accelerations (m/s2) : l'amplitude suit la vibration, Z contient la gravite ----
    float amp = running ? vib * 0.15 : 0.02;
    float ax = noise(amp);
    float ay = noise(amp);
    float az = 9.81 + noise(amp);

    // ---- Quantite produite (pieces/min) : depend du temps de cycle ----
    float pieces = (running && cycle > 1) ? 60.0 / cycle : 0.0;

    char topic[64], msg[400];
    snprintf(topic, sizeof(topic), "%sM%d/metrics", BASE, i + 1);
    snprintf(msg, sizeof(msg),
      "{\"machine\":\"M%d\",\"temperature\":%.1f,\"vibration\":%.2f,"
      "\"accel_x\":%.2f,\"accel_y\":%.2f,\"accel_z\":%.2f,"
      "\"current\":%.2f,\"cycle_time\":%.1f,\"pieces_per_min\":%.2f,\"running\":%s}",
      i + 1, temp, vib, ax, ay, az, current, cycle, pieces, running ? "true" : "false");
    if (mqtt.publish(topic, msg)) Serial.println(msg);
    else Serial.printf("MQTT publication impossible sur %s\n", topic);
  }
}

void connectAll() {
  if (WiFi.status() != WL_CONNECTED) {
    Serial.println("Connexion WiFi...");
    WiFi.begin("Wokwi-GUEST", "", 6);
    unsigned long start = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - start < 10000) delay(200);
    if (WiFi.status() != WL_CONNECTED) return;
    Serial.println("WiFi OK");
  }
  if (!mqtt.connected()) {
    Serial.println("Connexion MQTT...");
    String id = "ipr-" + String(random(100000));
    if (mqtt.connect(id.c_str())) {
      Serial.println("MQTT OK");
    } else {
      Serial.printf("MQTT echec, code %d\n", mqtt.state());
      delay(2000);
    }
  }
}

void setup() {
  Serial.begin(115200);
  randomSeed(esp_random());
  mqtt.setServer(BROKER, 1883);
  mqtt.setBufferSize(512);   // messages plus longs que la limite par defaut (256)
  connectAll();
  lastChange = millis();
  waitTime = random(NORMAL_MIN, NORMAL_MAX + 1);
}

void loop() {
  connectAll();
  if (!mqtt.connected() || WiFi.status() != WL_CONNECTED) return;
  mqtt.loop();
  readCommand();
  autoFaults();
  if (millis() - lastSend >= SEND_EVERY) {
    lastSend = millis();
    sendMetrics();
  }
}
