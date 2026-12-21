# JARVIS device protocol v1 (MQTT + JSON)

## Topics
| Topic | Direction | QoS | Retained | Content |
|---|---|---|---|---|
| `jarvis/devices/{id}/status` | device → server | 1 | **yes** | `{"v":1,"state":"online","type":"helmet_v0","fw":"helmet-0.1.0","ts":1767000000}` |
| `jarvis/devices/{id}/telemetry` | device → server | 0 | no | `{"v":1,"ts":…,"data":{"battery_pct":81,…}}` — also the heartbeat |
| `jarvis/devices/{id}/event` | device → server | 0/1 | no | ACKs and inputs (below) |
| `jarvis/devices/{id}/command` | server → device | 1 | no | `{"v":1,"id":"<32 hex>","cmd":"led.set","args":{"on":true},"expires":1767000003}` |

`{id}` is 1–32 characters: `a-z 0-9 _ -`. The last will (set at connect time) is
`{"v":1,"state":"offline"}`, retained, so a device that crashes or loses power shows as
offline within the keepalive time.

## Security
- The broker rejects anonymous connections. Every device has its **own** username and password
  (`./jarvis devices pair`). The password is stored only as a PBKDF2-SHA512 hash in
  `config/mosquitto/passwd`.
- **ACL:** a device can only *write* its own `status/telemetry/event` and *read* its own
  `command`. It can't see or impersonate other devices. This is tested automatically.
- The server ignores messages from unknown or disabled devices, oversized messages (>4 KB) and
  anything that fails schema validation. Unknown fields are rejected.

## Commands and acknowledgements
1. The server checks that the device exists and is enabled, that the command is in its type's
   allowlist, and validates the arguments.
2. It publishes with a random `id` and an `expires` time (now + timeout).
3. The device ignores repeated ids (duplicate delivery), rejects expired commands when its clock
   is synced, applies the command and publishes
   `{"v":1,"type":"ack","id":"…","ok":true,"result":{…}}` on **its own** event topic.
4. The server reports success **only** when a matching ACK arrives from that same device before
   the timeout. Results are `acked`, `device_error`, `timeout`, `offline`, `rejected` or `not_connected`.

Measured in the build environment, with simulator and broker on the same machine: about 44 ms
round trip. Real Wi-Fi devices will be slower.

## Device types
| Type | Commands |
|---|---|
| `esp32_status_panel` | `ping`, `led.set{on}`, `led.color{r,g,b}`, `led.brightness{level 0-100}`, `led.pattern{name}` |
| `esp32_sensor_demo` | `ping` (telemetry: `temp_c`, `humidity_pct`, `sensor_ok`) |
| `helmet_v0` | LED commands + `hud.notify{text≤64, level, seconds≤15}`, `hud.mode{normal\|minimal\|off}`, `mic.mute{muted}` |

There are deliberately **no** motor, servo, faceplate, relay or shell commands.

## Input events
`{"v":1,"type":"button","data":{"button":1,"action":"press"}}` — also `alert` and `boot`.

## Honesty rule for telemetry
If a sensor read fails, the device sends `null` together with a flag such as `sensor_ok:false`.
It never sends a guessed value. Simulator telemetry always carries `"simulated": true`.
