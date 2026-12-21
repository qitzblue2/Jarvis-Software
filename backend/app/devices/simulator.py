"""Fake ESP32 devices that speak the real JARVIS protocol.

  ./jarvis simulate demo                      # uses data/devices/demo/secrets.h from pairing
  ./jarvis simulate helmet --interval 2
  ./jarvis simulate demo --no-ack             # test timeouts
  ./jarvis simulate demo --fail               # test honest failure reporting

All telemetry from the simulator is flagged "simulated": true so it can never be
mistaken for a real reading.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import re
import signal
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
from pydantic import ValidationError

from app.core.config import get_settings

from .protocol import DEVICE_TYPES, CommandMsg, topic
from .registry import DeviceRegistry


class SimDevice:
    def __init__(self, device_id: str, device_type: str, password: str, host: str, port: int,
                 no_ack: bool = False, fail: bool = False, delay_ms: int = 0) -> None:
        self.id, self.type = device_id, device_type
        self.no_ack, self.fail, self.delay_ms = no_ack, fail, delay_ms
        self.host, self.port = host, port
        self.seen: deque[str] = deque(maxlen=32)
        self.state: dict[str, Any] = {"led_on": False, "rgb": [0, 180, 255], "brightness": 40, "pattern": "solid",
                                      "hud_mode": "normal", "mic_muted": False, "hud_text": ""}
        self.battery = 100.0
        self.t0 = time.time()
        self.connected = threading.Event()
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"sim-{device_id}")
        self.client.username_pw_set(device_id, password)
        self.client.will_set(topic(device_id, "status"), json.dumps({"v": 1, "state": "offline"}), qos=1, retain=True)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message

    def _on_connect(self, client: mqtt.Client, userdata: Any, flags: Any, rc: Any, props: Any = None) -> None:
        if rc.is_failure:
            print(f"[{self.id}] broker refused connection: {rc}")
            return
        client.subscribe(topic(self.id, "command"), qos=1)
        client.publish(topic(self.id, "status"),
                       json.dumps({"v": 1, "state": "online", "type": self.type, "fw": "sim-1.0",
                                   "ts": int(time.time())}), qos=1, retain=True)
        self.connected.set()
        print(f"[{self.id}] online as simulated {self.type}")

    def _apply(self, cmd: str, args: dict[str, Any]) -> dict[str, Any]:
        s = self.state
        if cmd == "ping":
            return {"pong": True, "uptime_s": int(time.time() - self.t0)}
        if cmd == "led.set":
            s["led_on"] = args["on"]
        elif cmd == "led.color":
            s["rgb"] = [args["r"], args["g"], args["b"]]
        elif cmd == "led.brightness":
            s["brightness"] = args["level"]
        elif cmd == "led.pattern":
            s["pattern"] = args["name"]
            s["led_on"] = args["name"] != "off"
        elif cmd == "hud.notify":
            s["hud_text"] = args["text"]
            print(f"[{self.id}] HUD ▶ {args['text']}")
        elif cmd == "hud.mode":
            s["hud_mode"] = args["mode"]
        elif cmd == "mic.mute":
            s["mic_muted"] = args["muted"]
        return {k: s[k] for k in s if k != "hud_text"}

    def _on_message(self, client: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage) -> None:
        try:
            c = CommandMsg.model_validate_json(msg.payload)
        except ValidationError:
            print(f"[{self.id}] ignored malformed command")
            return
        if c.id in self.seen:
            return  # duplicate delivery (QoS 1 may redeliver)
        self.seen.append(c.id)
        ok, err, result = True, None, {}
        schema = DEVICE_TYPES[self.type].get(c.cmd)
        if time.time() > c.expires:
            ok, err = False, "command expired"
        elif schema is None:
            ok, err = False, f"unsupported command {c.cmd}"
        else:
            try:
                result = self._apply(c.cmd, schema.model_validate(c.args).model_dump())
            except ValidationError:
                ok, err = False, "invalid arguments"
        if self.fail:
            ok, err, result = False, "simulated hardware fault", {}
        print(f"[{self.id}] command {c.cmd} {c.args} -> {'ok' if ok else err}"
              f"{' (ACK suppressed)' if self.no_ack else ''}")
        if self.no_ack:
            return
        if self.delay_ms:
            time.sleep(self.delay_ms / 1000)
        client.publish(topic(self.id, "event"),
                       json.dumps({"v": 1, "type": "ack", "id": c.id, "ok": ok, "result": result, "error": err}),
                       qos=1)

    def telemetry(self) -> dict[str, Any]:
        t = time.time() - self.t0
        data: dict[str, Any] = {"uptime_s": int(t), "rssi": -50 - random.randint(0, 8)}
        if self.type == "esp32_sensor_demo":
            data |= {"temp_c": round(22 + math.sin(t / 60) + random.uniform(-0.1, 0.1), 2),
                     "humidity_pct": round(42 + 3 * math.sin(t / 90), 1)}
        elif self.type == "helmet_v0":
            self.battery = max(0.0, self.battery - 0.02)
            data |= {"battery_pct": round(self.battery, 1), "battery_v": round(6.4 + 2.0 * self.battery / 100, 2),
                     "chip_temp_c": round(45 + random.uniform(-0.3, 0.3), 1),
                     "pitch": round(5 * math.sin(t / 7), 1), "roll": round(3 * math.sin(t / 5), 1),
                     "yaw": round((t * 4) % 360, 1), "faceplate": "closed", "mic_muted": self.state["mic_muted"],
                     "hud_mode": self.state["hud_mode"], "led_on": self.state["led_on"]}
        else:
            data |= {"led_on": self.state["led_on"], "pattern": self.state["pattern"]}
        return data

    def run(self, interval: float, duration: float | None = None) -> None:
        stop = threading.Event()
        delay = 1.0
        while True:
            try:
                self.client.connect(self.host, self.port, keepalive=15)
                break
            except OSError as exc:
                print(f"[{self.id}] broker {self.host}:{self.port} unreachable ({exc}); retrying in {delay:.0f}s")
                time.sleep(delay)
                delay = min(delay * 2, 30)
        self.client.loop_start()
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGINT, lambda *_: stop.set())
            signal.signal(signal.SIGTERM, lambda *_: stop.set())
        end = time.time() + duration if duration else None
        try:
            while not stop.is_set() and (end is None or time.time() < end):
                if self.connected.is_set():
                    self.client.publish(topic(self.id, "telemetry"),
                                        json.dumps({"v": 1, "ts": int(time.time()), "data": self.telemetry(),
                                                    "simulated": True}))
                stop.wait(interval)
        finally:
            # graceful offline (the broker's last-will covers crashes)
            try:
                self.client.publish(topic(self.id, "status"), json.dumps({"v": 1, "state": "offline"}),
                                    qos=1, retain=True).wait_for_publish(2)
            except (RuntimeError, ValueError):
                pass  # broker already gone - the last-will message marks us offline instead
            self.client.loop_stop()
            self.client.disconnect()
            print(f"[{self.id}] offline")


def password_from_secrets(device_id: str) -> str | None:
    f = DeviceRegistry().dir / device_id / "secrets.h"
    if not f.exists():
        return None
    m = re.search(r'#define MQTT_PASSWORD\s+"([^"]+)"', f.read_text())
    return m.group(1) if m else None


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="./jarvis simulate", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("device_id")
    p.add_argument("--password-file", type=Path, help="file containing the device password (default: secrets.h)")
    p.add_argument("--interval", type=float, default=5.0, help="seconds between telemetry/heartbeats")
    p.add_argument("--duration", type=float, help="stop after N seconds")
    p.add_argument("--no-ack", action="store_true")
    p.add_argument("--fail", action="store_true")
    p.add_argument("--delay-ms", type=int, default=0)
    a = p.parse_args(argv)
    dev = DeviceRegistry().get(a.device_id)
    if dev is None:
        print(f"Device '{a.device_id}' isn't paired. Run: "
              f"./jarvis devices pair {a.device_id} --type esp32_status_panel")
        return 1
    pw = a.password_file.read_text().strip() if a.password_file else password_from_secrets(a.device_id)
    if not pw:
        print("No password found. Re-pair or run: ./jarvis devices rotate " + a.device_id)
        return 1
    s = get_settings()
    SimDevice(dev.id, dev.type, pw, s.mqtt_host, s.mqtt_port, a.no_ack, a.fail, a.delay_ms).run(a.interval, a.duration)
    return 0
