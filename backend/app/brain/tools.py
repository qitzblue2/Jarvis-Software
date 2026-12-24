"""The tool registry: the ONLY way the brain can make anything happen.

- Every tool has a pydantic argument model; invalid arguments are refused.
- Every tool has a permission level; "confirm" tools wait for an explicit yes.
- Tools are registered in code at start-up only; none can be added at runtime.
- The server itself has no shell, code-execution or file-system tool. The pc_* tools
  (pc.py) act only on the user's own computer, and only through the desktop app there,
  which applies the user's settings and asks before anything risky.
- Every attempt (allowed, denied, pending) is written to the audit log.
- Results are reported truthfully: a tool only "succeeds" if its handler says so.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ValidationError

log = logging.getLogger("jarvis.tools")


class Permission(StrEnum):
    READ = "read"  # looks something up
    LOW = "low"  # small, reversible action (LED, timer, note)
    CONFIRM = "confirm"  # needs a spoken/typed "yes" first
    DISABLED = "disabled"  # registered but refused


@dataclass
class ToolResult:
    ok: bool
    message: str  # short, human readable; also what the model sees
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolContext:
    source: str  # "web:sam", "cli", "satellite:kitchen", "fast-path"
    conversation_id: str
    satellite_id: str | None = None
    pc: Any = None  # app.brain.pc.PcLink when the chat comes from the desktop app with PC access on


@dataclass
class Outcome:
    status: str  # done | failed | denied | needs_confirmation
    message: str
    tool: str
    data: dict[str, Any] = field(default_factory=dict)
    confirmation_id: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "done"

    def for_model(self) -> str:
        if self.status == "needs_confirmation":
            return f"NOT DONE YET: needs the user's confirmation. Ask: {self.message}"
        prefix = {"done": "OK", "failed": "FAILED", "denied": "REFUSED"}[self.status]
        return f"{prefix}: {self.message}"


Handler = Callable[[Any, ToolContext], Awaitable[ToolResult]]


@dataclass
class Tool:
    name: str
    description: str
    args_model: type[BaseModel]
    permission: Permission
    handler: Handler
    timeout_s: float = 10.0
    confirm_prompt: Callable[[Any], str] | None = None


class ToolRegistry:
    def __init__(self, audit: Callable[[str, str, dict[str, Any], str, bool | None, str], None] | None = None
                 ) -> None:
        self._tools: dict[str, Tool] = {}
        self._pending: dict[str, tuple[str, str, dict[str, Any], float]] = {}  # id -> conv, tool, args, ts
        self._audit = audit

    def register(self, tool: Tool) -> None:
        if tool.name in self._tools:
            raise ValueError(f"duplicate tool {tool.name}")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def tools(self) -> list[Tool]:
        return [self._tools[k] for k in sorted(self._tools)]

    def llm_schemas(self) -> list[dict[str, Any]]:
        out = []
        for t in self.tools():
            if t.permission is Permission.DISABLED:
                continue
            schema = t.args_model.model_json_schema()
            schema.pop("title", None)
            for prop in schema.get("properties", {}).values():
                prop.pop("title", None)
            out.append({"type": "function", "function": {"name": t.name, "description": t.description,
                                                         "parameters": schema}})
        return out

    def _log(self, ctx: ToolContext, tool: str, args: dict[str, Any], decision: str, ok: bool | None,
             message: str) -> None:
        if self._audit is None:
            return
        try:
            self._audit(ctx.source, tool, args, decision, ok, message)
        except Exception:  # an audit failure must be visible in logs but not crash the reply
            log.exception("audit write failed")

    async def invoke(self, name: str, raw_args: dict[str, Any] | None, ctx: ToolContext,
                     confirmed: bool = False) -> Outcome:
        raw_args = raw_args or {}
        tool = self._tools.get(name)
        if tool is None:
            self._log(ctx, name, raw_args, "denied:unknown_tool", None, "")
            return Outcome("denied", f"there is no tool called '{name}'", name)
        try:
            args = tool.args_model.model_validate(raw_args)
        except ValidationError as exc:
            err = exc.errors()[0]
            where = ".".join(str(x) for x in err.get("loc", ())) or "arguments"
            msg = f"invalid {where}: {err.get('msg')}"
            self._log(ctx, name, raw_args, "denied:invalid_args", None, msg)
            return Outcome("denied", msg, name)
        clean = args.model_dump(mode="json")
        if tool.permission is Permission.DISABLED:
            self._log(ctx, name, clean, "denied:disabled", None, "")
            return Outcome("denied", f"'{name}' is disabled", name)
        if tool.permission is Permission.CONFIRM and not confirmed:
            cid = uuid.uuid4().hex[:8]
            self._expire()
            self._pending[cid] = (ctx.conversation_id, name, clean, time.time())
            prompt = tool.confirm_prompt(args) if tool.confirm_prompt else f"Should I run {name}?"
            self._log(ctx, name, clean, "pending_confirmation", None, prompt)
            return Outcome("needs_confirmation", prompt, name, confirmation_id=cid)
        t0 = time.perf_counter()
        try:
            result = await asyncio.wait_for(tool.handler(args, ctx), timeout=tool.timeout_s)
        except TimeoutError:
            result = ToolResult(False, f"timed out after {tool.timeout_s:.0f}s")
        except Exception as exc:  # report, never hide
            log.exception("tool %s crashed", name)
            result = ToolResult(False, f"{type(exc).__name__}: {exc}")
        ms = round((time.perf_counter() - t0) * 1000)
        self._log(ctx, name, clean, "allowed", result.ok, result.message)
        data = {**result.data, "ms": ms}
        return Outcome("done" if result.ok else "failed", result.message, name, data)

    # ---------- confirmations ----------
    def _expire(self, max_age_s: float = 120) -> None:
        now = time.time()
        for cid in [k for k, v in self._pending.items() if now - v[3] > max_age_s]:
            self._pending.pop(cid, None)

    def pending_for(self, conversation_id: str) -> str | None:
        self._expire()
        for cid, (conv, *_rest) in self._pending.items():
            if conv == conversation_id:
                return cid
        return None

    async def confirm(self, cid: str, ctx: ToolContext) -> Outcome:
        self._expire()
        item = self._pending.pop(cid, None)
        if item is None or item[0] != ctx.conversation_id:
            return Outcome("denied", "there is nothing waiting for confirmation", "confirm")
        _conv, name, args, _ts = item
        return await self.invoke(name, args, ctx, confirmed=True)

    def cancel(self, cid: str, ctx: ToolContext | None = None) -> bool:
        item = self._pending.pop(cid, None)
        if item is not None and ctx is not None:
            self._log(ctx, item[1], item[2], "declined", False, "user said no")
        return item is not None
