"""The brain: one entry point, handle(text) -> stream of events.

Order of decisions for every message:
  1. A pending confirmation ("Delete note 3?") is answered by yes / no.
  2. The fast path handles common commands without the model.
  3. Otherwise the local model answers, calling registered tools when needed.

The model never executes anything itself: it can only ask the tool registry,
which validates, permission-checks and audits every call. Replies about
actions are based on the tool's actual result.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.devices.protocol import DEVICE_TYPES

from . import router
from .builtin import Services, build_registry, device_summary
from .llm import LLMClient, LLMError
from .tools import Outcome, Permission, ToolContext

log = logging.getLogger("jarvis.brain")
MAX_TOOL_ROUNDS = 4
HISTORY_MESSAGES = 6


@dataclass
class BrainEvent:
    type: str  # text | tool | action | done | error
    text: str = ""
    data: dict[str, Any] = field(default_factory=dict)


class ThinkFilter:
    """Removes <think>...</think> blocks from a token stream (some models print their reasoning)."""

    def __init__(self) -> None:
        self.buf = ""
        self.inside = False

    def feed(self, chunk: str) -> str:
        self.buf += chunk
        out = ""
        while True:
            if self.inside:
                end = self.buf.find("</think>")
                if end < 0:
                    self.buf = self.buf[-8:]
                    return out
                self.buf = self.buf[end + 8:]
                self.inside = False
            else:
                start = self.buf.find("<think>")
                if start < 0:
                    safe = len(self.buf) - 7 if "<" in self.buf[-7:] else len(self.buf)
                    out += self.buf[:safe]
                    self.buf = self.buf[safe:]
                    return out
                out += self.buf[:start]
                self.buf = self.buf[start + 7:]
                self.inside = True

    def flush(self) -> str:
        rest, self.buf = ("" if self.inside else self.buf), ""
        return rest


TOOL_GROUPS: list[tuple[re.Pattern[str], tuple[str, ...]]] = [
    (re.compile(r"timer|alarm|countdown|remind|\b(minutes?|seconds?|hours?)\b", re.I),
     ("set_timer", "cancel_timer", "list_timers")),
    (re.compile(r"light|lamp|\bleds?\b|panel|colou?r|bright|dim|device|helmet|hud|sensor|temperature|humid|"
                r"\b(turn|switch)\b|\bon\b|\boff\b|mute", re.I), ("device_command", "list_devices")),
    (re.compile(r"remember|\bnotes?\b|forget|recall|memory|what did i (say|tell)", re.I),
     ("remember", "recall", "forget_note")),
    (re.compile(r"\d\s*[-+*/x×÷^%]\s*\d|\d\s*%|%\s*of|calculat|how (many|much)|percent|times|divided|plus|"
                r"minus|convert|square|root|power|\bsum\b|average|\bwhat'?s \d|\bwhat is \d", re.I),
     ("calculate",)),
    (re.compile(r"weather|rain|forecast|snow|sunny|umbrella|\bcold\b|\bhot\b|outside|wind", re.I),
     ("get_weather",)),
    (re.compile(r"announce|broadcast|speaker|everyone|\broom\b|kitchen|bedroom|living|upstairs|downstairs|"
                r"\b(say|tell)\b.*\b(in|to) the\b", re.I), ("announce",)),
    (re.compile(r"status|\bcpu\b|memory usage|\bram\b|server|uptime|online|health", re.I),
     ("system_status", "list_devices")),
    (re.compile(r"\btime\b|\bdate\b|\bday\b|today|tomorrow|tonight|clock|o'?clock", re.I), ("get_time",)),
]


def select_tools(*texts: str) -> set[str]:
    """Pick only the tools a request plausibly needs. Every tool description costs prompt time on a
    CPU (and granite4's hybrid layers can't reuse a cached prompt), so a plain question gets none."""
    joined = " ".join(texts)
    names: set[str] = set()
    for pat, tools in TOOL_GROUPS:
        if pat.search(joined):
            names.update(tools)
    return names


class Brain:
    def __init__(self, svc: Services, llm: LLMClient | None) -> None:
        self.svc = svc
        self.llm = llm
        self.registry = build_registry(svc)

    # ---------- helpers ----------
    def led_devices(self) -> list[str] | None:
        hub = self.svc.hub
        if hub is None:
            return None
        return [d.id for d in hub.registry.all() if d.enabled and "led.set" in DEVICE_TYPES.get(d.type, {})]

    STATIC_PROMPT = (
        "You are JARVIS, a helpful home assistant running locally on the user's own server. "
        "Replies are often spoken aloud: answer in one to three short sentences of plain text, "
        "no markdown, lists or emoji, unless the user asks for detail.\n"
        "Rules:\n"
        "- You can only act through the provided tools. To change anything (devices, timers, notes, "
        "announcements) you MUST call the tool; if no tool fits, say you can't do that.\n"
        "- Only say something was done if the tool result starts with OK. If it says FAILED or REFUSED, "
        "tell the user plainly. If it says it needs confirmation, ask that question and stop.\n"
        "- Use the calculate tool for maths when it is offered. Never invent sensor readings, times or facts."
    )

    async def context_prompt(self, tools: set[str] | None = None) -> str:
        """Things that change (time, devices, notes). Sent just before the question so the long
        static part above stays identical and the model can reuse its cache: much faster on CPU."""
        s = self.svc.settings
        now = dt.datetime.now().astimezone()
        notes = await asyncio.to_thread(self.svc.store.notes, "", 8)
        rooms = self.svc.satellites_online()
        parts = [f"Current context. Now: {now.strftime('%A %-d %B %Y, %H:%M')} ({now.tzname()})."]
        if s.jarvis_user_name:
            parts.append(f"The user's name is {s.jarvis_user_name}.")
        if s.jarvis_location:
            parts.append(f"Home location: {s.jarvis_location}.")
        devs = device_summary(self.svc) if tools is None or "device_command" in tools else ""
        if devs:
            parts.append("Devices for device_command (use the exact id and argument names):\n" + devs)
        if rooms and (tools is None or "announce" in tools):
            parts.append(f"Speakers online (rooms for announce): {', '.join(rooms)}.")
        if notes:
            parts.append("Saved notes (#id: text):\n" + "\n".join(f"#{n.id}: {n.text}" for n in notes))
        return "\n".join(parts)

    # ---------- main entry ----------
    async def handle(self, text: str, ctx: ToolContext) -> AsyncIterator[BrainEvent]:
        t0 = time.perf_counter()
        text = (text or "").strip()[:4000]
        if not text:
            yield BrainEvent("done", "", {"route": "empty", "ms": 0})
            return
        history = await asyncio.to_thread(self.svc.store.history, ctx.conversation_id, HISTORY_MESSAGES)
        await asyncio.to_thread(self.svc.store.add_message, ctx.conversation_id, "user", text, ctx.source)

        reply, route, stats = "", "", {}
        try:
            # 1. confirmation answers
            cid = self.registry.pending_for(ctx.conversation_id)
            norm = router.normalise(text)
            if cid and router.YES.match(norm):
                out = await self.registry.confirm(cid, ctx)
                yield self._tool_event(out)
                reply, route = (f"Done. {_cap(out.message)}." if out.ok else f"Sorry, that failed: {out.message}."), \
                    "confirm"
                yield BrainEvent("text", reply)
            elif cid and router.NO.match(norm):
                self.registry.cancel(cid, ctx)
                reply, route = "Okay, I won't.", "confirm"
                yield BrainEvent("text", reply)
            else:
                # 2. fast path
                fm = router.match(text, self.led_devices())
                if fm is not None and fm.action == "stop":
                    route = "fast"
                    yield BrainEvent("action", "stop")
                elif fm is not None and fm.tool:
                    out = await self.registry.invoke(fm.tool, fm.args, ToolContext(
                        f"{ctx.source}/fast", ctx.conversation_id, ctx.satellite_id))
                    yield self._tool_event(out)
                    reply, route = fm.phrase(out), "fast"
                    yield BrainEvent("text", reply)
                else:
                    # 3. the model
                    route = "llm"
                    async for ev in self._llm(text, history, ctx):
                        if ev.type == "text":
                            reply += ev.text
                        elif ev.type == "done":
                            stats = ev.data
                            continue
                        yield ev
        except LLMError as exc:
            log.warning("LLM error: %s", exc)
            reply = f"I can't reach my language model right now. {exc}"
            route = route or "llm"
            yield BrainEvent("error", reply)

        reply = reply.strip()
        if reply:
            await asyncio.to_thread(self.svc.store.add_message, ctx.conversation_id, "assistant", reply,
                                    "jarvis", route)
        yield BrainEvent("done", reply, {"route": route, "ms": round((time.perf_counter() - t0) * 1000), **stats})

    def _tool_event(self, out: Outcome) -> BrainEvent:
        return BrainEvent("tool", out.message, {"tool": out.tool, "status": out.status,
                                                "data": {k: v for k, v in out.data.items() if k != "state"}})

    async def _llm(self, text: str, history: list[Any], ctx: ToolContext) -> AsyncIterator[BrainEvent]:
        if self.llm is None:
            raise LLMError("No language model is configured.")
        messages: list[dict[str, Any]] = [{"role": "system", "content": self.STATIC_PROMPT}]
        for m in history:
            messages.append({"role": m.role, "content": m.content[:400]})
        # Short follow-ups ("and 5 minutes?") inherit the tools of the previous request.
        last_user = next((m.content for m in reversed(history) if m.role == "user"), "")
        wanted = select_tools(text, last_user) if len(text.split()) <= 5 else select_tools(text)
        messages.append({"role": "system", "content": await self.context_prompt(wanted)})
        messages.append({"role": "user", "content": text})
        tools: list[dict[str, Any]] | None = [t for t in self.registry.llm_schemas()
                                              if t["function"]["name"] in wanted] or None
        outcomes: list[Outcome] = []
        stats: dict[str, Any] = {}
        produced_after_tools = False
        all_said = ""
        for round_no in range(MAX_TOOL_ROUNDS):
            filt = ThinkFilter()
            said = ""
            calls = []
            async for ev in self.llm.chat(messages, tools):
                if ev.type == "text":
                    clean = filt.feed(ev.text)
                    if clean:
                        said += clean
                        yield BrainEvent("text", clean)
                elif ev.type == "tool_calls":
                    calls = ev.tool_calls
                elif ev.type == "done":
                    stats = ev.stats
            tail = filt.flush()
            if tail:
                said += tail
                yield BrainEvent("text", tail)
            all_said += said
            if not calls and not said.strip() and tools is not None and round_no < MAX_TOOL_ROUNDS - 1:
                # Nothing usable came back: usually the model tried to call a tool it wasn't offered,
                # which Ollama drops silently. Ask again without tools so it answers in words.
                log.info("empty reply with tools offered; retrying without tools")
                tools = None
                continue
            if outcomes and said.strip():
                produced_after_tools = True
            if not calls:
                break
            messages.append({"role": "assistant", "content": said, "tool_calls": [
                {"id": c.id, "function": {"name": c.name, "arguments": c.arguments}} for c in calls]})
            for c in calls[:4]:
                out = await self.registry.invoke(c.name, c.arguments, ctx)
                outcomes.append(out)
                yield self._tool_event(out)
                messages.append({"role": "tool", "content": out.for_model(), "tool_name": c.name,
                                 "tool_call_id": c.id})
            read_only = all(getattr(self.registry.get(c.name), "permission", None) is Permission.READ
                            for c in calls)
            if not read_only or round_no == MAX_TOOL_ROUNDS - 2:
                tools = None  # the action ran: now just phrase the answer (shorter prompt = faster)
        if not outcomes and CLAIM.search(all_said):
            # The model described an action but never called a tool: say so instead of letting it stand.
            log.warning("model claimed an action without a tool call: %r", all_said[:200])
            yield BrainEvent("text", " Correction: I didn't actually do that. No action was taken.",
                             {"guard": "claim_without_tool"})
        if outcomes and not produced_after_tools:
            # The model went quiet after the tools ran: report the real results ourselves.
            last = outcomes[-1]
            if last.status == "needs_confirmation":
                yield BrainEvent("text", last.message)
            elif last.ok:
                yield BrainEvent("text", f"Done. {_cap(last.message)}.")
            else:
                yield BrainEvent("text", f"Sorry, that didn't work: {last.message}.")
        yield BrainEvent("done", data={"llm": stats, "tools": [o.tool for o in outcomes]})


def _cap(text: str) -> str:
    text = text.strip().rstrip(".")
    return text[:1].upper() + text[1:] if text else text


CLAIM = re.compile(
    r"\b(i'?ve|i have|i just|has been|have been|is now|are now|successfully)\b[^.!?]{0,60}?\b(deleted|removed|"
    r"turned (on|off)|switched|saved|sent|cancell?ed|announced|started|stopped|created|updated|changed|"
    r"set (up|for|to))\b", re.I)

_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n+")


class SentenceSplitter:
    """Collects streamed text and releases whole sentences (so speech can start early)."""

    def __init__(self, min_chars: int = 12) -> None:
        self.buf = ""
        self.min = min_chars

    def feed(self, chunk: str) -> list[str]:
        self.buf += chunk
        out = []
        while True:
            m = _SENTENCE_END.search(self.buf)
            if not m:
                break
            cand = self.buf[:m.start()].strip()
            if len(cand) < self.min and m.end() < len(self.buf) and not self.buf[:m.start()].endswith("\n"):
                # very short ("Mr.", "OK.") - keep collecting
                nxt = _SENTENCE_END.search(self.buf, m.end())
                if not nxt:
                    break
                cand = self.buf[:nxt.start()].strip()
                self.buf = self.buf[nxt.end():]
            else:
                self.buf = self.buf[m.end():]
            if cand:
                out.append(cand)
        return out

    def flush(self) -> list[str]:
        rest, self.buf = self.buf.strip(), ""
        return [rest] if rest else []


def speakable(text: str) -> str:
    """Strip markdown and symbols that sound silly when read aloud."""
    t = re.sub(r"```.*?```", " ", text, flags=re.S)
    t = re.sub(r"[*_`#>|]+", "", t)
    t = re.sub(r"^\s*[-•]\s+", "", t, flags=re.M)
    t = re.sub(r"\[(.*?)\]\((.*?)\)", r"\1", t)
    t = t.replace("°C", " degrees").replace("°F", " degrees Fahrenheit").replace("%", " percent")
    return re.sub(r"\s+", " ", t).strip()
