import json
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from sqlalchemy import JSON, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utcnow() -> datetime:
    # Stored naive (UTC) to match columns created by earlier versions.
    return datetime.now(timezone.utc).replace(tzinfo=None)


class TaskStatus(str, Enum):
    QUEUED    = "queued"
    PLANNING  = "planning"
    EXECUTING = "executing"
    COMPLETED = "completed"
    PARTIAL   = "partial"
    FAILED    = "failed"


class Task(Base):
    __tablename__ = "tasks"

    id:           Mapped[uuid.UUID]  = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # Owner — the JWT "sub". Legacy rows may be NULL.
    user_id:      Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    user_request: Mapped[str]        = mapped_column(Text, nullable=False)
    status:       Mapped[str]        = mapped_column(String(20), default=TaskStatus.QUEUED.value)
    goal:         Mapped[str | None] = mapped_column(String(255), nullable=True)
    summary:      Mapped[str | None] = mapped_column(Text, nullable=True)
    error:        Mapped[str | None] = mapped_column(Text, nullable=True)
    plan:         Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Kept for compatibility with older rows; new code writes `summary`/`error`.
    result:       Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at:   Mapped[datetime]   = mapped_column(DateTime, default=utcnow)
    updated_at:   Mapped[datetime]   = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    steps: Mapped[list["TaskStep"]] = relationship(
        "TaskStep",
        back_populates="task",
        order_by="TaskStep.position",
        cascade="all, delete-orphan",
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id":    str(self.id),
            "request":    self.user_request,
            "status":     self.status,
            "goal":       self.goal,
            "summary":    self.summary or self.result,
            "error":      self.error,
            "created_at": self.created_at.isoformat() + "Z",
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
            "steps":      [s.to_dict() for s in self.steps],
        }


class TaskStep(Base):
    __tablename__ = "task_steps"

    id:         Mapped[uuid.UUID]  = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    task_id:    Mapped[uuid.UUID]  = mapped_column(Uuid, ForeignKey("tasks.id", ondelete="CASCADE"))
    position:   Mapped[int]        = mapped_column(Integer, default=0)
    step_name:  Mapped[str]        = mapped_column(String(100))  # tool name
    reason:     Mapped[str | None] = mapped_column(Text, nullable=True)
    status:     Mapped[str]        = mapped_column(String(20), default="pending")
    output:     Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON-encoded
    created_at: Mapped[datetime]   = mapped_column(DateTime, default=utcnow)

    task: Mapped["Task"] = relationship("Task", back_populates="steps")

    def to_dict(self) -> dict[str, Any]:
        output: Any = self.output
        if output:
            try:
                output = json.loads(output)
            except (TypeError, ValueError):
                pass
        return {
            "tool":   self.step_name,
            "reason": self.reason,
            "status": self.status,
            "output": output,
        }


class UserMemory(Base):
    """Persistent per-user preferences (one row per key)."""

    __tablename__ = "user_memory"
    __table_args__ = (UniqueConstraint("user_id", "key", name="uq_user_memory_user_key"),)

    id:         Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id:    Mapped[str]       = mapped_column(String(100), nullable=False, index=True)
    key:        Mapped[str]       = mapped_column(String(100), nullable=False)
    value:      Mapped[str]       = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime]  = mapped_column(DateTime, default=utcnow, onupdate=utcnow)


class User(Base):
    __tablename__ = "users"

    id:         Mapped[uuid.UUID]  = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email:      Mapped[str]        = mapped_column(String(255), unique=True, nullable=False, index=True)
    name:       Mapped[str]        = mapped_column(String(100), nullable=False)
    # NULL for accounts that only sign in with Google.
    password:   Mapped[str | None] = mapped_column(String(255), nullable=True)
    google_refresh_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime]   = mapped_column(DateTime, default=utcnow)

    def public(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "name": self.name,
            "email": self.email,
            "google_connected": bool(self.google_refresh_token),
        }
