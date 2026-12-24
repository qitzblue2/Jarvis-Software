"""FastAPI app: chat, status and admin endpoints + the small built-in web page."""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from app import runtime
from app.brain import pc as pc_mod
from app.brain.tools import ToolContext
from app.core.config import Settings, get_settings

from . import auth
from .page import PAGE

log = logging.getLogger("jarvis.api")


class Creds(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


class ChatIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    conversation_id: str = Field(default="", max_length=64)
    pc: pc_mod.PcInfo | None = None  # sent by the desktop app when "access to this computer" is on


class SpeakIn(BaseModel):
    text: str = Field(min_length=1, max_length=2000)


class TestIn(BaseModel):
    device: str = Field(default="", max_length=64)


class SayIn(BaseModel):
    text: str = Field(min_length=1, max_length=300)
    room: str = Field(default="", max_length=64)



def create_app(settings: Settings | None = None, satellites: bool = True, voice: bool = True) -> FastAPI:
    settings = settings or get_settings()
    if len(settings.jarvis_secret_key) < 32:
        raise RuntimeError("JARVIS_SECRET_KEY is missing or too short. Run: ./jarvis secrets init")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        rt = await runtime.build(settings, satellites=satellites, voice=voice)
        app.state.rt = rt
        app.state.started = time.time()
        log.info("JARVIS brain ready (model %s, database %s)", settings.jarvis_model, rt.store.kind)
        yield
        await rt.close()

    app = FastAPI(title="J.A.R.V.I.S.", version="0.3.0", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Any) -> Response:
        resp: Response = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                                   "script-src 'self' 'unsafe-inline'; img-src 'self' data:")
        return resp

    def rt(request: Request) -> runtime.Runtime:
        return request.app.state.rt  # type: ignore[no-any-return]

    # ---------- page + health ----------
    @app.get("/", response_class=HTMLResponse)
    async def page() -> str:
        return PAGE

    @app.get("/api/health")
    async def health(request: Request) -> dict[str, Any]:
        return {"ok": True, "uptime_s": round(time.time() - request.app.state.started)}

    # ---------- auth ----------

    @app.get("/api/setup")
    async def setup_state(request: Request) -> dict[str, Any]:
        n = await asyncio.to_thread(rt(request).store.user_count)
        return {"needs_setup": n == 0, "allowed_here": auth.is_local(request)}

    @app.post("/api/setup")
    async def setup(creds: Creds, request: Request, response: Response) -> dict[str, Any]:
        store = rt(request).store
        if await asyncio.to_thread(store.user_count) > 0:
            raise HTTPException(409, "already set up")
        if not auth.is_local(request):
            raise HTTPException(403, "first-time setup only from the server itself (or an SSH tunnel)")
        try:
            user = await asyncio.to_thread(store.create_user, creds.username, creds.password)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        _set_cookie(response, auth.make_token(user.id, rt(request).settings.jarvis_secret_key), request)
        return {"ok": True, "username": user.username}

    @app.post("/api/login")
    async def login(creds: Creds, request: Request, response: Response) -> dict[str, Any]:
        auth.check_login_rate(request)
        user = await asyncio.to_thread(rt(request).store.authenticate, creds.username, creds.password)
        if user is None:
            raise HTTPException(401, "wrong username or password")
        token = auth.make_token(user.id, rt(request).settings.jarvis_secret_key)
        _set_cookie(response, token, request)
        return {"ok": True, "username": user.username, "token": token}

    @app.post("/api/logout")
    async def logout(response: Response) -> dict[str, Any]:
        response.delete_cookie(auth.COOKIE, path="/")
        return {"ok": True}

    @app.get("/api/me")
    async def me(request: Request, uid: int = Depends(auth.current_user_id)) -> dict[str, Any]:
        user = await asyncio.to_thread(rt(request).store.get_user, uid)
        if user is None:
            raise HTTPException(401, "not logged in")
        return {"username": user.username}

    # ---------- chat ----------

    @app.post("/api/chat")
    async def chat(body: ChatIn, request: Request, uid: int = Depends(auth.current_user_id)) -> StreamingResponse:
        conv = body.conversation_id or uuid.uuid4().hex
        brain = rt(request).brain
        # The brain's events and requests for the user's computer share one stream back to the app.
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        link = None
        if body.pc is not None and body.pc.allow and rt(request).settings.jarvis_pc_access:
            link = pc_mod.PcLink(uid, body.pc, queue.put_nowait)
            pc_mod.LINKS[link.id] = link
        ctx = ToolContext(f"web:{uid}" + ("/pc" if link else ""), conv, pc=link)

        async def produce() -> None:
            try:
                async for ev in brain.handle(body.text, ctx):
                    queue.put_nowait({"type": ev.type, "text": ev.text, "data": ev.data})
            except Exception as exc:  # report, never hang the stream
                log.exception("chat failed")
                queue.put_nowait({"type": "error", "text": f"{type(exc).__name__}: {exc}", "data": {}})
            finally:
                queue.put_nowait(None)

        async def stream() -> AsyncIterator[bytes]:
            yield (json.dumps({"type": "start", "conversation_id": conv, "pc": link is not None}) + "\n").encode()
            task = asyncio.create_task(produce())
            try:
                while (item := await queue.get()) is not None:
                    yield (json.dumps(item, default=str) + "\n").encode()
            finally:
                task.cancel()
                if link is not None:
                    pc_mod.LINKS.pop(link.id, None)

        return StreamingResponse(stream(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    # ---------- status ----------
    @app.get("/api/status")
    async def status(request: Request, _uid: int = Depends(auth.current_user_id)) -> dict[str, Any]:
        r = rt(request)
        s = r.settings
        llm = await r.llm.health() if r.llm else {"ok": False, "error": r.llm_error}
        devices = []
        if r.hub is not None:
            for d in r.hub.registry.all():
                st = r.hub.state.get(d.id)
                devices.append({"id": d.id, "name": d.name, "type": d.type, "enabled": d.enabled,
                                "online": bool(st and st.online), "simulated": bool(st and st.simulated),
                                "telemetry": st.telemetry if st else {}})
        sats = [x.public() for x in r.satellites.sessions.values()] if r.satellites else []
        voice = r.voice
        return {
            "model": s.jarvis_model, "backend": s.llm_backend, "llm": llm,
            "database": {"kind": r.store.kind, "ok": await asyncio.to_thread(r.store.ping)},
            "mqtt": {"connected": bool(r.hub and r.hub.connected), "configured": r.hub is not None},
            "voice": {"available": bool(voice and voice.available), "loaded": bool(voice and voice.loaded.is_set()),
                      "error": getattr(voice, "error", "") if voice else "disabled"},
            "satellite_server": {"listening": r.satellites is not None, "bind": s.satellite_bind,
                                 "port": s.satellite_port, "error": r.satellite_error},
            "satellites": sats, "devices": devices,
            "timers": [t.public() for t in r.services.timers.list()],
            "timers_fired": list(r.services.timers.fired)[-5:],
        }

    @app.get("/api/tools")
    async def tools(request: Request, _uid: int = Depends(auth.current_user_id)) -> list[dict[str, Any]]:
        return [{"name": t.name, "description": t.description, "permission": t.permission.value}
                for t in rt(request).brain.registry.tools()]

    @app.get("/api/audit")
    async def audit(request: Request, limit: int = 50, _uid: int = Depends(auth.current_user_id)
                    ) -> list[dict[str, Any]]:
        rows = await asyncio.to_thread(rt(request).store.audit_log, max(1, min(limit, 500)))
        return [{"ts": a.ts.isoformat(), "source": a.source, "tool": a.tool, "args": a.args, "decision": a.decision,
                 "ok": a.ok, "message": a.message} for a in rows]

    @app.get("/api/notes")
    async def notes(request: Request, q: str = "", _uid: int = Depends(auth.current_user_id)) -> list[dict[str, Any]]:
        rows = await asyncio.to_thread(rt(request).store.notes, q, 100)
        return [{"id": n.id, "text": n.text, "created_at": n.created_at.isoformat()} for n in rows]

    @app.delete("/api/notes/{note_id}")
    async def delete_note(note_id: int, request: Request, _uid: int = Depends(auth.current_user_id)
                          ) -> dict[str, Any]:
        ok = await asyncio.to_thread(rt(request).store.delete_note, note_id)
        if not ok:
            raise HTTPException(404, "no such note")
        return {"ok": True}

    @app.post("/api/say")
    async def say(body: SayIn, request: Request, _uid: int = Depends(auth.current_user_id)) -> dict[str, Any]:
        r = rt(request)
        if r.satellites is None:
            raise HTTPException(503, "satellite server is not running")
        reached = await r.satellites.announce(body.text, body.room or None)
        return {"ok": bool(reached), "rooms": reached}

    @app.post("/api/pc/result")
    async def pc_result(body: pc_mod.PcResultIn, uid: int = Depends(auth.current_user_id)) -> dict[str, bool]:
        link = pc_mod.LINKS.get(body.link)
        if link is None or link.uid != uid or not link.resolve(body):
            raise HTTPException(404, "no such request (it may have timed out)")
        return {"ok": True}

    # ---------- conversations (chat history for the app) ----------
    @app.get("/api/conversations")
    async def conversations(request: Request, uid: int = Depends(auth.current_user_id)) -> list[dict[str, Any]]:
        return await asyncio.to_thread(rt(request).store.conversations, f"web:{uid}")

    async def _own(request: Request, uid: int, conv: str) -> None:
        owner = await asyncio.to_thread(rt(request).store.conversation_owner, conv)
        if owner != f"web:{uid}":
            raise HTTPException(404, "no such conversation")

    @app.get("/api/conversations/{conv}")
    async def conversation(conv: str, request: Request, uid: int = Depends(auth.current_user_id)
                           ) -> list[dict[str, Any]]:
        await _own(request, uid, conv)
        rows = await asyncio.to_thread(rt(request).store.history, conv, 500)
        return [{"role": m.role, "content": m.content, "route": m.route, "created_at": m.created_at.isoformat()}
                for m in rows]

    @app.delete("/api/conversations/{conv}")
    async def delete_conversation(conv: str, request: Request, uid: int = Depends(auth.current_user_id)
                                  ) -> dict[str, Any]:
        await _own(request, uid, conv)
        n = await asyncio.to_thread(rt(request).store.delete_conversation, conv)
        return {"ok": True, "deleted": n}

    # ---------- voice for the app (push-to-talk + spoken replies) ----------
    def _voice(request: Request) -> Any:
        v = rt(request).voice
        if v is None:
            raise HTTPException(503, "voice is turned off on the server")
        if v.loaded.is_set() and not v.available:
            raise HTTPException(503, f"voice unavailable: {v.error}")
        return v

    @app.post("/api/voice/transcribe")
    async def transcribe(request: Request, _uid: int = Depends(auth.current_user_id)) -> dict[str, Any]:
        v = _voice(request)
        body = await request.body()
        if len(body) > 3 * 2**20:
            raise HTTPException(413, "recording too long (max about 60 seconds)")
        pcm, sr = _read_audio(body)
        if len(pcm) < 3200:
            return {"text": "", "ms": 0}
        await asyncio.wait_for(v.loaded.wait(), timeout=120)
        text, ms = await v.transcribe(pcm, sr)
        return {"text": text, "ms": ms}

    @app.post("/api/voice/speak")
    async def speak(body: SpeakIn, request: Request, _uid: int = Depends(auth.current_user_id)) -> Response:
        from app.brain.brain import speakable

        v = _voice(request)
        await asyncio.wait_for(v.loaded.wait(), timeout=120)
        pcm, rate = await v.synthesize(speakable(body.text))
        return Response(_wav(pcm, rate), media_type="audio/wav", headers={"Cache-Control": "no-store"})

    # ---------- self-tests ----------
    @app.get("/api/tests")
    async def tests_list(_uid: int = Depends(auth.current_user_id)) -> list[dict[str, str]]:
        from . import selftest

        return [{"name": k, "title": t, "description": d} for k, (t, d) in selftest.TESTS.items()]

    @app.post("/api/tests/{name}")
    async def tests_run(name: str, request: Request, body: TestIn | None = None,
                        _uid: int = Depends(auth.current_user_id)) -> dict[str, Any]:
        from . import selftest

        if name not in selftest.TESTS:
            raise HTTPException(404, "no such test")
        return await selftest.run(name, rt(request), (body.device if body else ""))

    return app


def _read_audio(body: bytes) -> tuple[bytes, int]:
    """WAV (any rate, mono/stereo 16-bit) or raw 16 kHz 16-bit mono PCM."""
    import io
    import wave

    if body[:4] == b"RIFF":
        try:
            with wave.open(io.BytesIO(body)) as wf:
                if wf.getsampwidth() != 2:
                    raise HTTPException(400, "WAV must be 16-bit")
                frames = wf.readframes(wf.getnframes())
                if wf.getnchannels() == 2:
                    import numpy as np

                    frames = np.frombuffer(frames, dtype=np.int16)[::2].tobytes()
                return frames, wf.getframerate()
        except wave.Error as exc:
            raise HTTPException(400, f"bad WAV file: {exc}") from exc
    return body[: len(body) // 2 * 2], 16000


def _wav(pcm: bytes, rate: int) -> bytes:
    import io
    import wave

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return buf.getvalue()


def _set_cookie(response: Response, token: str, request: Request) -> None:
    response.set_cookie(auth.COOKIE, token, max_age=auth.TTL_S, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/")
