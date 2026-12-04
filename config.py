"""Настройки запуска. Действующие переменные среды важнее локального .env."""

import os
import re
from dataclasses import dataclass

from dotenv import load_dotenv


class ConfigError(Exception):
    """Сообщения этой ошибки никогда не содержат значения секретов."""


@dataclass(frozen=True, slots=True)
class Settings:
    telegram_token: str
    openai_key: str
    model: str
    redis_url: str
    mode: str

    @classmethod
    def load(cls) -> "Settings":
        load_dotenv(override=False)
        token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        key = os.environ.get("OPENAI_API_KEY", "").strip()
        model = os.environ.get("OPENAI_MODEL", "gpt-4.1-mini").strip()
        redis_url = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0").strip()
        mode = os.environ.get("OPENAI_MODE", "live").strip()

        if not re.fullmatch(r"[1-9][0-9]*:[A-Za-z0-9_-]+", token):
            raise ConfigError("Задайте действительный TELEGRAM_BOT_TOKEN в окружении.")
        if mode not in {"live", "mock"}:
            raise ConfigError("OPENAI_MODE должен быть live или mock.")
        if mode == "live" and not key:
            raise ConfigError("В режиме live требуется OPENAI_API_KEY.")
        if not model or not redis_url.startswith(("redis://", "rediss://")):
            raise ConfigError("Проверьте OPENAI_MODEL и REDIS_URL.")
        return cls(token, key, model, redis_url, mode)