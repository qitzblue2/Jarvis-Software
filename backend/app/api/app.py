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
        ctx = ToolContext(f"web:{uid}", conv)
        brain = rt(request).brain

        async def stream() -> AsyncIterator[bytes]:
            yield (json.dumps({"type": "start", "conversation_id": conv}) + "\n").encode()
            async for ev in brain.handle(body.text, ctx):
                yield (json.dumps({"type": ev.type, "text": ev.text, "data": ev.data}, default=str) + "\n").encode()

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

    return app


def _set_cookie(response: Response, token: str, request: Request) -> None:
    response.set_cookie(auth.COOKIE, token, max_age=auth.TTL_S, httponly=True, samesite="strict",
                        secure=request.url.scheme == "https", path="/")
