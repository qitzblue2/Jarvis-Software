/*
  J.A.R.V.I.S. helmet controller v0  (device type: helmet_v0, protocol v1)  - docs/HELMET.md
  STATUS + LIGHTS ONLY. This firmware contains NO motor, servo or faceplate actuation code by design.
  A future motorized faceplate must use its own local safety state machine, limit switches,
  current limiting, mechanical stops and a manual release - never commands from the server or an AI.

  Hardware (all low voltage): ESP32 dev board, 2x WS2812B "eyes" on GPIO 5, 1x red mic-mute LED on GPIO 2,
  2 push buttons on GPIO 32/33 (to GND), 2S Li-ion pack measured through a 180k/100k divider on GPIO 34.
  Optional: SSD1306 128x32 OLED (I2C 21/22) for HUD text - set USE_OLED 1.
  Libraries: PubSubClient, ArduinoJson 7.x, Adafruit NeoPixel (+ Adafruit SSD1306/GFX if USE_OLED).
  The helmet must be safe to wear with the electronics OFF: the HUD never blocks normal vision.
*/
#include <WiFi.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>
#include <Adafruit_NeoPixel.h>
#include <time.h>
#include "secrets.h"

#define USE_OLED      0
#define EYES_PIN      5
#define EYES_COUNT    2
#define MUTE_LED_PIN  2
#define BTN_A_PIN     32
#define BTN_B_PIN     33
#define BATT_PIN      34
#define DIVIDER       (280.0 / 100.0)   // (180k + 100k) / 100k
#define MAX_EYE_BRIGHTNESS 60          // eyes are close to your face - keep them dim
#define TELEMETRY_MS  5000
#define FW_VERSION    "helmet-0.1.0"

#if USE_OLED
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
Adafruit_SSD1306 oled(128, 32, &Wire, -1);
#endif

Adafruit_NeoPixel eyes(EYES_COUNT, EYES_PIN, NEO_GRB + NEO_KHZ800);
WiFiClient net;
PubSubClient mqtt(net);
String tStatus, tTelemetry, tEvent, tCommand;
String seen[8]; uint8_t seenIdx = 0;
bool ledOn = true, micMuted = false;
uint8_t r = 0, g = 160, b = 255, brightnessPct = 50;
String pattern = "solid", hudMode = "normal", hudText = "";
unsigned long hudUntil = 0, lastTelemetry = 0;

bool clockSynced() { return time(nullptr) > 1700000000; }
bool alreadySeen(const String& id) {
  for (auto& s : seen) if (s == id) return true;
  seen[seenIdx] = id; seenIdx = (seenIdx + 1) % 8;
  return false;
}

float batteryVolts() {
  uint32_t mv = 0;
  for (int i = 0; i < 8; i++) mv += analogReadMilliVolts(BATT_PIN);
  return (mv / 8.0) / 1000.0 * DIVIDER;
}
int batteryPct(float v) {   // rough 2S Li-ion curve: 6.4 V empty .. 8.4 V full
  float p = (v - 6.4) / (8.4 - 6.4) * 100.0;
  return p < 0 ? 0 : (p > 100 ? 100 : (int)p);
}

void hudShow(const String& text) {
#if USE_OLED
  oled.clearDisplay();
  if (hudMode != "off") {
    oled.setTextSize(hudMode == "minimal" ? 1 : 2);
    oled.setTextColor(SSD1306_WHITE);
    oled.setCursor(0, 0);
    oled.print(text);
  }
  oled.display();
#endif
  Serial.println("HUD: " + text);
}

void publishJson(const String& topic, JsonDocument& d, bool retain) {
  char buf[512]; size_t n = serializeJson(d, buf);
  mqtt.publish(topic.c_str(), (const uint8_t*)buf, n, retain);
}

void publishStatus(const char* state) {
  JsonDocument d;
  d["v"] = 1; d["state"] = state; d["type"] = "helmet_v0"; d["fw"] = FW_VERSION;
  if (clockSynced()) d["ts"] = (long)time(nullptr);
  publishJson(tStatus, d, true);
}

const char* applyCommand(const char* cmd, JsonObject args) {
  if (!strcmp(cmd, "ping")) return nullptr;
  if (!strcmp(cmd, "led.set")) { if (!args["on"].is<bool>()) return "invalid arguments"; ledOn = args["on"]; return nullptr; }
  if (!strcmp(cmd, "led.color")) {
    for (const char* k : {"r", "g", "b"}) if (!args[k].is<int>() || args[k].as<int>() < 0 || args[k].as<int>() > 255) return "invalid arguments";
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
  if (!strcmp(cmd, "hud.notify")) {
    String text = args["text"] | "";
    int secs = args["seconds"] | 4;
    if (text.length() == 0 || text.length() > 64 || secs < 1 || secs > 15) return "invalid arguments";
    hudText = text; hudUntil = millis() + secs * 1000UL; hudShow(hudText); return nullptr;
  }
  if (!strcmp(cmd, "hud.mode")) {
    String m = args["mode"] | "";
    if (m != "normal" && m != "minimal" && m != "off") return "invalid arguments";
    hudMode = m; hudShow(""); return nullptr;
  }
  if (!strcmp(cmd, "mic.mute")) {
    if (!args["muted"].is<bool>()) return "invalid arguments";
    micMuted = args["muted"]; digitalWrite(MUTE_LED_PIN, micMuted ? HIGH : LOW); return nullptr;
  }
  return "unsupported command";
}

void onMessage(char* topic, byte* payload, unsigned int len) {
  JsonDocument d;
  if (deserializeJson(d, payload, len) || d["v"] != 1) return;
  const char* id = d["id"] | "";
  const char* cmd = d["cmd"] | "";
  if (strlen(id) < 8 || alreadySeen(id)) return;
  const char* err = nullptr;
  long expires = d["expires"] | 0L;
  if (clockSynced() && expires > 0 && time(nullptr) > expires) err = "command expired";
  else err = applyCommand(cmd, d["args"].as<JsonObject>());
  JsonDocument a;
  a["v"] = 1; a["type"] = "ack"; a["id"] = id; a["ok"] = (err == nullptr);
  if (err) a["error"] = err;
  JsonObject res = a["result"].to<JsonObject>();
  res["led_on"] = ledOn; res["mic_muted"] = micMuted; res["hud_mode"] = hudMode; res["pattern"] = pattern;
  publishJson(tEvent, a, false);
}

void buttonEvent(int id) {
  JsonDocument d;
  d["v"] = 1; d["type"] = "button"; d["data"]["button"] = id; d["data"]["action"] = "press";
  publishJson(tEvent, d, false);
}

void connectWifi() {
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  for (int i = 0; i < 40 && WiFi.status() != WL_CONNECTED; i++) delay(250);
  configTime(0, 0, "pool.ntp.org");
}

void connectMqtt() {
  String clientId = String("jarvis-") + DEVICE_ID;
  if (mqtt.connect(clientId.c_str(), MQTT_USER, MQTT_PASSWORD, tStatus.c_str(), 1, true, "{\"v\":1,\"state\":\"offline\"}")) {
    mqtt.subscribe(tCommand.c_str(), 1);
    publishStatus("online");
    hudShow("JARVIS online");
  }
}

void renderEyes() {
  uint8_t level = (uint16_t)MAX_EYE_BRIGHTNESS * brightnessPct / 100;
  unsigned long t = millis();
  if (!ledOn) { eyes.clear(); eyes.show(); return; }
  if (pattern == "breathe") level = level * (0.5 + 0.5 * sin(t / 700.0));
  if (pattern == "blink" && (t / 400) % 2) level = 0;
  eyes.setBrightness(level);
  for (int i = 0; i < EYES_COUNT; i++)
    eyes.setPixelColor(i, pattern == "rainbow" ? eyes.gamma32(eyes.ColorHSV((t * 20) & 0xFFFF)) : eyes.Color(r, g, b));
  eyes.show();
}

void setup() {
  Serial.begin(115200);
  pinMode(MUTE_LED_PIN, OUTPUT);
  pinMode(BTN_A_PIN, INPUT_PULLUP);
  pinMode(BTN_B_PIN, INPUT_PULLUP);
  analogSetPinAttenuation(BATT_PIN, ADC_11db);
  eyes.begin(); eyes.clear(); eyes.show();
#if USE_OLED
  Wire.begin(21, 22);
  oled.begin(SSD1306_SWITCHCAPVCC, 0x3C);
#endif
  String base = String("jarvis/devices/") + DEVICE_ID + "/";
  tStatus = base + "status"; tTelemetry = base + "telemetry"; tEvent = base + "event"; tCommand = base + "command";
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setBufferSize(1024);
  mqtt.setCallback(onMessage);
  connectWifi();
}

void loop() {
  static unsigned long lastTry = 0;
  static bool prevA = true, prevB = true;
  if (WiFi.status() != WL_CONNECTED && millis() - lastTry > 10000) { lastTry = millis(); connectWifi(); }
  if (WiFi.status() == WL_CONNECTED && !mqtt.connected() && millis() - lastTry > 3000) { lastTry = millis(); connectMqtt(); }
  mqtt.loop();
  renderEyes();
  bool a = digitalRead(BTN_A_PIN), b2 = digitalRead(BTN_B_PIN);
  if (prevA && !a && mqtt.connected()) buttonEvent(1);
  if (prevB && !b2 && mqtt.connected()) buttonEvent(2);
  prevA = a; prevB = b2;
  if (hudUntil && millis() > hudUntil) { hudUntil = 0; hudShow(""); }
  if (mqtt.connected() && millis() - lastTelemetry > TELEMETRY_MS) {
    lastTelemetry = millis();
    float v = batteryVolts();
    JsonDocument d;
    d["v"] = 1;
    if (clockSynced()) d["ts"] = (long)time(nullptr);
    JsonObject data = d["data"].to<JsonObject>();
    bool battOk = v > 3.0;   // ~0 V means the divider isn't connected: report null, don't guess
    if (battOk) { data["battery_v"] = round(v * 100) / 100.0; data["battery_pct"] = batteryPct(v); }
    else { data["battery_v"] = nullptr; data["battery_pct"] = nullptr; }
    data["chip_temp_c"] = round(temperatureRead() * 10) / 10.0;   // ESP32 internal chip temperature, NOT room temperature
    data["faceplate"] = "not_installed";
    data["mic_muted"] = micMuted; data["hud_mode"] = hudMode; data["led_on"] = ledOn;
    data["uptime_s"] = millis() / 1000; data["rssi"] = WiFi.RSSI();
    publishJson(tTelemetry, d, false);
  }
  delay(10);
}
