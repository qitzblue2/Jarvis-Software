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
import json
import logging
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any

from app.devices.protocol import DEVICE_TYPES

from . import router
from .builtin import Services, build_registry, device_summary
from .llm import LLMClient, LLMError, ToolCall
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
    """Removes <think>...</think> blocks from a token stream (some models print their reasoning), and
    catches <tool_call>...</tool_call> blocks that a model writes as text instead of a real tool call:
    those are kept in `captured` (never shown to the user) so the brain can run them properly."""

    TAGS = ("think", "tool_call")

    def __init__(self) -> None:
        self.buf = ""
        self.inside: str | None = None
        self.captured: list[str] = []
        self._cur = ""

    def feed(self, chunk: str) -> str:
        self.buf += chunk
        out = ""
        while True:
            if self.inside:
                end_tag = f"</{self.inside}>"
                end = self.buf.find(end_tag)
                if end < 0:
                    keep = len(end_tag) - 1
                    if len(self.buf) > keep:
                        if self.inside == "tool_call":
                            self._cur += self.buf[:-keep]
                        self.buf = self.buf[-keep:]
                    return out
                if self.inside == "tool_call":
                    self.captured.append(self._cur + self.buf[:end])
                    self._cur = ""
                self.buf = self.buf[end + len(end_tag):]
                self.inside = None
            else:
                found = sorted((i, t) for t in self.TAGS if (i := self.buf.find(f"<{t}>")) >= 0)
                if not found:
                    tail = self.buf[-10:]
                    safe = len(self.buf) - (len(tail) - tail.rfind("<")) if "<" in tail else len(self.buf)
                    out += self.buf[:safe]
                    self.buf = self.buf[safe:]
                    return out
                start, tag = found[0]
                out += self.buf[:start]
                self.buf = self.buf[start + len(tag) + 2:]
                self.inside = tag

    def flush(self) -> str:
        if self.inside == "tool_call":
            self.captured.append(self._cur + self.buf)
        rest = "" if self.inside else self.buf
        self.buf, self.inside, self._cur = "", None, ""
        return rest


def text_tool_calls(blocks: list[str], offered: set[str]) -> list[ToolCall]:
    """Turn <tool_call>{"name": ..., "arguments": {...}}</tool_call> text into real calls, but only for
    tools this request was offered (they still go through the registry's checks like any call)."""
    calls = []
    for i, raw in enumerate(blocks):
        try:
            obj = json.loads(raw.strip())
        except ValueError:
            continue
        if isinstance(obj, dict) and obj.get("name") in offered and isinstance(obj.get("arguments", {}), dict):
            calls.append(ToolCall(obj["name"], obj.get("arguments") or {}, f"text{i}"))
    return calls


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


# Only offered when the chat comes from the desktop app with access to that computer turned on.
PC_TOOL_GROUPS: list[tuple[re.Pattern[str], tuple[str, ...]]] = [
    (re.compile(r"\b(files?|folders?|director(y|ies)|documents?|downloads?|desktop|pictures?|photos?|videos?)\b|"
                r"\.(txt|md|csv|json|log|pdf|docx?|xlsx?|py|js|html?|ini|ya?ml)\b|\b(what'?s|look) in\b|"
                r"\b(find|search|where( is|'s)|locate|list|show|read)\b", re.I),
     ("pc_list_folder", "pc_find_files", "pc_read_file")),
    (re.compile(r"\b(write|save|create|make|new|draft|put)\b.*\b(file|folder|note|txt|document|list)\b|"
                r"\b(save|write) (it|this|that)\b", re.I), ("pc_write_file", "pc_make_folder")),
    (re.compile(r"\b(move|rename|copy|duplicate|organi[sz]e|sort|tidy|clean up)\b", re.I),
     ("pc_move", "pc_list_folder")),
    (re.compile(r"\b(delete|remove|trash|bin|get rid of)\b", re.I), ("pc_delete", "pc_find_files")),
    (re.compile(r"\b(open|launch|start|go to|visit|show me)\b|https?://|www\.|\.(com|org|net|io)\b|youtube|"
                r"spotify|browser|chrome|edge|firefox|notepad|explorer|word|excel|discord|steam", re.I), ("pc_open",)),
    (re.compile(r"volume|louder|quieter|\bmute|unmute|\bpause|\bplay\b|resume|skip|next (song|track)|previous|"
                r"\bsong\b|music|\block\b|screenshot|screen ?shot|clipboard|\bpaste|copied|notif|remind me on|"
                r"\b(my|the) (pc|computer|laptop)\b|\b(cpu|ram|disk|storage|battery)\b", re.I), ("pc_control",)),
    (re.compile(r"\b(command|terminal|powershell|cmd|shell|bash|script|install|uninstall|update|upgrade|"
                r"process(es)?|kill|ping|ipconfig|ifconfig|network|wifi|git|npm|pip|winget|choco|brew|apt|"
                r"running programs?|task ?manager)\b", re.I), ("pc_run_command",)),
]


def select_tools(*texts: str, pc: bool = False) -> set[str]:
    """Pick only the tools a request plausibly needs. Every tool description costs prompt time on a
    CPU (and granite4's hybrid layers can't reuse a cached prompt), so a plain question gets none."""
    joined = " ".join(texts)
    names: set[str] = set()
    for pat, tools in TOOL_GROUPS + (PC_TOOL_GROUPS if pc else []):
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
        "- Use the calculate tool for maths when it is offered. Never invent sensor readings, times or facts.\n"
        "- Call tools through the tool interface, never by writing tool-call text in your reply."
    )

    async def context_prompt(self, tools: set[str] | None = None, pc: Any = None) -> str:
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
        if pc is not None and tools and any(t.startswith("pc_") for t in tools):
            from .pc import pc_context
            parts.append(pc_context(pc.info))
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
                        f"{ctx.source}/fast", ctx.conversation_id, ctx.satellite_id, ctx.pc))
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
        pc = ctx.pc is not None
        wanted = select_tools(text, last_user, pc=pc) if len(text.split()) <= 5 else select_tools(text, pc=pc)
        if pc:
            allowed = set(ctx.pc.info.allow)
            from .pc import CATEGORY_OF
            wanted = {t for t in wanted if t not in CATEGORY_OF or CATEGORY_OF[t] in allowed}
        else:
            wanted = {t for t in wanted if not t.startswith("pc_")}
        messages.append({"role": "system", "content": await self.context_prompt(wanted, ctx.pc)})
        messages.append({"role": "user", "content": text})
        tools: list[dict[str, Any]] | None = [t for t in self.registry.llm_schemas()
                                              if t["function"]["name"] in wanted] or None
        offered = {t["function"]["name"] for t in tools or []}
        outcomes: list[Outcome] = []
        stats: dict[str, Any] = {}
        produced_after_tools = False
        nudged = claim_retried = False
        all_said = ""
        for round_no in range(MAX_TOOL_ROUNDS):
            filt = ThinkFilter()
            said = ""
            calls = []
            # While action tools are on offer and nothing has run yet, hold the (short) reply back until the
            # round ends: if it claims an action without calling a tool, the user never sees the false claim.
            hold = tools is not None and not outcomes and any(
                getattr(self.registry.get(n), "permission", None) is not Permission.READ for n in offered)
            async for ev in self.llm.chat(messages, tools):
                if ev.type == "text":
                    clean = filt.feed(ev.text)
                    if clean:
                        said += clean
                        if not hold:
                            yield BrainEvent("text", clean)
                elif ev.type == "tool_calls":
                    calls = ev.tool_calls
                elif ev.type == "done":
                    stats = ev.stats
            tail = filt.flush()
            if tail:
                said += tail
                if not hold:
                    yield BrainEvent("text", tail)
            if not calls and filt.captured:
                calls = text_tool_calls(filt.captured, offered)
                if calls:
                    log.info("model wrote %d tool call(s) as text; running them properly", len(calls))
            if hold and not calls and not claim_retried and (CLAIM.search(said) or CLAIM_SHORT.search(said)):
                claim_retried = True
                log.info("model claimed an action without a tool call; asking it to really do it: %r", said[:120])
                actions = sorted(n for n in offered
                                 if getattr(self.registry.get(n), "permission", None) is not Permission.READ)
                messages.append({"role": "assistant", "content": said})
                messages.append({"role": "user", "content": "That didn't happen: you didn't call a tool, so nothing "
                                 f"was done. Do it now by calling the tool ({', '.join(actions)}). If you can't, "
                                 "say so."})
                continue
            if hold and said:
                yield BrainEvent("text", said)
            all_said += said
            if not calls and not said.strip() and tools is not None and round_no < MAX_TOOL_ROUNDS - 1:
                # Nothing usable came back: usually a tool call the model server couldn't parse (or one for
                # a tool it wasn't offered). First ask once more with the tools and a nudge; after that,
                # without tools so it answers in words.
                if not nudged:
                    nudged = True
                    log.info("empty reply with tools offered; retrying with a nudge")
                    messages.append({"role": "system", "content": "Your last reply was empty. Call exactly one of "
                                     "the offered tools with valid JSON arguments, or answer in words."})
                    continue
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
            multi_step = any(c.name.startswith("pc_") for c in calls)  # computer tasks often need a next step
            if (not read_only and not multi_step) or round_no == MAX_TOOL_ROUNDS - 2:
                tools = None  # the action ran: now just phrase the answer (shorter prompt = faster)
        if not outcomes and (CLAIM.search(all_said) or CLAIM_SHORT.search(all_said)):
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
    r"set (up|for|to)|opened|moved|renamed|copied|locked|muted|launched|installed|ran)\b", re.I)

# "OK, deleted it." / "Done, the file is created." style claims.
CLAIM_SHORT = re.compile(
    r"(^|[.!?]\s+)(ok(ay)?|done|sure|alright|all set)\b[,.!:]?\s*[^.!?]{0,60}?\b(deleted|removed|created|moved|renamed|"
    r"copied|opened|launched|started|installed|saved|written|wrote|ran|executed|locked|muted|sent|announced|"
    r"cancell?ed|turned (on|off)|switched|set)\b", re.I)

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
