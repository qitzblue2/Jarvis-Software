/*
  J.A.R.V.I.S. temperature/humidity sensor  (device type: esp32_sensor_demo, protocol v1)
  Hardware: ESP32 dev board + DHT22 (AM2302) on GPIO 4 with a 10 kΩ pull-up, USB powered. docs/HARDWARE.md
  Libraries: PubSubClient, ArduinoJson 7.x, "DHT sensor library" (Adafruit) + Adafruit Unified Sensor.
  Honesty rule: if the sensor read fails, the reading is sent as null with sensor_ok=false - never a guess.
*/
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <DHT.h>
#include <time.h>
#include "secrets.h"

#define DHT_PIN       4
#define DHT_TYPE      DHT22
#define TELEMETRY_MS  15000      // DHT22 must not be read more than every 2 s
#define FW_VERSION    "sensor-1.0.0"

DHT dht(DHT_PIN, DHT_TYPE);
WiFiClient net;
PubSubClient mqtt(net);
String tStatus, tTelemetry, tEvent, tCommand;
String seen[8];
uint8_t seenIdx = 0;
unsigned long lastTelemetry = 0;

bool clockSynced() { return time(nullptr) > 1700000000; }
bool alreadySeen(const String& id) {
  for (auto& s : seen) if (s == id) return true;
  seen[seenIdx] = id; seenIdx = (seenIdx + 1) % 8;
  return false;
}

void publishStatus(const char* state) {
  JsonDocument d;
  d["v"] = 1; d["state"] = state; d["type"] = "esp32_sensor_demo"; d["fw"] = FW_VERSION;
  if (clockSynced()) d["ts"] = (long)time(nullptr);
  char buf[192]; size_t n = serializeJson(d, buf);
  mqtt.publish(tStatus.c_str(), (const uint8_t*)buf, n, true);
}

void onMessage(char* topic, byte* payload, unsigned int len) {
  JsonDocument d;
  if (deserializeJson(d, payload, len) || d["v"] != 1) return;
  const char* id = d["id"] | "";
  const char* cmd = d["cmd"] | "";
  if (strlen(id) < 8 || alreadySeen(id)) return;
  JsonDocument a;
  a["v"] = 1; a["type"] = "ack"; a["id"] = id;
  long expires = d["expires"] | 0L;
  if (clockSynced() && expires > 0 && time(nullptr) > expires) { a["ok"] = false; a["error"] = "command expired"; }
  else if (!strcmp(cmd, "ping")) { a["ok"] = true; a["result"]["uptime_s"] = millis() / 1000; }
  else { a["ok"] = false; a["error"] = "unsupported command"; }
  char buf[256]; size_t n = serializeJson(a, buf);
  mqtt.publish(tEvent.c_str(), (const uint8_t*)buf, n, false);
}

void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  for (int i = 0; i < 60 && WiFi.status() != WL_CONNECTED; i++) delay(500);
  configTime(0, 0, "pool.ntp.org");
}

void connectMqtt() {
  String clientId = String("jarvis-") + DEVICE_ID;
  if (mqtt.connect(clientId.c_str(), MQTT_USER, MQTT_PASSWORD, tStatus.c_str(), 1, true, "{\"v\":1,\"state\":\"offline\"}")) {
    mqtt.subscribe(tCommand.c_str(), 1);
    publishStatus("online");
  }
}

void setup() {
  Serial.begin(115200);
  dht.begin();
  String base = String("jarvis/devices/") + DEVICE_ID + "/";
  tStatus = base + "status"; tTelemetry = base + "telemetry"; tEvent = base + "event"; tCommand = base + "command";
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(1024);
  mqtt.setCallback(onMessage);
  connectWifi();
}

void loop() {
  static unsigned long lastTry = 0;
  if (WiFi.status() != WL_CONNECTED && millis() - lastTry > 10000) { lastTry = millis(); connectWifi(); }
  if (WiFi.status() == WL_CONNECTED && !mqtt.connected() && millis() - lastTry > 3000) { lastTry = millis(); connectMqtt(); }
  mqtt.loop();
  if (mqtt.connected() && millis() - lastTelemetry > TELEMETRY_MS) {
    lastTelemetry = millis();
    float t = dht.readTemperature(), h = dht.readHumidity();
    JsonDocument d;
    d["v"] = 1;
    if (clockSynced()) d["ts"] = (long)time(nullptr);
    JsonObject data = d["data"].to<JsonObject>();
    bool ok = !isnan(t) && !isnan(h);
    data["sensor_ok"] = ok;
    if (ok) { data["temp_c"] = round(t * 10) / 10.0; data["humidity_pct"] = round(h * 10) / 10.0; }
    else { data["temp_c"] = nullptr; data["humidity_pct"] = nullptr; }
    data["uptime_s"] = millis() / 1000; data["rssi"] = WiFi.RSSI();
    char buf[256]; size_t n = serializeJson(d, buf);
    mqtt.publish(tTelemetry.c_str(), (const uint8_t*)buf, n, false);
  }
  delay(20);
}
