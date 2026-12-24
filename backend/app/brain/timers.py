"""Kitchen-style timers. When one finishes, JARVIS says so in the room that set it."""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger("jarvis.timers")
MAX_TIMERS = 20


@dataclass
class Timer:
    id: str
    label: str
    seconds: float
    due: float
    satellite_id: str | None
    task: asyncio.Task[None] | None = field(default=None, repr=False)

    def remaining(self) -> float:
        return max(0.0, self.due - time.time())

    def public(self) -> dict[str, Any]:
        return {"id": self.id, "label": self.label, "remaining_s": round(self.remaining()),
                "satellite": self.satellite_id}


def human_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    if s or not parts:
        parts.append(f"{s} second{'s' if s != 1 else ''}")
    return " and ".join(parts) if len(parts) <= 2 else f"{parts[0]}, {parts[1]} and {parts[2]}"


class TimerService:
    def __init__(self, notify: Callable[[str, str | None], Awaitable[None]] | None = None) -> None:
        self.timers: dict[str, Timer] = {}
        self.notify = notify
        self.fired: deque[dict[str, Any]] = deque(maxlen=50)

    def add(self, seconds: float, label: str = "", satellite_id: str | None = None) -> Timer:
        if not 1 <= seconds <= 24 * 3600:
            raise ValueError("timers can be 1 second to 24 hours long")
        if len(self.timers) >= MAX_TIMERS:
            raise ValueError(f"there are already {MAX_TIMERS} timers running")
        t = Timer(uuid.uuid4().hex[:6], label.strip()[:40], seconds, time.time() + seconds, satellite_id)
        t.task = asyncio.get_running_loop().create_task(self._run(t))
        self.timers[t.id] = t
        return t

    async def _run(self, t: Timer) -> None:
        try:
            await asyncio.sleep(t.seconds)
        except asyncio.CancelledError:
            return
        self.timers.pop(t.id, None)
        name = f"{t.label} timer" if t.label else f"{human_duration(t.seconds)} timer"
        text = f"Your {name} is done."
        self.fired.append({"ts": time.time(), "text": text, "satellite": t.satellite_id})
        log.info("timer %s fired", t.id)
        if self.notify:
            try:
                await self.notify(text, t.satellite_id)
            except Exception:
                log.exception("timer announcement failed")

    def cancel(self, label: str = "") -> list[Timer]:
        label = label.strip().lower()
        hit = [t for t in self.timers.values()
               if not label or label in ("all", "timer", "timers") or label in t.label.lower()]
        for t in hit:
            if t.task:
                t.task.cancel()
            self.timers.pop(t.id, None)
        return hit

    def list(self) -> list[Timer]:
        return sorted(self.timers.values(), key=lambda t: t.due)

    def shutdown(self) -> None:
        for t in list(self.timers.values()):
            if t.task:
                t.task.cancel()
        self.timers.clear()
