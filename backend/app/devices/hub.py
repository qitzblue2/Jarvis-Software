"""DeviceHub: the server side of the device protocol.

- Connects to Mosquitto with the server account (never anonymous).
- Tracks online/offline (retained status + last-will) and last heartbeat.
- Validates every inbound message; malformed ones are counted and dropped.
- Sends commands and reports success ONLY after a matching device ACK arrives.
- Commands expire; late or duplicate ACKs are ignored.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal

import paho.mqtt.client as mqtt
from pydantic import ValidationError

from .protocol import (
    AckEvent,
    CommandRejected,
    InputEvent,
    StatusMsg,
    TelemetryMsg,
    build_command,
    parse_topic,
    topic,
)
from .registry import SERVER_USER, DeviceRegistry

log = logging.getLogger("jarvis.devices")
MAX_PAYLOAD = 4096


@dataclass
class DeviceState:
    online: bool = False
    last_seen: float | None = None
    fw: str | None = None
    telemetry: dict[str, Any] = field(default_factory=dict)
    simulated: bool = False


@dataclass
class CommandResult:
    status: Literal["acked", "device_error", "timeout", "rejected", "offline", "not_connected"]
    message: str
    command_id: str | None = None
    rtt_ms: float | None = None
    result: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "acked"


class _Pending:
    def __init__(self, device_id: str) -> None:
        self.device_id = device_id
        self.event = threading.Event()
        self.ack: AckEvent | None = None
        self.sent_at = time.perf_counter()


class DeviceHub:
    def __init__(self, host: str, port: int, password: str, registry: DeviceRegistry | None = None,
                 username: str = SERVER_USER, client_id: str | None = None) -> None:
        self.registry = registry or DeviceRegistry()
        self.host, self.port = host, port
        self.state: dict[str, DeviceState] = {}
        self.invalid_messages = 0
        self._pending: dict[str, _Pending] = {}
        self._seen_acks: OrderedDict[str, None] = OrderedDict()
        self._lock = threading.Lock()
        self._connected = threading.Event()
        self.listeners: list[Callable[[str, str, dict[str, Any]], None]] = []
        self.recent: deque[tuple[float, str, str, dict[str, Any]]] = deque(maxlen=200)
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
                                  client_id=client_id or f"jarvis-hub-{int(time.time())}")
        self.client.username_pw_set(username, password)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(1, 30)

    # ---------- lifecycle ----------
    def start(self, timeout: float = 5.0) -> bool:
        try:
            self.client.connect(self.host, self.port, keepalive=30)
        except OSError as exc:
            log.warning("cannot reach MQTT broker at %s:%s (%s)", self.host, self.port, exc)
            return False
        self.client.loop_start()
        return self._connected.wait(timeout)

    def start_background(self) -> None:
        """Connect without blocking; paho keeps retrying if the broker isn't up yet."""
        self.client.connect_async(self.host, self.port, keepalive=30)
        self.client.loop_start()

    def stop(self) -> None:
        self.client.loop_stop()
        self.client.disconnect()

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    def _on_connect(self, client: mqtt.Client, userdata: Any, flags: Any, rc: Any, props: Any = None) -> None:
        if rc.is_failure:
            log.error("MQTT connection refused: %s", rc)
            return
        client.subscribe([("jarvis/devices/+/status", 1), ("jarvis/devices/+/telemetry", 0),
                          ("jarvis/devices/+/event", 1)])
        self._connected.set()
        log.debug("connected to MQTT broker %s:%s", self.host, self.port)

    def _on_disconnect(self, client: mqtt.Client, userdata: Any, flags: Any, rc: Any, props: Any = None) -> None:
        self._connected.clear()
        if rc.is_failure:
            log.warning("disconnected from MQTT broker (%s)", rc)

    # ---------- inbound ----------
    def _on_message(self, client: mqtt.Client, userdata: Any, msg: mqtt.MQTTMessage) -> None:
        parsed = parse_topic(msg.topic)
        if parsed is None or len(msg.payload) > MAX_PAYLOAD:
            self.invalid_messages += 1
            return
        device_id, channel = parsed
        dev = self.registry.get(device_id)
        if dev is None or not dev.enabled:
            # The broker ACL should already prevent this; ignore unknown devices.
            self.invalid_messages += 1
            return
        try:
            body = json.loads(msg.payload)
            st = self.state.setdefault(device_id, DeviceState())
            if channel == "status":
                s = StatusMsg.model_validate(body)
                st.online = s.state == "online"
                st.fw = s.fw or st.fw
                # A retained message is a replay of the device's last status, not a fresh sign of life.
                st.last_seen = float(s.ts) if msg.retain and s.ts else (st.last_seen if msg.retain else time.time())
            elif channel == "telemetry":
                t = TelemetryMsg.model_validate(body)
                st.telemetry.update(t.data)
                st.simulated = t.simulated
                st.last_seen = time.time()
                st.online = True
            elif channel == "event":
                if body.get("type") == "ack":
                    self._handle_ack(device_id, AckEvent.model_validate(body))
                else:
                    InputEvent.model_validate(body)
                st.last_seen = time.time()
            else:
                return
        except (ValueError, ValidationError):
            self.invalid_messages += 1
            log.warning("invalid %s message from %s dropped", channel, device_id)
            return
        self.recent.append((time.time(), device_id, channel, body))
        for fn in list(self.listeners):
            try:
                fn(device_id, channel, body)
            except Exception:  # listener bugs must not kill the MQTT thread
                log.exception("device listener failed")

    def _handle_ack(self, device_id: str, ack: AckEvent) -> None:
        with self._lock:
            if ack.id in self._seen_acks:
                return  # duplicate
            self._seen_acks[ack.id] = None
            while len(self._seen_acks) > 500:
                self._seen_acks.popitem(last=False)
            pending = self._pending.get(ack.id)
            if pending is None or pending.device_id != device_id:
                return  # late (already timed out) or spoofed from another device
            pending.ack = ack
            pending.event.set()

    # ---------- outbound ----------
    def send(self, device_id: str, cmd: str, args: dict[str, Any] | None = None,
             timeout: float = 3.0) -> CommandResult:
        dev = self.registry.get(device_id)
        if dev is None:
            return CommandResult("rejected", f"no paired device named '{device_id}'")
        if not dev.enabled:
            return CommandResult("rejected", f"device '{device_id}' is disabled")
        try:
            msg = build_command(dev.type, cmd, args or {}, ttl_s=timeout)
        except CommandRejected as exc:
            return CommandResult("rejected", str(exc))
        if not self.connected:
            return CommandResult("not_connected", "JARVIS is not connected to the MQTT broker", msg.id)
        st = self.state.get(device_id)
        if st is not None and not st.online:
            return CommandResult("offline", f"'{device_id}' is offline", msg.id)
        pending = _Pending(device_id)
        with self._lock:
            self._pending[msg.id] = pending
        try:
            info = self.client.publish(topic(device_id, "command"), msg.model_dump_json(), qos=1)
            if info.rc != mqtt.MQTT_ERR_SUCCESS:
                return CommandResult("not_connected", f"publish failed (rc={info.rc})", msg.id)
            got = pending.event.wait(timeout)
        finally:
            with self._lock:
                self._pending.pop(msg.id, None)
        rtt = round((time.perf_counter() - pending.sent_at) * 1000, 1)
        if not got or pending.ack is None:
            log.info("command timed out", extra={"device_id": device_id, "command_id": msg.id})
            return CommandResult("timeout", f"no acknowledgement from '{device_id}' within {timeout:g}s", msg.id)
        if not pending.ack.ok:
            return CommandResult("device_error", pending.ack.error or "device reported failure", msg.id, rtt,
                                 pending.ack.result)
        log.info("command acknowledged", extra={"device_id": device_id, "command_id": msg.id, "duration_ms": rtt})
        return CommandResult("acked", "acknowledged by device", msg.id, rtt, pending.ack.result)
