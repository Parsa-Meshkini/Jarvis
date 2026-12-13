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
    AWAITING_APPROVAL = "awaiting_approval"
    SCHEDULED = "scheduled"  # an approved call waiting for calling hours
    COMPLETED = "completed"
    PARTIAL   = "partial"
    FAILED    = "failed"


class Task(Base):
    __tablename__ = "tasks"

    id:           Mapped[uuid.UUID]  = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # Owner, the JWT "sub". Legacy rows may be NULL.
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


class Booking(Base):
    """An appointment or reservation Jarvis confirmed on a call."""

    __tablename__ = "bookings"

    id:                Mapped[uuid.UUID]  = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id:           Mapped[str]        = mapped_column(String(100), index=True)
    task_id:           Mapped[str | None] = mapped_column(String(100), nullable=True)
    # Bookings that repeat share a series id.
    series_id:         Mapped[str | None] = mapped_column(String(100), nullable=True, index=True)
    kind:              Mapped[str]        = mapped_column(String(20), default="appointment")  # or "reservation"
    business_name:     Mapped[str]        = mapped_column(String(255))
    business_phone:    Mapped[str | None] = mapped_column(String(40), nullable=True)
    address:           Mapped[str | None] = mapped_column(Text, nullable=True)
    service:           Mapped[str]        = mapped_column(String(255), default="appointment")
    party_size:        Mapped[int | None] = mapped_column(Integer, nullable=True)
    date:              Mapped[str]        = mapped_column(String(10))   # YYYY-MM-DD
    time:              Mapped[str]        = mapped_column(String(20))   # as agreed on the call, e.g. "2pm"
    status:            Mapped[str]        = mapped_column(String(20), default="confirmed")  # or "cancelled"
    calendar_event_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    repeat_every_weeks: Mapped[int | None] = mapped_column(Integer, nullable=True)
    next_scheduled:    Mapped[bool]       = mapped_column(default=False)
    # False once the user tells Jarvis to forget this place as their regular.
    is_regular:        Mapped[bool]       = mapped_column(default=True)
    # The user's own note, e.g. "bring my insurance card".
    notes:             Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at:        Mapped[datetime]   = mapped_column(DateTime, default=utcnow)
    updated_at:        Mapped[datetime]   = mapped_column(DateTime, default=utcnow, onupdate=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {
            "booking_id": str(self.id),
            "kind": self.kind,
            "business": self.business_name,
            "address": self.address,
            "service": self.service,
            "party_size": self.party_size,
            "date": self.date,
            "time": self.time,
            "status": self.status,
            "has_calendar_event": bool(self.calendar_event_id),
            "repeat_every_weeks": self.repeat_every_weeks,
            "task_id": self.task_id,
            "notes": self.notes,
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
    voice_id:   Mapped[str | None] = mapped_column(String(64), nullable=True)  # Jarvis's voice on calls
    # Secret in the private calendar-feed URL; NULL until the user asks for the feed.
    calendar_feed_token: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    created_at: Mapped[datetime]   = mapped_column(DateTime, default=utcnow)

    def public(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "name": self.name,
            "email": self.email,
            "google_connected": bool(self.google_refresh_token),
            "voice_id": self.voice_id,
        }


class ScreenRule(Base):
    """A caller the user always takes ("allow") or never takes ("block"), checked before screening."""

    __tablename__ = "screen_rules"
    __table_args__ = (UniqueConstraint("user_id", "phone", name="uq_screen_rules_user_phone"),)

    id:         Mapped[uuid.UUID]  = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id:    Mapped[str]        = mapped_column(String(100), nullable=False, index=True)
    phone:      Mapped[str]        = mapped_column(String(20), nullable=False)   # last 10 digits
    action:     Mapped[str]        = mapped_column(String(10), nullable=False)   # "allow" | "block"
    label:      Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime]   = mapped_column(DateTime, default=utcnow)

    def to_dict(self) -> dict[str, Any]:
        return {"rule_id": str(self.id), "phone": self.phone, "action": self.action, "label": self.label}
