# Wiring & flashing (safe low-voltage only)

Everything here runs on **5 V USB power or a small Li-ion pack**. There are no mains (110/230 V)
connections anywhere. For mains devices, use certified smart plugs through Home Assistant.

## Parts
| Project | Parts |
|---|---|
| Status panel | ESP32 DevKit (WROOM-32), 8× WS2812B LED stick, 330 Ω resistor, 1000 µF capacitor, USB cable |
| Sensor demo | ESP32 DevKit, DHT22/AM2302 sensor, 10 kΩ resistor (many DHT22 boards already have it) |
| Helmet v0 | ESP32 DevKit, 2× WS2812B, red LED + 220 Ω, 2 push buttons, 180 kΩ + 100 kΩ resistors, 2S Li-ion pack **with a protection board (BMS)**, 5 V buck converter, inline fuse (1 A), optional SSD1306 OLED |

## Status panel wiring
```
 USB 5V ──┬──────────────► LED stick 5V
          └─[1000µF]─┐
 ESP32 GND ──────────┴───► LED stick GND
 ESP32 GPIO5 ──[330Ω]────► LED stick DIN
```
The firmware caps brightness at about 30%, so 8 LEDs stay around 150 mA or less, which is safe
on USB.

## Sensor demo wiring
```
 ESP32 3V3 ──┬────────► DHT22 pin 1 (VCC)
             └─[10kΩ]─┐
 ESP32 GPIO4 ─────────┴► DHT22 pin 2 (DATA)
 ESP32 GND ───────────► DHT22 pin 4 (GND)
```

## Helmet v0 wiring
```
 2S Li-ion (with BMS) ─[fuse 1A]─┬─► 5V buck ─► ESP32 5V/VIN, LED 5V
                                 └─[180kΩ]─┬─► ESP32 GPIO34 (battery sense, max ~3.0 V)
                                           └─[100kΩ]─► GND
 ESP32 GPIO5  ─[330Ω]─► eye LEDs DIN        ESP32 GPIO2 ─[220Ω]─► red LED ─► GND (mic muted)
 ESP32 GPIO32 ─► button A ─► GND            ESP32 GPIO33 ─► button B ─► GND
 optional OLED: SDA GPIO21, SCL GPIO22, 3V3, GND
```
Charge Li-ion packs outside the helmet with a proper balance charger, and keep packs away from
your head padding and skin.

## Flashing
1. Pair the device on the server and note the path of the generated `secrets.h`:
   ```bash
   ./jarvis devices pair desk --type esp32_status_panel --mqtt-host 192.168.1.50
   ```
2. Copy that `secrets.h` into the sketch folder, e.g. `firmware/esp32_status_panel/`, and fill in
   your Wi-Fi name and password.
3. **Arduino IDE 2:**
   - Add the board URL `https://espressif.github.io/arduino-esp32/package_esp32_index.json`
     (File → Preferences).
   - Install "esp32 by Espressif" in the Boards Manager.
   - Install these libraries: PubSubClient, ArduinoJson (7.x), Adafruit NeoPixel, plus
     "DHT sensor library" and "Adafruit Unified Sensor" for the sensor demo.
   - Choose the board "ESP32 Dev Module", select the port, and click Upload.
   **Or with arduino-cli:**
   ```bash
   arduino-cli compile --fqbn esp32:esp32:esp32 firmware/esp32_status_panel
   ```
   ```bash
   arduino-cli upload --fqbn esp32:esp32:esp32 -p /dev/ttyUSB0 firmware/esp32_status_panel
   ```
4. **Delete** the `secrets.h` copy (it's git-ignored, but don't leave passwords lying around).
5. Make sure MQTT is reachable on the LAN (`MQTT_BIND` in `.env`, see INSTALL.md), then run:
   ```bash
   ./jarvis devices list
   ```

All three sketches were compiled in the build environment with ESP32 core 4.0.0, PubSubClient
2.8 and ArduinoJson 7.4.3. They haven't been flashed to a physical board yet.

Serial monitor at 115200 baud shows the Wi-Fi and MQTT status. `MQTT failed rc=5` means a wrong
password, or the broker wasn't reloaded after pairing (`./jarvis devices reload-broker`).
