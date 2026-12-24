"""Fast path: common commands answered without the language model.

Each rule turns a sentence into ONE registered tool call (still validated,
permission-checked and audited by the registry) plus a fixed way to phrase the
result. Anything that doesn't match cleanly goes to the model instead.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .tools import Outcome

_NUM_WORDS = {
    "zero": 0, "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20,
    "thirty": 30, "forty": 40, "forty-five": 45, "fifty": 50, "sixty": 60, "ninety": 90, "couple": 2,
}
_UNITS = {"h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600, "m": 60, "min": 60, "mins": 60,
          "minute": 60, "minutes": 60, "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1}


def _num(tok: str) -> float | None:
    tok = tok.strip().lower()
    try:
        return float(tok)
    except ValueError:
        pass
    if tok in _NUM_WORDS:
        return float(_NUM_WORDS[tok])
    if "-" in tok:  # twenty-five
        a, _, b = tok.partition("-")
        if a in _NUM_WORDS and b in _NUM_WORDS:
            return float(_NUM_WORDS[a] + _NUM_WORDS[b])
    return None


def parse_duration(text: str) -> float | None:
    """'5 minutes', 'an hour and a half', '1 hour 30 minutes', 'ninety seconds', 'half an hour' -> seconds."""
    t = text.lower().strip().rstrip(".!?")
    t = re.sub(r"\bhalf an? hour\b", "30 minutes", t)
    t = re.sub(r"\b(a|an|one) and a half (hours?|minutes?)\b", r"1.5 \2", t)
    t = re.sub(r"\b(\w+) and a half (hours?|minutes?)\b", r"\1.5 \2", t)
    t = re.sub(r"\b(\w+) (hours?|minutes?) and a half\b", r"\1.5 \2", t)
    t = re.sub(r"\b(\d+)\.5\.5\b", r"\1.5", t)
    total = 0.0
    found = False
    for m in re.finditer(r"([\w.\-]+)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", t):
        num_tok = m.group(1)
        if num_tok.endswith(".5") and _num(num_tok[:-2]) is not None:
            n: float | None = (_num(num_tok[:-2]) or 0) + 0.5
        else:
            n = _num(num_tok)
        if n is None:
            return None
        total += n * _UNITS[m.group(2)]
        found = True
    leftover = re.sub(r"([\w.\-]+)\s*(hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)\b", "", t)
    if re.search(r"[a-z0-9]", re.sub(r"\band\b|,", "", leftover)):
        return None  # something we don't understand - let the model handle it
    return total if found and total > 0 else None


_CALC_WORDS = [(r"\bdivided by\b", "/"), (r"\bover\b", "/"), (r"\btimes\b", "*"), (r"\bmultiplied by\b", "*"),
               (r"\bx\b", "*"), (r"\bplus\b", "+"), (r"\bminus\b", "-"), (r"\bto the power of\b", "**"),
               (r"\bsquared\b", "**2"), (r"\bpercent of\b", "/100*")]


def words_to_expr(text: str) -> str | None:
    t = text.lower().strip().rstrip("?.!")
    for pat, rep in _CALC_WORDS:
        t = re.sub(pat, rep, t)
    t = t.replace(" ", "")
    if not re.fullmatch(r"[\d.+\-*/()%]+", t) or not re.search(r"\d[+\-*/%]+[\d(]|\*\*2", t):
        return None
    return t


@dataclass
class FastMatch:
    tool: str | None  # None = no tool, just a reply / action
    args: dict[str, Any] = field(default_factory=dict)
    phrase: Callable[[Outcome], str] = field(default=lambda o: o.message)
    action: str = ""  # "stop" for "stop / never mind"
    reply: str = ""


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def _done_or_fail(ok_text: Callable[[Outcome], str]) -> Callable[[Outcome], str]:
    def phrase(o: Outcome) -> str:
        if o.ok:
            return ok_text(o)
        return f"Sorry, I couldn't: {o.message}."
    return phrase


WAKE_PREFIX = re.compile(r"^\s*(hey |ok |okay )?jarvis[\s,.!:]*", re.I)


def normalise(text: str) -> str:
    t = WAKE_PREFIX.sub("", text.strip())
    t = re.sub(r"\s+", " ", t).strip()
    return re.sub(r"^(please|can you|could you|would you)\s+", "", t, flags=re.I).rstrip(" .!").strip()


def match(text: str, led_devices: list[str] | None = None) -> FastMatch | None:
    t = normalise(text).lower()
    t = re.sub(r"\s+please$", "", t)
    if not t:
        return None

    if re.fullmatch(r"(stop|never ?mind|cancel( that)?|be quiet|quiet|shut up|that'?s all|nothing)", t):
        return FastMatch(None, action="stop", reply="")

    if re.fullmatch(r"(what'?s|what is) the time( now)?\??|what time is it( now)?\??|(tell me )?the time|time", t):
        return FastMatch("get_time", phrase=_done_or_fail(lambda o: f"It's {o.data.get('time')}."))
    if re.fullmatch(r"(what'?s|what is) (the|today'?s) date\??|what day is (it|today)\??|(what'?s|what is) today\??",
                    t):
        return FastMatch("get_time", phrase=_done_or_fail(lambda o: f"Today is {o.data.get('date')}."))

    m = re.fullmatch(r"(?:set|start|make|create) (?:a |an |the )?timer (?:for |of )?(?P<d>.+?) (?:for|called|named) "
                     r"(?:the |my )?(?P<l>[a-z ]{2,30})", t)
    if m and parse_duration(m.group("d")):
        return FastMatch("set_timer", {"seconds": parse_duration(m.group("d")), "label": m.group("l").strip()},
                         _done_or_fail(lambda o: _cap(o.message) + "."))
    m = re.fullmatch(r"(?:set|start|make|create) (?:a |an |the )?(?:(?P<label>[a-z]+) )?timer (?:for |of )?(?P<dur>.+)"
                     r"|(?:set |start )?(?:a |an )?(?P<dur2>.+?) (?:(?P<label2>[a-z]+) )?timer", t)
    if m:
        dur = parse_duration(m.group("dur") or m.group("dur2") or "")
        label = (m.group("label") or m.group("label2") or "").strip()
        if not dur and m.group("dur2") and label:  # "10 minute timer": the "label" was really the unit
            dur, label = parse_duration(f"{m.group('dur2')} {label}"), ""
        if label in ("a", "an", "the", "new", "countdown"):
            label = ""
        if dur:
            return FastMatch("set_timer", {"seconds": dur, "label": label},
                             _done_or_fail(lambda o: _cap(o.message) + "."))
    m = re.fullmatch(r"(?:cancel|stop|delete|clear|remove) (?:the |my |all |all the |all my )?(?:(?P<label>[a-z]+) )?"
                     r"timers?", t)
    if m:
        label = (m.group("label") or "").strip()
        return FastMatch("cancel_timer", {"label": label}, lambda o: (_cap(o.message) + ".") if o.ok
                         else "There's no timer like that running.")
    if re.fullmatch(r"how (much time|long) (is )?(left|remaining)( on (the|my) timers?)?\??"
                    r"|(list|show) (my |the )?timers|what timers (are|do i have)( running| set)?\??", t):
        return FastMatch("list_timers", phrase=_done_or_fail(lambda o: _cap(o.message) + "."))

    things = r"lights?|leds?|panel|status panel|lamp"
    m = re.fullmatch(rf"(?:turn|switch|put) (?P<s1>on|off) (?:the |my )?(?P<what>{things})"
                     rf"|(?:turn|switch|put) (?:the |my )?(?P<what2>{things}) (?P<s2>on|off)"
                     r"|(?P<what3>lights?|leds?) (?P<s3>on|off)", t)
    if m and led_devices is not None and len(led_devices) == 1:
        on = (m.group("s1") or m.group("s2") or m.group("s3")) == "on"
        dev = led_devices[0]
        return FastMatch("device_command", {"device": dev, "command": "led.set", "args": {"on": on}},
                         lambda o: (f"Lights {'on' if on else 'off'}." if o.ok else f"Sorry, {o.message}."))

    m = re.fullmatch(r"(?:delete|forget|remove) note (?:number |#)?(?P<n>\d{1,6})", t)
    if m:
        return FastMatch("forget_note", {"note_id": int(m.group("n"))},
                         lambda o: o.message if o.status == "needs_confirmation" else
                         (f"{_cap(o.message)}." if o.ok else f"Sorry, {o.message}."))
    m = re.fullmatch(r"(?:what'?s|what is|how'?s|how is) the weather(?: like)?(?: (?:today|now|outside))?"
                     r"(?: in (?P<place>[a-z .,'-]{2,60}))?\??|weather(?: in (?P<place2>[a-z .,'-]{2,60}))?", t)
    if m:
        place = (m.group("place") or m.group("place2") or "").strip()
        return FastMatch("get_weather", {"location": place},
                         lambda o: f"{o.message}." if o.ok else f"Sorry, {o.message}.")
    m = re.fullmatch(r"remember(?: that)? (?P<fact>.{3,400})", t)
    if m:
        fact = normalise(text)
        fact = re.sub(r"^remember( that)?\s+", "", fact, flags=re.I)
        return FastMatch("remember", {"fact": fact}, _done_or_fail(lambda o: "Noted. I'll remember that."))

    m = re.fullmatch(r"(?:what'?s|what is|calculate|compute|how much is) (?P<expr>[\d\s.+\-*/x()%^a-z]+?)\??", t)
    if m:
        expr = words_to_expr(m.group("expr"))
        if expr:
            def say(o: Outcome) -> str:
                return f"That's {o.message.split('=')[-1].strip()}." if o.ok else f"Sorry, {o.message}."
            return FastMatch("calculate", {"expression": expr}, say)
    return None


YES = re.compile(r"^(yes|yeah|yep|yup|sure|ok|okay|confirm(ed)?|do it|go ahead|please do|affirmative)\b", re.I)
NO = re.compile(r"^(no|nope|nah|cancel|don'?t|do not|stop|never ?mind|negative)\b", re.I)
