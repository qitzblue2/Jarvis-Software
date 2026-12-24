"""Small, synchronous data-access layer. Calls are tiny, so the async code runs them in a thread."""

from __future__ import annotations

import base64
import hashlib
import hmac
import logging
import secrets
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, delete, event, func, or_, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .models import AuditLog, Message, Note, User

log = logging.getLogger("jarvis.db")
MIGRATIONS = Path(__file__).parent / "migrations"


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    n, r, p = 2**14, 8, 1
    digest = hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, dklen=32)
    b64 = base64.b64encode
    return f"scrypt${n}${r}${p}${b64(salt).decode()}${b64(digest).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt, digest = stored.split("$")
        if algo != "scrypt":
            return False
        calc = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt), n=int(n), r=int(r), p=int(p),
                              dklen=32)
        return hmac.compare_digest(calc, base64.b64decode(digest))
    except (ValueError, TypeError):
        return False


def run_migrations(url: str) -> None:
    from alembic import command
    from alembic.config import Config

    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    cfg.set_main_option("sqlalchemy.url", url.replace("%", "%%"))
    command.upgrade(cfg, "head")


class Store:
    def __init__(self, url: str, migrate: bool = True) -> None:
        self.url = url
        kw: dict[str, Any] = {"pool_pre_ping": True}
        if url.startswith("sqlite"):
            kw["connect_args"] = {"check_same_thread": False}
        self.engine: Engine = create_engine(url, **kw)
        if url.startswith("sqlite"):
            @event.listens_for(self.engine, "connect")
            def _sqlite_pragmas(conn: Any, _rec: Any) -> None:
                cur = conn.cursor()
                cur.execute("PRAGMA journal_mode=WAL")
                cur.execute("PRAGMA foreign_keys=ON")
                cur.close()
        if migrate:
            run_migrations(url)
        self._session = sessionmaker(self.engine, expire_on_commit=False)

    @property
    def kind(self) -> str:
        return self.engine.dialect.name

    def session(self) -> Session:
        return self._session()

    def ping(self) -> bool:
        try:
            with self.engine.connect() as c:
                c.exec_driver_sql("SELECT 1")
            return True
        except Exception:  # reported as "database down", never raised to the user
            return False

    # ---------- users ----------
    def user_count(self) -> int:
        with self.session() as s:
            return s.scalar(select(func.count()).select_from(User)) or 0

    def create_user(self, username: str, password: str) -> User:
        username = username.strip().lower()
        if not (1 <= len(username) <= 64) or not username.replace("-", "").replace("_", "").isalnum():
            raise ValueError("username: 1-64 letters, digits, - or _")
        if len(password) < 10:
            raise ValueError("password must be at least 10 characters")
        with self.session() as s:
            if s.scalar(select(User).where(User.username == username)):
                raise ValueError(f"user '{username}' already exists")
            u = User(username=username, password_hash=hash_password(password))
            s.add(u)
            s.commit()
            return u

    def set_password(self, username: str, password: str) -> None:
        if len(password) < 10:
            raise ValueError("password must be at least 10 characters")
        with self.session() as s:
            u = s.scalar(select(User).where(User.username == username.strip().lower()))
            if u is None:
                raise ValueError(f"no user '{username}'")
            u.password_hash = hash_password(password)
            s.commit()

    def authenticate(self, username: str, password: str) -> User | None:
        with self.session() as s:
            u = s.scalar(select(User).where(User.username == username.strip().lower()))
        if u is None:
            hash_password(password)  # same work either way: don't reveal which usernames exist
            return None
        return u if verify_password(password, u.password_hash) else None

    def get_user(self, user_id: int) -> User | None:
        with self.session() as s:
            return s.get(User, user_id)

    # ---------- conversation ----------
    def add_message(self, conversation_id: str, role: str, content: str, source: str = "", route: str = "") -> None:
        with self.session() as s:
            s.add(Message(conversation_id=conversation_id, role=role, content=content[:20000], source=source,
                          route=route))
            s.commit()

    def history(self, conversation_id: str, limit: int = 8) -> list[Message]:
        with self.session() as s:
            rows = s.scalars(select(Message).where(Message.conversation_id == conversation_id)
                             .order_by(Message.id.desc()).limit(limit)).all()
        return list(reversed(rows))

    def conversations(self, source: str, limit: int = 50) -> list[dict[str, Any]]:
        """Recent conversations of one user/source: id, title (first question), last activity."""
        with self.session() as s:
            rows = s.execute(select(Message.conversation_id, func.max(Message.id), func.max(Message.created_at),
                                    func.count(Message.id))
                             .where(Message.source == source).group_by(Message.conversation_id)
                             .order_by(func.max(Message.id).desc()).limit(limit)).all()
            out: list[dict[str, Any]] = []
            for conv, _last_id, last_at, n in rows:
                first = s.scalars(select(Message.content).where(Message.conversation_id == conv,
                                                                Message.role == "user")
                                  .order_by(Message.id).limit(1)).first() or ""
                out.append({"id": conv, "title": first[:80],
                            "updated_at": last_at.isoformat() if last_at else None, "questions": n})
        return out

    def conversation_owner(self, conversation_id: str) -> str | None:
        with self.session() as s:
            return s.scalars(select(Message.source).where(Message.conversation_id == conversation_id,
                                                         Message.role == "user").limit(1)).first()

    def delete_conversation(self, conversation_id: str) -> int:
        with self.session() as s:
            res = s.execute(delete(Message).where(Message.conversation_id == conversation_id))
            s.commit()
            return int(getattr(res, "rowcount", 0) or 0)

    # ---------- notes (long-term memory) ----------
    def add_note(self, text: str) -> Note:
        with self.session() as s:
            n = Note(text=text.strip()[:1000])
            s.add(n)
            s.commit()
            return n

    def notes(self, query: str = "", limit: int = 20) -> list[Note]:
        with self.session() as s:
            q = select(Note).order_by(Note.id.desc()).limit(limit)
            words = [w for w in query.lower().split() if len(w) > 2][:6]
            if words:
                q = q.where(or_(*[func.lower(Note.text).contains(w) for w in words]))
            return list(s.scalars(q).all())

    def delete_note(self, note_id: int) -> bool:
        with self.session() as s:
            res = s.execute(delete(Note).where(Note.id == note_id))
            s.commit()
            return bool(res.rowcount)  # type: ignore[attr-defined]

    # ---------- audit ----------
    def audit(self, source: str, tool: str, args: dict[str, Any], decision: str, ok: bool | None,
              message: str = "") -> None:
        with self.session() as s:
            s.add(AuditLog(source=source[:64], tool=tool[:64], args=args, decision=decision, ok=ok,
                           message=message[:2000]))
            s.commit()

    def audit_log(self, limit: int = 50) -> list[AuditLog]:
        with self.session() as s:
            return list(s.scalars(select(AuditLog).order_by(AuditLog.id.desc()).limit(limit)).all())
