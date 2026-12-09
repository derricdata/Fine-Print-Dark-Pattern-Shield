"""SQLAlchemy database models and session setup for Fine-Print & Dark-Pattern Shield."""

import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, create_engine, inspect, text
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

load_dotenv()

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite:///./shield_audits.db")
if DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace("postgres://", "postgresql://", 1)

connect_args = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}
engine = create_engine(DATABASE_URL, connect_args=connect_args, future=True)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


class User(Base):
    """Represents an optional user or client profile for audit attribution."""

    __tablename__ = "users"

    id = Column(Integer, primary_key=True, index=True)
    email = Column(String(255), unique=True, index=True, nullable=False)
    display_name = Column(String(120), nullable=True)
    created_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    audits = relationship("AuditLog", back_populates="user", cascade="all, delete-orphan")


class AuditLog(Base):
    """Stores each text/checkout or PDF contract audit result."""

    __tablename__ = "audit_logs"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True, index=True)
    source_type = Column(String(32), nullable=False, index=True)  # "text" | "pdf" | "webpage"
    source_label = Column(String(255), nullable=True)  # filename, page URL/title, etc.
    language = Column(String(32), nullable=False, default="English")
    content_hash = Column(String(64), nullable=True, index=True)
    risk_score = Column(Integer, nullable=False)
    risk_level = Column(String(16), nullable=False, index=True)  # "GREEN" | "AMBER" | "RED"
    headline = Column(String(512), nullable=False)
    summary_json = Column(Text, nullable=False)
    created_at = Column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        nullable=False,
        index=True,
    )

    user = relationship("User", back_populates="audits")


def init_db() -> None:
    """Create database tables if they do not exist and apply safe column migrations."""
    Base.metadata.create_all(bind=engine)
    inspector = inspect(engine)
    columns = {col["name"] for col in inspector.get_columns("audit_logs")}
    if "content_hash" not in columns:
        with engine.begin() as conn:
            conn.execute(text("ALTER TABLE audit_logs ADD COLUMN content_hash VARCHAR(64)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS ix_audit_logs_content_hash ON audit_logs (content_hash)"))


def get_db():
    """FastAPI dependency yielding a scoped SQLAlchemy session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
