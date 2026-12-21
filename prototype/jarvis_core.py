"""J.A.R.V.I.S. core prototype: fast-path router + allowlisted tool registry.

This is a PROTOTYPE of the "brain" that sits between the user and any action.
It demonstrates the pipeline from the spec:

    Perception -> Interpretation -> Decision -> Execution -> Feedback

Nothing here calls an LLM or touches hardware. Real readings come from psutil
when it is installed; when it is not, the tool reports "unavailable" instead of
inventing a number.
"""

from __future__ import annotations

import datetime as dt
import ast
import operator
import re
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable

from pydantic import BaseModel, Field, ValidationError

# --------------------------------------------------------------------------
# Permissions
# --------------------------------------------------------------------------


class Permission(str, Enum):
    READ_ONLY = "read_only"
    LOW_RISK = "low_risk"
    CONFIRM_REQUIRED = "confirm_required"
    DISABLED_BY_DEFAULT = "disabled_by_default"


class ToolResult(BaseModel):
    ok: bool
    data: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


@dataclass
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    permission: Permission
    handler: Callable[[BaseModel], ToolResult]
    timeout_s: float = 2.0


@dataclass
class AuditEvent:
    at: str
    user: str
    tool: str
    args: dict[str, Any]
    decision: str
    result_ok: bool | None
    error: str | None


@dataclass
class Outcome:
    """What the orchestrator hands back to the UI."""

    status: str  # "done" | "failed" | "needs_confirmation" | "denied" | "to_llm"
    message: str
    tool: str | None = None
    result: ToolResult | None = None
    confirmation_id: str | None = None
    route_ms: float = 0.0


# --------------------------------------------------------------------------
# Tool registry (the ONLY way anything gets executed)
# --------------------------------------------------------------------------


class ToolRegistry:
    def __init__(self, enabled_sensitive: set[str] | None = None) -> None:
        self._tools: dict[str, Tool] = {}
        self._enabled_sensitive = enabled_sensitive or set()
        self._pending: dict[str, tuple[str, str, dict[str, Any]]] = {}
        self.audit: list[AuditEvent] = []

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool {tool.name}")
        self._tools[tool.name] = tool

    def names(self) -> list[str]:
        return sorted(self._tools)

    def _log(self, user: str, tool: str, args: dict[str, Any], decision: str,
             result: ToolResult | None) -> None:
        self.audit.append(AuditEvent(
            at=dt.datetime.now(dt.UTC).isoformat(), user=user, tool=tool,
            args=args, decision=decision,
            result_ok=None if result is None else result.ok,
            error=None if result is None else result.error,
        ))

    def invoke(self, user: str, name: str, raw_args: dict[str, Any],
               confirmed: bool = False) -> Outcome:
        # 1. tool must exist
        tool = self._tools.get(name)
        if tool is None:
            self._log(user, name, raw_args, "denied:unknown_tool", None)
            return Outcome("denied", f"No tool named '{name}' is registered.")
        # 2. validate arguments
        try:
            args = tool.args_model.model_validate(raw_args)
        except ValidationError as exc:
            self._log(user, name, raw_args, "denied:invalid_args", None)
            return Outcome("denied", f"Invalid arguments: {exc.errors()[0]['msg']}",
                           tool=name)
        clean = args.model_dump()
        # 3. permission policy
        if tool.permission is Permission.DISABLED_BY_DEFAULT and name not in self._enabled_sensitive:
            self._log(user, name, clean, "denied:disabled", None)
            return Outcome("denied", f"'{name}' is disabled until you enable it in Settings.",
                           tool=name)
        if tool.permission is Permission.CONFIRM_REQUIRED and not confirmed:
            cid = uuid.uuid4().hex[:8]
            self._pending[cid] = (user, name, clean)
            self._log(user, name, clean, "pending_confirmation", None)
            return Outcome("needs_confirmation",
                           f"'{name}' needs your confirmation. Confirm code: {cid}",
                           tool=name, confirmation_id=cid)
        # 4. execute exactly the registered handler
        start = time.perf_counter()
        try:
            result = tool.handler(args)
        except Exception as exc:  # tool failures are reported, never hidden
            result = ToolResult(ok=False, error=f"{type(exc).__name__}: {exc}")
        if time.perf_counter() - start > tool.timeout_s:
            result = ToolResult(ok=False, error="timed out")
        self._log(user, name, clean, "allowed", result)
        # 5. truthful feedback
        if result.ok:
            return Outcome("done", "OK", tool=name, result=result)
        return Outcome("failed", f"'{name}' failed: {result.error}", tool=name, result=result)

    def confirm(self, user: str, confirmation_id: str) -> Outcome:
        pending = self._pending.pop(confirmation_id, None)
        if pending is None or pending[0] != user:
            return Outcome("denied", "Unknown or expired confirmation.")
        _, name, args = pending
        return self.invoke(user, name, args, confirmed=True)


# --------------------------------------------------------------------------
# Example tools
# --------------------------------------------------------------------------


class NoArgs(BaseModel):
    model_config = {"extra": "forbid"}


class CalcArgs(BaseModel):
    model_config = {"extra": "forbid"}
    expression: str = Field(max_length=100)


class LedArgs(BaseModel):
    model_config = {"extra": "forbid"}
    device_id: str = Field(pattern=r"^[a-z0-9_-]{1,32}$")
    on: bool


class ServiceArgs(BaseModel):
    model_config = {"extra": "forbid"}
    service: str = Field(pattern=r"^(jarvis-voice|jarvis-vision)$")  # allowlist


def _time(_: BaseModel) -> ToolResult:
    now = dt.datetime.now().astimezone()
    return ToolResult(ok=True, data={"time": now.strftime("%H:%M"), "tz": str(now.tzinfo)})


def _system(_: BaseModel) -> ToolResult:
    try:
        import psutil  # type: ignore[import-untyped]
    except ImportError:
        return ToolResult(ok=False, error="psutil not installed; metrics unavailable")
    vm = psutil.virtual_memory()
    return ToolResult(ok=True, data={
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "ram_free_gb": round(vm.available / 1e9, 1),
        "ram_total_gb": round(vm.total / 1e9, 1),
    })


_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.Pow: operator.pow, ast.USub: operator.neg}


def _safe_eval(node: ast.AST) -> float:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        if isinstance(node.op, ast.Pow) and abs(_safe_eval(node.right)) > 100:
            raise ValueError("exponent too large")
        return _OPS[type(node.op)](_safe_eval(node.left), _safe_eval(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_safe_eval(node.operand))
    raise ValueError("only arithmetic is allowed")


def _calc(args: BaseModel) -> ToolResult:
    assert isinstance(args, CalcArgs)
    value = _safe_eval(ast.parse(args.expression, mode="eval").body)  # never eval()
    return ToolResult(ok=True, data={"value": value})


class FakeDeviceBus:
    """Stands in for MQTT. Success only when a device acknowledges."""

    def __init__(self) -> None:
        self.online: set[str] = set()

    def send(self, device_id: str, command: dict[str, Any]) -> bool:
        return device_id in self.online  # offline device => no ack


BUS = FakeDeviceBus()


def _led(args: BaseModel) -> ToolResult:
    assert isinstance(args, LedArgs)
    if not BUS.send(args.device_id, {"led": args.on}):
        return ToolResult(ok=False, error=f"no acknowledgement from {args.device_id}")
    return ToolResult(ok=True, data={"device": args.device_id, "led": args.on})


def _restart(args: BaseModel) -> ToolResult:
    assert isinstance(args, ServiceArgs)
    # Prototype: the real version calls a fixed systemd/docker API, never a shell string.
    return ToolResult(ok=False, error="service control not implemented in prototype")


def build_registry() -> ToolRegistry:
    r = ToolRegistry()
    r.register(Tool("time.now", "Current local time", NoArgs, Permission.READ_ONLY, _time))
    r.register(Tool("system.status", "CPU / RAM", NoArgs, Permission.READ_ONLY, _system))
    r.register(Tool("calc", "Arithmetic", CalcArgs, Permission.READ_ONLY, _calc))
    r.register(Tool("device.led", "Demo LED", LedArgs, Permission.LOW_RISK, _led))
    r.register(Tool("service.restart", "Restart an allowlisted service", ServiceArgs,
                    Permission.CONFIRM_REQUIRED, _restart))
    return r


# --------------------------------------------------------------------------
# Fast-path intent router (no LLM)
# --------------------------------------------------------------------------


@dataclass
class Intent:
    tool: str
    patterns: list[str]
    extract: Callable[[re.Match[str]], dict[str, Any]] = field(default=lambda m: {})


INTENTS: list[Intent] = [
    Intent("time.now", [r"\bwhat(?:'s| is) the time\b", r"\bwhat time is it\b"]),
    Intent("system.status", [r"\b(server|system) status\b", r"\bhow much (ram|memory)\b",
                             r"\bcpu (usage|load)\b"]),
    Intent("calc", [r"^(?:calculate|what is|what's)\s+(?P<expr>[\d\s+\-*/().^]+)\??$"],
           lambda m: {"expression": m["expr"].replace("^", "**").strip()}),
    Intent("device.led", [r"\bturn (?P<state>on|off) the (?P<dev>[a-z0-9_-]+) led\b"],
           lambda m: {"device_id": m["dev"], "on": m["state"] == "on"}),
    Intent("service.restart", [r"\brestart (?:the )?(?P<svc>jarvis-[a-z]+)\b"],
           lambda m: {"service": m["svc"]}),
]
_COMPILED = [(i, [re.compile(p, re.I) for p in i.patterns]) for i in INTENTS]


def route(text: str) -> tuple[str, dict[str, Any]] | None:
    t = text.strip()
    for intent, pats in _COMPILED:
        for p in pats:
            m = p.search(t)
            if m:
                return intent.tool, intent.extract(m)
    return None


class Orchestrator:
    def __init__(self, registry: ToolRegistry) -> None:
        self.registry = registry

    def handle(self, user: str, text: str) -> Outcome:
        start = time.perf_counter()
        hit = route(text)
        if hit is None:
            out = Outcome("to_llm", "No fast-path match; this would go to the local LLM.")
        else:
            out = self.registry.invoke(user, *hit)
        out.route_ms = round((time.perf_counter() - start) * 1000, 2)
        return out


if __name__ == "__main__":
    BUS.online.add("demo")
    orch = Orchestrator(build_registry())
    demo = [
        "What time is it?",
        "Check server status",
        "What is (2+3)*7?",
        "Turn on the demo LED",
        "Turn on the garage LED",
        "Restart jarvis-voice",
        "Tell me a joke about Tony Stark",
    ]
    for line in demo:
        o = orch.handle("admin", line)
        data = o.result.data if o.result and o.result.ok else ""
        print(f"> {line}\n  [{o.status}] {o.message} {data}  ({o.route_ms} ms)\n")
    if (cid := next((a for a in orch.registry._pending), None)):
        o = orch.registry.confirm("admin", cid)
        print(f"> (user confirms {cid})\n  [{o.status}] {o.message}\n")
    print("Audit log:")
    for a in orch.registry.audit:
        print(f"  {a.tool:16} {a.decision:22} ok={a.result_ok} {a.error or ''}")
