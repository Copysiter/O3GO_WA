from datetime import datetime
from typing import Any

from sqlalchemy import (
    DateTime, ForeignKey, Index, Integer, String, func, text
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.adapters.db.base_class import Base


class Log(Base):
    # Match the deployed dashboard indexes; autogenerate must preserve them.
    __table_args__ = (
        Index(
            "exp_dash_20261006a_account_bans", "created_at",
            postgresql_using="btree", postgresql_include=["account_id"],
            postgresql_where=text(
                "(((event)::text = 'account.status'::text) "
                "AND ((status)::text = 'banned'::text))"
            ),
        ),
        Index(
            "exp_dash_20261006a_error_history",
            # Match PostgreSQL's reflected expression to avoid false diffs.
            "event", text("NULLIF(context ->> 'operation_id'::text, ''::text)"),
            "user_id", "created_at", postgresql_using="btree",
            postgresql_where=text(
                "(((source)::text = 'ext_api'::text) AND ((event)::text = ANY "
                "((ARRAY['account.error'::character varying, "
                "'session.error'::character varying])::text[])) "
                "AND (NULLIF((context ->> 'operation_id'::text), ''::text) "
                "IS NOT NULL))"
            ),
        ),
        Index(
            "exp_dash_20261006a_error_window", "event", "created_at",
            postgresql_using="btree", postgresql_include=["user_id"],
            postgresql_where=text(
                "(((source)::text = 'ext_api'::text) AND ((event)::text = ANY "
                "((ARRAY['account.error'::character varying, "
                "'session.error'::character varying])::text[])))"
            ),
        ),
        Index(
            "exp_dash_20261006a_message_history", "message_id", "created_at",
            postgresql_using="btree", postgresql_include=["status"],
            postgresql_where=text(
                "(((event)::text = ANY ((ARRAY['message.create'::character "
                "varying, 'message.status'::character varying])::text[])) "
                "AND ((status)::text = ANY ((ARRAY['sent'::character varying, "
                "'delivered'::character varying, 'undelivered'::character "
                "varying, 'failed'::character varying])::text[])))"
            ),
        ),
        Index(
            "exp_dash_20261006a_message_window", "created_at",
            postgresql_using="btree", postgresql_include=["message_id"],
            postgresql_where=text(
                "(((event)::text = ANY ((ARRAY['message.create'::character "
                "varying, 'message.status'::character varying])::text[])) "
                "AND ((status)::text = ANY ((ARRAY['sent'::character varying, "
                "'delivered'::character varying, 'undelivered'::character "
                "varying, 'failed'::character varying])::text[])))"
            ),
        ),
        Index(
            "exp_dash_20261006a_session_window", "created_at",
            postgresql_using="btree",
            postgresql_include=["session_id", "event", "status", "source"],
            postgresql_where=text(
                "((((event)::text = 'session.create'::text) "
                "AND ((status)::text = 'active'::text)) OR "
                "(((event)::text = 'session.status'::text) AND "
                "((status)::text = ANY ((ARRAY['finished'::character varying, "
                "'banned'::character varying])::text[]))))"
            ),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    event: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    account_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("account.id", ondelete="CASCADE"),
        nullable=True, index=True
    )
    session_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("session.id", ondelete="CASCADE"),
        nullable=True, index=True
    )
    message_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("message.id", ondelete="CASCADE"),
        nullable=True, index=True
    )
    user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("user.id", ondelete="SET NULL"),
        nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(
        String(32), nullable=True, index=True
    )
    geo: Mapped[str | None] = mapped_column(
        String(32), nullable=True, index=True
    )
    context: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(), nullable=False, index=True
    )

    account = relationship("Account", lazy="selectin")
    session = relationship("Session", lazy="selectin")
    message = relationship("Message", lazy="selectin")
    user = relationship("User", lazy="selectin")
