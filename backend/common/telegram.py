"""Owner submissions and short-lived interaction state, separate from collected news."""

from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    String,
    Text,
    false,
    func,
    true,
)
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from .database import Base


class Material(Base):
    __tablename__ = "bot_materials"
    __table_args__ = (
        CheckConstraint("kind IN ('post', 'link', 'idea')", name="material_kind"),
        CheckConstraint("body <> '' OR url IS NOT NULL", name="material_content"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    kind: Mapped[str] = mapped_column(String(8))
    body: Mapped[str] = mapped_column(Text)
    url: Mapped[str | None] = mapped_column(Text)
    comment: Mapped[str | None] = mapped_column(Text)
    priority: Mapped[bool] = mapped_column(Boolean, server_default=true())
    removed: Mapped[bool] = mapped_column(Boolean, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class MaterialKey(Base):
    """Different public permalinks of a forwarded album point at one card."""

    __tablename__ = "bot_material_keys"

    identity: Mapped[str] = mapped_column(String(64), primary_key=True)
    material_id: Mapped[int] = mapped_column(ForeignKey("bot_materials.id", ondelete="CASCADE"))


class Cursor(Base):
    __tablename__ = "bot_cursors"

    bot_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    offset: Mapped[int] = mapped_column(BigInteger)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Dialog(Base):
    """One screen's one-use buttons. Only unresolved input lives in draft."""

    __tablename__ = "bot_dialogs"

    token: Mapped[str] = mapped_column(String(24), primary_key=True)
    bot_id: Mapped[int] = mapped_column(BigInteger)
    owner_id: Mapped[int] = mapped_column(BigInteger)
    actions: Mapped[list[str]] = mapped_column(ARRAY(Text))
    prompt: Mapped[str | None] = mapped_column(Text)
    draft: Mapped[str | None] = mapped_column(Text)
    origin_id: Mapped[int | None] = mapped_column(BigInteger)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
