"""Ensure test suite never leaks local .env live API keys or makes unexpected network calls."""

from __future__ import annotations

import pytest

from app.config import get_settings


@pytest.fixture(autouse=True)
def _isolate_test_env(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("LLM_PROVIDER", "template")
    monkeypatch.setenv("SEARCH_API_PROVIDER", "none")
    monkeypatch.setenv("GOOGLE_PLACES_API_KEY", "")
    monkeypatch.setenv("DASHBOARD_PASSWORD", "")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "")
    monkeypatch.setenv("CLOUD_SYNC_URL", "")
    monkeypatch.setenv("CLOUD_SYNC_PASSWORD", "")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
