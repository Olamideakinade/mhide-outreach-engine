"""Application configuration and safety guardrails loaded from environment."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed environment settings with safe deliverability defaults."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Runtime & safety
    app_env: Literal["development", "production", "test"] = "development"
    dry_run: bool = True
    log_level: str = "INFO"
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    dashboard_password: str = ""
    public_base_url: str = "https://mhide-outreach-engine.onrender.com"

    # Optional Telegram notifications & automatic 2-way cloud sync
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    cloud_sync_url: str = ""
    cloud_sync_password: str = ""

    # Database
    database_url: str = "sqlite:///./data/outreach.db"

    # Deliverability guardrails
    default_daily_cap: int = Field(default=15, ge=1, le=100)
    max_gmail_daily_cap: int = Field(default=30, ge=1, le=50)
    max_custom_domain_daily_cap: int = Field(default=50, ge=1, le=150)
    review_mode: bool = True

    bounce_rate_pause_threshold: float = Field(default=0.10, ge=0.01, le=0.5)
    bounce_min_sent_sample: int = Field(default=20, ge=1, le=500)

    # Lead local send window (weekday business hours: 8:30 AM – 5:00 PM local time)
    send_window_start_hour: int = Field(default=8, ge=0, le=23)
    send_window_start_minute: int = Field(default=30, ge=0, le=59)
    send_window_end_hour: int = Field(default=17, ge=0, le=23)
    send_window_end_minute: int = Field(default=0, ge=0, le=59)

    # Pacing between sends (seconds)
    min_send_delay_seconds: int = Field(default=240, ge=0, le=3600)
    max_send_delay_seconds: int = Field(default=600, ge=0, le=7200)

    # Mail sender
    mail_provider: Literal["gmail_smtp", "gmail_api"] = "gmail_smtp"
    sender_email: str = "mhide.dev@gmail.com"
    sender_name: str = "Mhide"
    sender_title: str = "Web & Mobile App Developer"
    sender_portfolio_url: str = ""
    sender_project_urls: str = ""

    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = Field(default=465, ge=1, le=65535)
    imap_host: str = "imap.gmail.com"
    imap_port: int = Field(default=993, ge=1, le=65535)
    smtp_password: str = ""

    # Lead discovery & auditing
    overpass_user_agent: str = "MhideOutreachEngine/0.1 (contact: mhide.dev@gmail.com)"
    pagespeed_api_key: str = ""
    google_places_api_key: str = ""
    search_api_provider: Literal["none", "brave", "yep", "google_cse", "ddgs"] = "none"
    search_api_key: str = ""
    yep_api_key: str = ""
    search_engine_id: str = ""
    companies_house_api_key: str = ""

    # AI copywriter
    llm_provider: Literal["template", "gemini", "openai"] = "template"
    gemini_api_key: str = ""
    openai_api_key: str = ""
    llm_model: str = ""

    # Email verification
    email_verifier_provider: Literal[
        "mx_only", "millionverifier", "zerobounce", "neverbounce"
    ] = "mx_only"
    email_verifier_api_key: str = ""

    @model_validator(mode="after")
    def _validate_safety_windows(self) -> "Settings":
        # Normalize blank or legacy postgres:// URLs for cloud hosts (Render/Neon/Supabase)
        raw_db = (self.database_url or "").strip()
        if not raw_db:
            self.database_url = "sqlite:///./data/outreach.db"
        elif raw_db.startswith("postgres://"):
            self.database_url = "postgresql+psycopg2://" + raw_db[len("postgres://") :]
        elif raw_db.startswith("postgresql://"):
            self.database_url = "postgresql+psycopg2://" + raw_db[len("postgresql://") :]

        if self.min_send_delay_seconds > self.max_send_delay_seconds:
            raise ValueError(
                "MIN_SEND_DELAY_SECONDS must be <= MAX_SEND_DELAY_SECONDS"
            )
        start_total = self.send_window_start_hour * 60 + self.send_window_start_minute
        end_total = self.send_window_end_hour * 60 + self.send_window_end_minute
        if start_total >= end_total:
            raise ValueError(
                "Send window start time must be earlier than send window end time"
            )
        return self

    @property
    def project_links(self) -> list[str]:
        """Parsed list of live client project URLs for replies and DMs."""
        return [u.strip() for u in (self.sender_project_urls or "").split(",") if u.strip()]

    @property
    def is_gmail_address(self) -> bool:
        """True when sending from a consumer @gmail.com / @googlemail.com inbox."""
        email_lower = self.sender_email.strip().lower()
        return email_lower.endswith("@gmail.com") or email_lower.endswith(
            "@googlemail.com"
        )

    @property
    def hard_daily_ceiling(self) -> int:
        """Upper safety ceiling based on sender domain type."""
        if self.is_gmail_address:
            return self.max_gmail_daily_cap
        return self.max_custom_domain_daily_cap

    def effective_daily_cap(self, requested_cap: int | None = None) -> int:
        """Clamp a requested daily cap to the active inbox's safety ceiling."""
        raw = self.default_daily_cap if requested_cap is None else requested_cap
        return max(1, min(raw, self.hard_daily_ceiling))

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def sqlite_path(self) -> Path | None:
        """Return resolved SQLite file path, or None for in-memory / non-SQLite."""
        prefix = "sqlite:///"
        if not self.database_url.startswith(prefix):
            return None
        raw = self.database_url[len(prefix) :]
        if not raw or raw == ":memory:" or raw.startswith("file::memory:"):
            return None
        return Path(raw)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
