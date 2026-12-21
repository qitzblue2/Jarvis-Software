# Helmet integration (v0: status + lights only)

The helmet is a **client**, not a dependency: JARVIS works without it, and the helmet must be
safe to wear with all electronics switched off.

## What v0 does
- **Connection state:** online/offline via a retained status and the last will.
- **Battery:** voltage and percentage from a voltage divider. It sends `null` if the divider
  isn't wired.
- **Chip temperature:** labelled `chip_temp_c`, because it's the ESP32's internal sensor, not
  the air temperature.
- **Buttons:** two push buttons, reported as events.
- **Eye LEDs:** dim WS2812 LEDs with a firmware brightness cap, plus a red **mic-muted** LED.
- **HUD text:** on an optional 128×32 OLED. `hud.mode minimal` or `off` gives a low-distraction mode.
- **`faceplate`:** always reported as `"not_installed"`.

## HUD rules
- Short notifications only (64 characters max, shown for 15 seconds at most).
- It must never cover your normal field of view. Place the display at the edge of vision, not
  in front of your eyes.
- Basic helmet safety must never depend on the HUD working.

## Future motorized faceplate: required design rules
Nothing in this repository moves a motor. If you build one later:
1. A **local** microcontroller safety state machine owns the motor. The server and the AI may at
   most *request* "open" or "close"; they never send PWM or step values.
2. **Physical** limit switches at both ends, plus mechanical end stops.
3. Current limiting and stall detection. Stop on any obstruction, sensor fault or timeout.
4. A **manual release** that works without power, and an emergency power disconnect within reach.
5. No dependency on Wi-Fi or the server. If the connection is lost, it stops where it is.
6. Treat it as a light prop mechanism that bears no load and supports no part of your body.

## Integration in the coming phases
The future brain will push `hud.notify` for things you asked to be told about (timers, messages,
alerts), show assistant replies as short snippets, and use the helmet buttons as push-to-talk.
The audio itself runs on a separate client (phone or PC) in v0.
