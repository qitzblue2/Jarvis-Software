"""JARVIS device protocol v1 (MQTT + JSON). See docs/DEVICE_PROTOCOL.md.

Topics (device_id = [a-z0-9_-]{1,32}):
  jarvis/devices/{id}/status     device -> server, RETAINED, last-will "offline"
  jarvis/devices/{id}/telemetry  device -> server, periodic readings + heartbeat
  jarvis/devices/{id}/event      device -> server, button presses and command ACKs
  jarvis/devices/{id}/command    server -> device, QoS 1
"""

from __future__ import annotations

import time
import uuid
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

PROTOCOL_VERSION = 1
DEVICE_ID_PATTERN = r"^[a-z0-9_-]{1,32}$"
TOPIC_ROOT = "jarvis/devices"
Channel = Literal["status", "telemetry", "event", "command"]


def topic(device_id: str, channel: Channel) -> str:
    return f"{TOPIC_ROOT}/{device_id}/{channel}"


def parse_topic(t: str) -> tuple[str, str] | None:
    parts = t.split("/")
    if len(parts) != 4 or f"{parts[0]}/{parts[1]}" != TOPIC_ROOT:
        return None
    return parts[2], parts[3]


class _Msg(BaseModel):
    model_config = ConfigDict(extra="forbid")
    v: Literal[1] = 1


class StatusMsg(_Msg):
    state: Literal["online", "offline"]
    type: str | None = Field(None, max_length=40)
    fw: str | None = Field(None, max_length=40)
    ts: int | None = None


class TelemetryMsg(_Msg):
    ts: int | None = None
    data: dict[str, float | int | bool | str | None] = Field(default_factory=dict, max_length=32)
    simulated: bool = False


class AckEvent(_Msg):
    type: Literal["ack"]
    id: str = Field(min_length=8, max_length=40)
    ok: bool
    result: dict[str, Any] = Field(default_factory=dict)
    error: str | None = Field(None, max_length=200)


class InputEvent(_Msg):
    type: Literal["button", "alert", "boot"]
    data: dict[str, Any] = Field(default_factory=dict)


class CommandMsg(_Msg):
    id: str
    cmd: str
    args: dict[str, Any] = Field(default_factory=dict)
    expires: int  # unix seconds; devices with a synced clock reject late commands


# ---------------- command argument schemas ----------------


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NoArgs(_Args):
    pass


class LedSet(_Args):
    on: bool


class LedColor(_Args):
    r: Annotated[int, Field(ge=0, le=255)]
    g: Annotated[int, Field(ge=0, le=255)]
    b: Annotated[int, Field(ge=0, le=255)]


class LedBrightness(_Args):
    level: Annotated[int, Field(ge=0, le=100)]  # percent, firmware also caps current


class LedPattern(_Args):
    name: Literal["solid", "breathe", "blink", "rainbow", "off"]


class HudNotify(_Args):
    text: Annotated[str, Field(min_length=1, max_length=64)]
    level: Literal["info", "warn"] = "info"
    seconds: Annotated[int, Field(ge=1, le=15)] = 4


class HudMode(_Args):
    mode: Literal["normal", "minimal", "off"]


class MicMute(_Args):
    muted: bool


COMMON: dict[str, type[_Args]] = {"ping": NoArgs}
LEDS: dict[str, type[_Args]] = {
    "led.set": LedSet, "led.color": LedColor, "led.brightness": LedBrightness, "led.pattern": LedPattern,
}

# Device types and the ONLY commands each accepts. There is deliberately no motor/faceplate command.
DEVICE_TYPES: dict[str, dict[str, type[_Args]]] = {
    "esp32_status_panel": {**COMMON, **LEDS},
    "esp32_sensor_demo": {**COMMON},
    "helmet_v0": {**COMMON, **LEDS, "hud.notify": HudNotify, "hud.mode": HudMode, "mic.mute": MicMute},
}


class CommandRejected(ValueError):
    pass


def build_command(device_type: str, cmd: str, args: dict[str, Any], ttl_s: float) -> CommandMsg:
    allowed = DEVICE_TYPES.get(device_type)
    if allowed is None:
        raise CommandRejected(f"unknown device type '{device_type}'")
    schema = allowed.get(cmd)
    if schema is None:
        raise CommandRejected(f"'{cmd}' is not allowed for {device_type}. Allowed: {', '.join(sorted(allowed))}")
    try:
        clean = schema.model_validate(args).model_dump()
    except ValidationError as exc:
        err = exc.errors()[0]
        raise CommandRejected(f"invalid argument {'.'.join(map(str, err['loc']))}: {err['msg']}") from exc
    return CommandMsg(id=uuid.uuid4().hex, cmd=cmd, args=clean, expires=int(time.time() + max(1, ttl_s)))
