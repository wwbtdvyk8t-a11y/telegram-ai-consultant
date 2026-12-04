"""Точка входа: ресурсы создаются один раз и закрываются при остановке."""

import asyncio
import logging
from contextlib import AsyncExitStack

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import ErrorEvent
from openai import AsyncOpenAI
from redis.asyncio import Redis

from config import ConfigError, Settings
from handlers.user_handlers import build_router
from services.openai_service import MockConsultant, OpenAIConsultant
from services.redis_service import RedisHistory

log = logging.getLogger(__name__)


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.include_router(build_router())

    @dp.error()
    async def on_error(event: ErrorEvent) -> bool:
        # Не выводим traceback этих исключений: SDK может включить тело запроса.
        log.error("update_failed kind=%s", type(event.exception).__name__)
        return True

    return dp


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # Наши метрики остаются, транспортные журналы (включая URL) отключены.
    for name in ("openai", "httpx", "httpcore", "aiohttp", "aiogram"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.addHandler(logging.NullHandler())
        logger.propagate = False


async def run() -> None:
    settings = Settings.load()
    async with AsyncExitStack() as stack:
        redis = Redis.from_url(
            settings.redis_url, encoding="utf-8", decode_responses=True,
            socket_connect_timeout=3, socket_timeout=3,
        )
        stack.push_async_callback(redis.aclose)
        await redis.ping()
        if settings.mode == "live":
            api = AsyncOpenAI(api_key=settings.openai_key, timeout=20.0, max_retries=0)
            stack.push_async_callback(api.close)
            consultant = OpenAIConsultant(api, settings.model)
        else:
            consultant = MockConsultant()
        bot = Bot(settings.telegram_token, session=AiohttpSession(timeout=10))
        stack.push_async_callback(bot.session.close)
        history = RedisHistory(redis, bot.id)
        dispatcher = build_dispatcher()
        log.info("bot_started mode=%s", settings.mode)
        # Один long-polling процесс на токен. Не удаляем чужой webhook автоматически.
        await dispatcher.start_polling(
            bot, history=history, consultant=consultant,
            allowed_updates=dispatcher.resolve_used_update_types(),
            close_bot_session=False, tasks_concurrency_limit=32,
            tasks_shutdown_timeout=40.0,
        )
        log.info("bot_stopped")


if __name__ == "__main__":
    configure_logging()
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
    except ConfigError as exc:
        log.error("configuration_error: %s", exc)
        raise SystemExit(2) from None
    except Exception as exc:
        log.error("startup_or_polling_failed kind=%s", type(exc).__name__)
        raise SystemExit(1) from None
