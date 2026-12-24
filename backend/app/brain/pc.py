"""Tools that act on the user's own computer, through the JARVIS desktop app.

The server never touches the computer itself. When the model calls a pc_* tool, the request
is sent down the chat stream to the desktop app that started this chat; the app checks it
against the user's own settings, asks with a native popup for anything risky (always for
commands), runs it and posts the real result back. Without that app connection (voice from a
Raspberry Pi, the web page, the CLI) every pc_* tool simply fails with an explanation.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from .tools import Permission, Tool, ToolContext, ToolRegistry, ToolResult

log = logging.getLogger("jarvis.pc")

CATEGORIES = ("files", "apps", "controls", "commands")
MAX_RESULT_CHARS = 6000  # what the model gets back (a small model has a small context)


class PcInfo(BaseModel):
    """What the desktop app tells the server about the computer at the start of a chat."""
    os: Literal["windows", "macos", "linux"]
    os_name: str = Field(default="", max_length=80)
    home: str = Field(max_length=500)
    folders: dict[str, str] = Field(default_factory=dict, max_length=12)
    allow: list[Literal["files", "apps", "controls", "commands"]] = Field(default_factory=list)


class PcResultIn(BaseModel):
    link: str = Field(max_length=64)
    id: str = Field(max_length=64)
    ok: bool
    message: str = Field(max_length=20000)
    data: dict[str, Any] = Field(default_factory=dict)


class PcLink:
    """One chat request's connection to the app on the user's computer."""

    def __init__(self, uid: int, info: PcInfo, emit: Callable[[dict[str, Any]], None]) -> None:
        self.id = uuid.uuid4().hex
        self.uid = uid
        self.info = info
        self._emit = emit
        self._waiting: dict[str, asyncio.Future[PcResultIn]] = {}

    async def call(self, tool: str, args: dict[str, Any], timeout: float) -> ToolResult:
        rid = uuid.uuid4().hex[:12]
        fut: asyncio.Future[PcResultIn] = asyncio.get_running_loop().create_future()
        self._waiting[rid] = fut
        self._emit({"type": "pc_request", "text": "", "data": {"link": self.id, "id": rid, "tool": tool,
                                                               "args": args}})
        try:
            res = await asyncio.wait_for(fut, timeout)
        except TimeoutError:
            return ToolResult(False, "your computer didn't answer in time (nothing was confirmed as done)")
        finally:
            self._waiting.pop(rid, None)
        msg = res.message if len(res.message) <= MAX_RESULT_CHARS else res.message[:MAX_RESULT_CHARS] + " …(cut)"
        return ToolResult(res.ok, msg, {k: v for k, v in res.data.items() if k in ("path", "exit_code", "count")})

    def resolve(self, res: PcResultIn) -> bool:
        fut = self._waiting.get(res.id)
        if fut is None or fut.done():
            return False
        fut.set_result(res)
        return True


LINKS: dict[str, PcLink] = {}


# ---------- tool arguments ----------
class PathArgs(BaseModel):
    path: str = Field(min_length=1, max_length=1000, description="full path, or relative to the user's home folder")


class FindArgs(BaseModel):
    name: str = Field(min_length=1, max_length=200, description="part of the file or folder name")
    folder: str = Field(default="", max_length=1000, description="where to search; empty = the user's home folder")


class WriteArgs(BaseModel):
    path: str = Field(min_length=1, max_length=1000)
    content: str = Field(max_length=100_000)
    overwrite: bool = Field(default=False, description="replace the file if it exists")


class MoveArgs(BaseModel):
    source: str = Field(min_length=1, max_length=1000)
    destination: str = Field(min_length=1, max_length=1000, description="new full path (use this to rename too)")
    copy_only: bool = Field(default=False, description="true = copy, keep the original")


class OpenArgs(BaseModel):
    target: str = Field(min_length=1, max_length=1000, description="an app name, a file/folder path or a web address")


class ControlArgs(BaseModel):
    action: Literal["volume_up", "volume_down", "volume_set", "mute", "play_pause", "next_track",
                    "previous_track", "lock_screen", "screenshot", "notify", "clipboard_read",
                    "clipboard_write", "system_info"]
    value: str = Field(default="", max_length=5000,
                       description="volume_set: 0-100; notify / clipboard_write: the text")


class CommandArgs(BaseModel):
    command: str = Field(min_length=1, max_length=2000,
                         description="one command for the computer's shell (PowerShell on Windows)")
    reason: str = Field(default="", max_length=200, description="why, in a few words (shown to the user)")


# (name, category, description, args, permission, timeout)
SPECS: list[tuple[str, str, str, type[BaseModel], Permission, float]] = [
    ("pc_list_folder", "files", "List what is in a folder on the user's computer.", PathArgs, Permission.READ, 30),
    ("pc_find_files", "files", "Search the user's computer for files or folders by name.", FindArgs,
     Permission.READ, 45),
    ("pc_read_file", "files", "Read a text file on the user's computer.", PathArgs, Permission.READ, 30),
    ("pc_write_file", "files", "Create (or overwrite) a text file on the user's computer.", WriteArgs,
     Permission.LOW, 150),
    ("pc_make_folder", "files", "Create a folder on the user's computer.", PathArgs, Permission.LOW, 150),
    ("pc_move", "files", "Move, rename or copy a file or folder on the user's computer.", MoveArgs,
     Permission.LOW, 150),
    ("pc_delete", "files", "Move a file or folder on the user's computer to the recycle bin.", PathArgs,
     Permission.LOW, 150),
    ("pc_open", "apps", "Open an app, a file, a folder or a website on the user's computer.", OpenArgs,
     Permission.LOW, 150),
    ("pc_control", "controls", "Control the user's computer: volume, media keys, lock screen, screenshot, "
     "notification, clipboard, or get system info (CPU, memory, disk).", ControlArgs, Permission.LOW, 150),
    ("pc_run_command", "commands", "Run one shell command on the user's computer and get its output. "
     "The user must approve it first. Prefer the other pc_ tools when one fits.", CommandArgs,
     Permission.LOW, 210),
]
CATEGORY_OF = {name: cat for name, cat, *_ in SPECS}


def _handler(name: str, category: str, timeout: float) -> Callable[[Any, ToolContext], Any]:
    async def run(args: BaseModel, ctx: ToolContext) -> ToolResult:
        link: PcLink | None = ctx.pc
        if link is None:
            return ToolResult(False, "I can only use your computer when you chat from the JARVIS desktop app on it, "
                                     "with access to this computer turned on in the app's settings")
        if category not in link.info.allow:
            return ToolResult(False, f"'{category}' access is turned off in the JARVIS app's settings on your computer")
        return await link.call(name, args.model_dump(mode="json"), timeout - 5)

    return run


def register_pc_tools(reg: ToolRegistry) -> None:
    for name, cat, desc, args, perm, timeout in SPECS:
        reg.register(Tool(name, desc, args, perm, _handler(name, cat, timeout), timeout_s=timeout))


def pc_context(info: PcInfo) -> str:
    """The part of the prompt that tells the model about the computer (only sent with pc_ tools)."""
    os_label = info.os_name or info.os
    lines = [f"The user's computer ({os_label}) can be used through the pc_ tools. Home folder: {info.home}."]
    if info.folders:
        lines.append("Folders: " + ", ".join(f"{k} = {v}" for k, v in info.folders.items()) + ".")
    if info.os == "windows":
        lines.append("Use Windows paths. Commands run in PowerShell.")
    lines.append("To do anything on the computer you must call a pc_ tool in this reply, every time (earlier "
                 "replies in this chat don't show their tool calls; never just say it's done). Never guess a "
                 "command's output. Report only what the tool result says; if the user declined, say so.")
    return " ".join(lines)
