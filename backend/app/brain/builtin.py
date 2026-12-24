"""Built-in tools. Each one does one small, checkable thing and reports the real result."""

from __future__ import annotations

import ast
import asyncio
import datetime as dt
import operator
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import psutil
from pydantic import BaseModel, Field, model_validator

from app.core.config import Settings
from app.db.store import Store

from .timers import TimerService, human_duration
from .tools import Permission, Tool, ToolContext, ToolRegistry, ToolResult

Announcer = Callable[[str, str | None], Awaitable[list[str]]]


@dataclass
class Services:
    settings: Settings
    store: Store
    timers: TimerService
    hub: Any = None  # app.devices.hub.DeviceHub | None
    announcer: Announcer | None = None
    satellites_online: Callable[[], list[str]] = field(default=lambda: [])
    started_at: float = field(default_factory=time.time)


class NoArgs(BaseModel):
    pass


# ---------------- time ----------------
async def get_time(_a: NoArgs, _c: ToolContext) -> ToolResult:
    now = dt.datetime.now().astimezone()
    spoken = now.strftime("%-I:%M %p").replace("AM", "a.m.").replace("PM", "p.m.")
    return ToolResult(True, f"It is {spoken} on {now.strftime('%A %-d %B %Y')}.",
                      {"iso": now.isoformat(timespec="seconds"), "time": spoken,
                       "date": now.strftime("%A %-d %B %Y")})


# ---------------- calculator ----------------
_OPS: dict[type, Callable[..., Any]] = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
    ast.USub: operator.neg, ast.UAdd: operator.pos,
}


def safe_eval(expr: str) -> float:
    """Arithmetic only: numbers and + - * / // % ** ( ). No names, calls or attributes."""
    expr = expr.replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", "")

    def ev(node: ast.AST) -> float:
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, int | float) and not isinstance(node.value,
                                                                                                    bool):
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow) and (abs(right) > 100 or abs(left) > 1e6):
                raise ValueError("number too large")
            return float(_OPS[type(node.op)](left, right))
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
            return float(_OPS[type(node.op)](ev(node.operand)))
        raise ValueError("only arithmetic is allowed")

    if len(expr) > 200:
        raise ValueError("expression too long")
    return ev(ast.parse(expr, mode="eval"))


def fmt_number(x: float) -> str:
    if abs(x - round(x)) < 1e-9:
        return f"{int(round(x)):,}"
    return f"{x:,.4f}".rstrip("0").rstrip(".")


class CalcArgs(BaseModel):
    expression: str = Field(description="arithmetic, e.g. '12.5 * 4 + 3'", max_length=200)


async def calculate(a: CalcArgs, _c: ToolContext) -> ToolResult:
    try:
        val = safe_eval(a.expression)
    except ZeroDivisionError:
        return ToolResult(False, "that divides by zero")
    except (ValueError, SyntaxError) as exc:
        return ToolResult(False, f"can't calculate that: {exc}")
    return ToolResult(True, f"{a.expression} = {fmt_number(val)}", {"value": val})


def build_registry(svc: Services) -> ToolRegistry:
    reg = ToolRegistry(audit=svc.store.audit)
    s = svc.settings

    reg.register(Tool("get_time", "Get the current local time and date.", NoArgs, Permission.READ, get_time))
    reg.register(Tool("calculate", "Do exact arithmetic. Use this for any calculation.", CalcArgs,
                      Permission.READ, calculate))

    # ---------------- timers ----------------
    class TimerArgs(BaseModel):
        hours: float = Field(default=0, ge=0, le=24)
        minutes: float = Field(default=0, ge=0, le=1440)
        seconds: float = Field(default=0, ge=0, le=86400)
        label: str = Field(default="", max_length=40, description="optional name, e.g. 'pasta'")

        @model_validator(mode="after")
        def _total(self) -> TimerArgs:
            if self.hours * 3600 + self.minutes * 60 + self.seconds < 1:
                raise ValueError("give a duration (hours, minutes and/or seconds)")
            return self

    async def set_timer(a: TimerArgs, c: ToolContext) -> ToolResult:
        secs = a.hours * 3600 + a.minutes * 60 + a.seconds
        try:
            t = svc.timers.add(secs, a.label, c.satellite_id)
        except ValueError as exc:
            return ToolResult(False, str(exc))
        name = f"{a.label} timer" if a.label else "timer"
        return ToolResult(True, f"{name} set for {human_duration(secs)}", t.public())

    class CancelArgs(BaseModel):
        label: str = Field(default="", max_length=40, description="which timer; empty = all timers")

    async def cancel_timer(a: CancelArgs, _c: ToolContext) -> ToolResult:
        hit = svc.timers.cancel(a.label)
        if not hit:
            return ToolResult(False, "there is no matching timer running")
        return ToolResult(True, f"cancelled {len(hit)} timer{'s' if len(hit) != 1 else ''}")

    async def list_timers(_a: NoArgs, _c: ToolContext) -> ToolResult:
        ts = svc.timers.list()
        if not ts:
            return ToolResult(True, "no timers are running", {"timers": []})
        desc = "; ".join(f"{t.label or 'timer'}: {human_duration(t.remaining())} left" for t in ts)
        return ToolResult(True, desc, {"timers": [t.public() for t in ts]})

    reg.register(Tool("set_timer", "Start a countdown timer.", TimerArgs, Permission.LOW, set_timer))
    reg.register(Tool("cancel_timer", "Cancel a running timer (or all timers).", CancelArgs, Permission.LOW,
                      cancel_timer))
    reg.register(Tool("list_timers", "List running timers and the time left.", NoArgs, Permission.READ,
                      list_timers))

    # ---------------- memory ----------------
    class RememberArgs(BaseModel):
        fact: str = Field(min_length=2, max_length=500, description="the fact to remember, in one sentence")

    async def remember(a: RememberArgs, _c: ToolContext) -> ToolResult:
        n = await asyncio.to_thread(svc.store.add_note, a.fact)
        return ToolResult(True, f"saved note #{n.id}: {n.text}", {"id": n.id})

    class RecallArgs(BaseModel):
        query: str = Field(default="", max_length=200, description="words to search for; empty = recent notes")

    async def recall(a: RecallArgs, _c: ToolContext) -> ToolResult:
        notes = await asyncio.to_thread(svc.store.notes, a.query, 8)
        if not notes:
            return ToolResult(True, "no matching notes", {"notes": []})
        return ToolResult(True, " | ".join(f"#{n.id}: {n.text}" for n in notes),
                          {"notes": [{"id": n.id, "text": n.text} for n in notes]})

    class ForgetArgs(BaseModel):
        note_id: int = Field(ge=1)

    async def forget(a: ForgetArgs, _c: ToolContext) -> ToolResult:
        ok = await asyncio.to_thread(svc.store.delete_note, a.note_id)
        return ToolResult(ok, f"deleted note #{a.note_id}" if ok else f"there is no note #{a.note_id}")

    reg.register(Tool("remember", "Save a fact about the user or home for later (long-term memory).",
                      RememberArgs, Permission.LOW, remember))
    reg.register(Tool("recall", "Search the saved notes / long-term memory.", RecallArgs, Permission.READ, recall))
    reg.register(Tool("forget_note", "Delete one saved note by its number.", ForgetArgs, Permission.CONFIRM,
                      forget, confirm_prompt=lambda a: f"Delete note number {a.note_id}?"))

    # ---------------- devices ----------------
    class DeviceArgs(BaseModel):
        device: str = Field(max_length=64, description="device id or name, e.g. 'desk_panel'")
        command: str = Field(max_length=32, description="e.g. 'led.set', 'led.color', 'led.brightness'")
        args: dict[str, Any] = Field(default_factory=dict,
                                     description="e.g. {'on': true} or {'r':255,'g':0,'b':0} or {'level':50}")

    def _resolve(name: str) -> Any:
        if svc.hub is None:
            return None
        devs = svc.hub.registry.all()
        key = name.strip().lower().replace(" ", "_")
        for d in devs:
            if d.id.lower() == key or (d.name and d.name.strip().lower() == name.strip().lower()):
                return d
        return None

    async def device_command(a: DeviceArgs, c: ToolContext) -> ToolResult:
        if svc.hub is None:
            return ToolResult(False, "device control is not connected (MQTT broker not reachable)")
        dev = _resolve(a.device)
        if dev is None:
            known = ", ".join(d.id for d in svc.hub.registry.all()) or "none paired"
            return ToolResult(False, f"no device called '{a.device}' (known: {known})")
        res = await asyncio.to_thread(svc.hub.send, dev.id, a.command, a.args, s.device_command_timeout_s)
        msg = {"acked": f"{dev.id} confirmed '{a.command}'", "offline": f"{dev.id} is offline",
               "timeout": f"{dev.id} did not confirm in time - it may not have happened",
               "device_error": f"{dev.id} reported an error: {res.message}",
               "rejected": f"refused: {res.message}",
               "not_connected": "not connected to the MQTT broker"}[res.status]
        return ToolResult(res.ok, msg, {"status": res.status, "rtt_ms": res.rtt_ms, "state": res.result})

    async def list_devices(_a: NoArgs, _c: ToolContext) -> ToolResult:
        if svc.hub is None:
            return ToolResult(False, "device control is not connected")
        return ToolResult(True, device_summary(svc) or "no devices are paired")

    reg.register(Tool("device_command", "Send a command to a paired device. Only the listed commands are allowed.",
                      DeviceArgs, Permission.LOW, device_command, timeout_s=s.device_command_timeout_s + 5))
    reg.register(Tool("list_devices", "List devices, online state, commands and readings.", NoArgs,
                      Permission.READ, list_devices))

    # ---------------- announcements ----------------
    class AnnounceArgs(BaseModel):
        text: str = Field(min_length=1, max_length=300)
        room: str = Field(default="", max_length=64, description="satellite/room name; empty = all rooms")

    async def announce(a: AnnounceArgs, _c: ToolContext) -> ToolResult:
        if svc.announcer is None:
            return ToolResult(False, "no speakers are connected")
        reached = await svc.announcer(a.text, a.room or None)
        if not reached:
            return ToolResult(False, f"no speaker {'called ' + a.room + ' ' if a.room else ''}is online")
        return ToolResult(True, f"announced in {', '.join(reached)}", {"rooms": reached})

    reg.register(Tool("announce", "Say something out loud on the house speakers (one room or all).",
                      AnnounceArgs, Permission.LOW, announce, timeout_s=60))

    # ---------------- weather ----------------
    class WeatherArgs(BaseModel):
        location: str = Field(default="", max_length=80, description="city, e.g. 'Paris,FR'; empty = home")

    async def weather(a: WeatherArgs, _c: ToolContext) -> ToolResult:
        if not s.openweather_api_key:
            return ToolResult(False, "weather isn't set up: add an OpenWeatherMap key with ./jarvis keys")
        place = a.location or s.jarvis_location
        if not place:
            return ToolResult(False, "no location given and JARVIS_LOCATION is not set in .env")
        async with httpx.AsyncClient(timeout=10) as client:
            r = await client.get("https://api.openweathermap.org/data/2.5/weather",
                                 params={"q": place, "appid": s.openweather_api_key, "units": "metric"})
        if r.status_code == 404:
            return ToolResult(False, f"couldn't find a place called '{place}'")
        if r.status_code != 200:
            return ToolResult(False, f"the weather service answered {r.status_code}")
        d = r.json()
        desc = d["weather"][0]["description"]
        m = d["main"]
        text = (f"{d.get('name', place)}: {desc}, {m['temp']:.0f}°C (feels like {m['feels_like']:.0f}°C), "
                f"humidity {m['humidity']}%, wind {d.get('wind', {}).get('speed', 0):.0f} m/s")
        return ToolResult(True, text, {"temp_c": m["temp"], "description": desc})

    reg.register(Tool("get_weather", "Current weather for a city (needs an OpenWeatherMap key).", WeatherArgs,
                      Permission.READ, weather, timeout_s=15))

    # ---------------- system ----------------
    async def system_status(_a: NoArgs, _c: ToolContext) -> ToolResult:
        vm = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=0.3)
        up = human_duration(time.time() - svc.started_at)
        sats = svc.satellites_online()
        devs = svc.hub.registry.all() if svc.hub else []
        online = [d.id for d in devs if svc.hub and svc.hub.state.get(d.id) and svc.hub.state[d.id].online]
        text = (f"CPU {cpu:.0f}%, memory {vm.percent:.0f}% used ({vm.available / 2**30:.1f} GB free), "
                f"JARVIS up {up}, model {s.jarvis_model}, speakers online: {len(sats)}, "
                f"devices online: {len(online)} of {len(devs)}")
        return ToolResult(True, text, {"cpu": cpu, "mem_percent": vm.percent, "satellites": sats,
                                       "devices_online": online})

    reg.register(Tool("system_status", "Server health: CPU, memory, uptime, speakers, devices.",
                      NoArgs, Permission.READ, system_status))
    if s.jarvis_pc_access:
        from .pc import register_pc_tools
        register_pc_tools(reg)
    return reg


def device_summary(svc: Services) -> str:
    if svc.hub is None:
        return ""
    from app.devices.protocol import DEVICE_TYPES

    lines = []
    for d in svc.hub.registry.all():
        if not d.enabled:
            continue
        st = svc.hub.state.get(d.id)
        online = bool(st and st.online)
        allowed = DEVICE_TYPES.get(d.type, {})
        cmds = ", ".join(f"{c}{{{','.join(m.model_fields)}}}" if m.model_fields else c
                         for c, m in sorted(allowed.items())) or "none"
        tele = ""
        if st and st.telemetry:
            shown = {k: v for k, v in st.telemetry.items() if k not in ("v", "ts", "uptime_s")}
            tele = f"; readings {shown}"
            if st.simulated:
                tele += " (SIMULATED device)"
        lines.append(f"- {d.id} ({d.name or d.type}, {'online' if online else 'OFFLINE'}): commands {cmds}{tele}")
    return "\n".join(lines)
