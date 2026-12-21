/*
  J.A.R.V.I.S. status LED panel  (device type: esp32_status_panel, protocol v1)
  Hardware: any ESP32 dev board + 8x WS2812B LEDs, powered from USB (5 V). See docs/HARDWARE.md.
  Libraries (Arduino Library Manager): PubSubClient (Nick O'Leary), ArduinoJson 7.x, Adafruit NeoPixel.
  Safety: low voltage only. Brightness is hard-capped in firmware so 8 LEDs stay well under USB limits.
*/
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <Adafruit_NeoPixel.h>
#include <time.h>
#include "secrets.h"

#define LED_PIN        5
#define LED_COUNT      8
#define MAX_BRIGHTNESS 80        // of 255 (~30 %). 8 LEDs x ~60 mA x 30 % ≈ 150 mA worst case.
#define TELEMETRY_MS   10000
#define FW_VERSION     "panel-1.0.0"

Adafruit_NeoPixel strip(LED_COUNT, LED_PIN, NEO_GRB + NEO_KHZ800);
WiFiClient net;
PubSubClient mqtt(net);

String tStatus, tTelemetry, tEvent, tCommand;
bool ledOn = false;
uint8_t r = 0, g = 180, b = 255;
uint8_t brightnessPct = 40;
String pattern = "solid";
String seen[8];
uint8_t seenIdx = 0;
unsigned long lastTelemetry = 0;

bool alreadySeen(const String& id) {
  for (auto& s : seen) if (s == id) return true;
  seen[seenIdx] = id; seenIdx = (seenIdx + 1) % 8;
  return false;
}

bool clockSynced() { return time(nullptr) > 1700000000; }

void publishStatus(const char* state) {
  JsonDocument d;
  d["v"] = 1; d["state"] = state; d["type"] = "esp32_status_panel"; d["fw"] = FW_VERSION;
  if (clockSynced()) d["ts"] = (long)time(nullptr);
  char buf[192]; size_t n = serializeJson(d, buf);
  mqtt.publish(tStatus.c_str(), (const uint8_t*)buf, n, true);  // retained
}

void sendAck(const char* id, bool ok, const char* error) {
  JsonDocument d;
  d["v"] = 1; d["type"] = "ack"; d["id"] = id; d["ok"] = ok;
  JsonObject res = d["result"].to<JsonObject>();
  res["led_on"] = ledOn; res["pattern"] = pattern; res["brightness"] = brightnessPct;
  JsonArray rgb = res["rgb"].to<JsonArray>(); rgb.add(r); rgb.add(g); rgb.add(b);
  if (error) d["error"] = error;
  char buf[320]; size_t n = serializeJson(d, buf);
  mqtt.publish(tEvent.c_str(), (const uint8_t*)buf, n, false);
}

const char* applyCommand(const char* cmd, JsonObject args) {
  if (!strcmp(cmd, "ping")) return nullptr;
  if (!strcmp(cmd, "led.set")) {
    if (!args["on"].is<bool>()) return "invalid arguments";
    ledOn = args["on"]; return nullptr;
  }
  if (!strcmp(cmd, "led.color")) {
    for (const char* k : {"r", "g", "b"}) {
      if (!args[k].is<int>() || args[k].as<int>() < 0 || args[k].as<int>() > 255) return "invalid arguments";
    }
    r = args["r"]; g = args["g"]; b = args["b"]; return nullptr;
  }
  if (!strcmp(cmd, "led.brightness")) {
    if (!args["level"].is<int>() || args["level"].as<int>() < 0 || args["level"].as<int>() > 100) return "invalid arguments";
    brightnessPct = args["level"]; return nullptr;
  }
  if (!strcmp(cmd, "led.pattern")) {
    String p = args["name"] | "";
    if (p != "solid" && p != "breathe" && p != "blink" && p != "rainbow" && p != "off") return "invalid arguments";
    pattern = p; ledOn = (p != "off"); return nullptr;
  }
  return "unsupported command";
}

void onMessage(char* topic, byte* payload, unsigned int len) {
  JsonDocument d;
  if (deserializeJson(d, payload, len) || d["v"] != 1) return;   // ignore malformed
  const char* id = d["id"] | "";
  const char* cmd = d["cmd"] | "";
  if (strlen(id) < 8 || alreadySeen(id)) return;                  // duplicate (QoS 1 redelivery)
  long expires = d["expires"] | 0L;
  if (clockSynced() && expires > 0 && time(nullptr) > expires) { sendAck(id, false, "command expired"); return; }
  const char* err = applyCommand(cmd, d["args"].as<JsonObject>());
  sendAck(id, err == nullptr, err);
}

void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("WiFi");
  for (int i = 0; i < 60 && WiFi.status() != WL_CONNECTED; i++) { delay(500); Serial.print("."); }
  Serial.println(WiFi.status() == WL_CONNECTED ? " connected" : " failed (will retry)");
  configTime(0, 0, "pool.ntp.org");   // only used to reject expired commands; works without it
}

void connectMqtt() {
  String clientId = String("jarvis-") + DEVICE_ID;
  const char* will = "{\"v\":1,\"state\":\"offline\"}";
  if (mqtt.connect(clientId.c_str(), MQTT_USER, MQTT_PASSWORD, tStatus.c_str(), 1, true, will)) {
    mqtt.subscribe(tCommand.c_str(), 1);
    publishStatus("online");
    Serial.println("MQTT connected");
  } else {
    Serial.printf("MQTT failed rc=%d (wrong password or ACL?)\n", mqtt.state());
  }
}

void render() {
  uint8_t level = (uint16_t)MAX_BRIGHTNESS * brightnessPct / 100;
  unsigned long t = millis();
  if (!ledOn || pattern == "off") { strip.clear(); strip.show(); return; }
  if (pattern == "breathe") level = level * (0.5 + 0.5 * sin(t / 600.0));
  if (pattern == "blink" && (t / 400) % 2) level = 0;
  strip.setBrightness(level);
  for (int i = 0; i < LED_COUNT; i++) {
    if (pattern == "rainbow") strip.setPixelColor(i, strip.gamma32(strip.ColorHSV((t * 20 + i * 8192) & 0xFFFF)));
    else strip.setPixelColor(i, strip.Color(r, g, b));
  }
  strip.show();
}

void setup() {
  Serial.begin(115200);
  strip.begin(); strip.clear(); strip.show();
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
  render();
  if (mqtt.connected() && millis() - lastTelemetry > TELEMETRY_MS) {
    lastTelemetry = millis();
    JsonDocument d;
    d["v"] = 1;
    if (clockSynced()) d["ts"] = (long)time(nullptr);
    JsonObject data = d["data"].to<JsonObject>();
    data["uptime_s"] = millis() / 1000; data["rssi"] = WiFi.RSSI(); data["led_on"] = ledOn; data["pattern"] = pattern;
    char buf[256]; size_t n = serializeJson(d, buf);
    mqtt.publish(tTelemetry.c_str(), (const uint8_t*)buf, n, false);
  }
  delay(10);
}
