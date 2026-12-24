"""Builds and wires all long-running parts. Used by `./jarvis serve` and `./jarvis chat`."""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field
from typing import Any

from app.brain.brain import Brain
from app.brain.builtin import Services
from app.brain.llm import LLMClient, LLMError
from app.brain.timers import TimerService
from app.core.config import Settings, database_url
from app.db.store import Store

log = logging.getLogger("jarvis.runtime")


@dataclass
class Runtime:
    settings: Settings
    store: Store
    brain: Brain
    services: Services
    llm: LLMClient | None
    llm_error: str = ""
    hub: Any = None
    voice: Any = None
    satellites: Any = None
    satellite_error: str = ""
    tasks: list[asyncio.Task[Any]] = field(default_factory=list)

    async def close(self) -> None:
        for t in self.tasks:
            t.cancel()
        if self.satellites is not None:
            await self.satellites.stop()
        self.services.timers.shutdown()
        if self.hub is not None:
            await asyncio.to_thread(self.hub.stop)
        if self.llm is not None:
            await self.llm.close()


async def build(settings: Settings, satellites: bool = True, voice: bool = True, devices: bool = True) -> Runtime:
    store = await asyncio.to_thread(Store, database_url(settings))

    hub = None
    if devices and settings.mqtt_password:
        from app.devices.hub import DeviceHub

        hub = DeviceHub(settings.mqtt_host, settings.mqtt_port, settings.mqtt_password,
                        client_id=f"jarvis-brain-{os.getpid()}")
        hub.start_background()

    llm: LLMClient | None = None
    llm_error = ""
    try:
        llm = LLMClient(settings)
    except LLMError as exc:
        llm_error = str(exc)
        log.warning("language model disabled: %s", exc)

    timers = TimerService()
    svc = Services(settings=settings, store=store, timers=timers, hub=hub)
    brain = Brain(svc, llm)
    rt = Runtime(settings, store, brain, svc, llm, llm_error, hub)

    if voice and satellites:
        from app.voice.engine import VoiceEngine

        rt.voice = VoiceEngine(settings)
        rt.tasks.append(asyncio.get_running_loop().create_task(rt.voice.load()))

    if satellites:
        from app.satellite.server import SatelliteServer

        sat = SatelliteServer(settings, brain, rt.voice or _NoVoice())
        try:
            await sat.start()
            rt.satellites = sat
            svc.announcer = sat.announce
            svc.satellites_online = sat.online
            timers.notify = sat.notify
        except OSError as exc:
            rt.satellite_error = f"can't listen on {settings.satellite_bind}:{settings.satellite_port}: {exc}"
            log.error("satellite server not started: %s", rt.satellite_error)

    if llm is not None:
        rt.tasks.append(asyncio.get_running_loop().create_task(llm.warm_up()))
    return rt


class _NoVoice:
    """Stand-in when voice is turned off: satellites still work in text mode."""

    available = False
    sample_rate = 22050
    error = "voice disabled"

    def __init__(self) -> None:
        self.loaded = asyncio.Event()
        self.loaded.set()

    async def transcribe(self, pcm16: bytes, sr: int = 16000) -> tuple[str, float]:
        raise RuntimeError("voice disabled")

    async def synthesize(self, text: str) -> tuple[bytes, int]:
        raise RuntimeError("voice disabled")
