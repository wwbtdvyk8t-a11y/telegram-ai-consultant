"""Aiogram 3: команды регистрируются раньше общего текстового фильтра."""

import logging

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandStart
from aiogram.types import LinkPreviewOptions, Message
from redis.exceptions import RedisError

from services.openai_service import Consultant, ModelUnavailable
from services.redis_service import RedisHistory
from services.text import split_for_telegram

log = logging.getLogger(__name__)

INTRO = (
    "Я ИИ-помощник по общим юридическим вопросам, а не ваш юрист. "
    "Не присылайте паспорта, имена, контакты, номера дел и другие личные данные.\n\n"
    "В рабочем режиме текст вопроса и недавний контекст передаются в OpenAI. Перед отправкой удалите из вопроса личные сведения. "
    "В Redis остаются до 10 сообщений, максимум 24 часа после последнего "
    "сохранённого обмена. /forget удаляет контекст и согласие из базы бота, "
    "но не удаляет сообщения из Telegram и не отзывает уже переданные запросы.\n\n"
    "Если хотите продолжить, отправьте /agree."
)
BUSY = "Предыдущий запрос ещё обрабатывается. Повторите через несколько секунд."
STORAGE_ERROR = "Память бота временно недоступна. Попробуйте позже."
MODEL_ERRORS = {
    "timeout": "Ответ занял слишком много времени. Попробуйте ещё раз или сократите вопрос.",
    "rate_limit": "Сервис сейчас перегружен. Попробуйте чуть позже.",
    "network": "Не удалось связаться с сервисом ответов. Попробуйте позже.",
    "configuration": "Сервис ответов сейчас недоступен. Попробуйте позже.",
    "upstream": "Не удалось получить ответ. Попробуйте позже.",
    "empty": "Не удалось получить текст. Попробуйте сформулировать вопрос иначе.",
}
MAX_INPUT = 3000


def build_router() -> Router:
    router = Router(name="legal-assistant")
    router.message.filter(F.chat.type == ChatType.PRIVATE, F.from_user)

    @router.message(CommandStart())
    @router.message(Command("help"))
    async def start(message: Message) -> None:
        log.info("incoming event=help")
        await message.answer(INTRO)

    @router.message(Command("agree"))
    async def agree(message: Message, history: RedisHistory) -> None:
        log.info("incoming event=consent")
        user_id = message.from_user.id
        try:
            async with history.lock(user_id):
                await history.accept(user_id)
        except RedisError as exc:
            if type(exc).__name__ == "LockError":
                await message.answer(BUSY)
            else:
                log.warning("redis_error operation=agree kind=%s", type(exc).__name__)
                await message.answer(STORAGE_ERROR)
            return
        await message.answer("Готов к вопросу. Кратко опишите ситуацию и укажите страну.")

    @router.message(Command("forget"))
    async def forget(message: Message, history: RedisHistory) -> None:
        log.info("incoming event=forget")
        user_id = message.from_user.id
        try:
            async with history.lock(user_id):
                await history.forget(user_id)
        except RedisError as exc:
            if type(exc).__name__ == "LockError":
                await message.answer(BUSY)
            else:
                log.warning("redis_error operation=forget kind=%s", type(exc).__name__)
                await message.answer(STORAGE_ERROR)
            return
        await message.answer("История в базе бота и согласие удалены. Для нового диалога: /agree.")

    @router.message(F.text)
    async def answer(message: Message, history: RedisHistory, consultant: Consultant) -> None:
        log.info("incoming event=text")
        question = message.text.strip()
        if question.startswith("/"):
            await message.answer("Неизвестная команда. Список действий: /help.")
            return
        if not question or len(question) > MAX_INPUT:
            await message.answer(f"Отправьте текстовый вопрос длиной до {MAX_INPUT} символов.")
            return
        user_id = message.from_user.id
        try:
            async with history.lock(user_id):
                if not await history.consented(user_id):
                    await message.answer(INTRO)
                    return
                context = await history.load(user_id)
                try:
                    answer_text = await consultant.ask(context, question)
                except ModelUnavailable as exc:
                    log.warning("model_error reason=%s", exc.reason)
                    await message.answer(MODEL_ERRORS.get(exc.reason, MODEL_ERRORS["upstream"]))
                    return
                # Пишем полную пару только после успешной генерации. Части идут по порядку.
                if not await history.append_exchange(user_id, question, answer_text):
                    await message.answer("Согласие истекло. Подтвердите его: /agree.")
                    return
                for part in split_for_telegram(answer_text):
                    if part.strip():
                        await message.answer(part, link_preview_options=LinkPreviewOptions(is_disabled=True))
        except RedisError as exc:
            if type(exc).__name__ == "LockError":
                await message.answer(BUSY)
            elif type(exc).__name__ == "LockNotOwnedError":
                # Не отправляем дубль: ответ мог уже уйти, но TTL блокировки истёк.
                log.warning("redis_error operation=unlock kind=LockNotOwnedError")
            else:
                log.warning("redis_error operation=answer kind=%s", type(exc).__name__)
                await message.answer(STORAGE_ERROR)
            return
        log.info("completed event=text")

    @router.message()
    async def non_text(message: Message) -> None:
        log.info("incoming event=non_text")
        await message.answer("Я принимаю только текст. Доступные команды: /help.")

    return router
