"""Контекст хранится в Redis списком из 10 сообщений, не 10 пар."""

import json
from typing import Literal, TypedDict

from redis.asyncio import Redis

HISTORY_LIMIT = 10
TTL_SECONDS = 24 * 60 * 60


class Turn(TypedDict):
    role: Literal["user", "assistant"]
    content: str


class RedisHistory:
    def __init__(self, client: Redis, bot_id: int) -> None:
        self.client = client
        # Один Redis может обслуживать несколько разных ботов.
        self.prefix = f"legal-demo:v1:{bot_id}"

    def _key(self, user_id: int, kind: str) -> str:
        return f"{self.prefix}:{user_id}:{kind}"

    def lock(self, user_id: int):
        # /forget и /agree используют тот же ключ: очистка не гоняется с записью ответа.
        return self.client.lock(self._key(user_id, "lock"), timeout=90, blocking=False)

    async def consented(self, user_id: int) -> bool:
        return bool(await self.client.exists(self._key(user_id, "consent")))

    async def accept(self, user_id: int) -> None:
        await self.client.set(self._key(user_id, "consent"), "1", ex=TTL_SECONDS)

    async def load(self, user_id: int) -> list[Turn]:
        rows = await self.client.lrange(self._key(user_id, "history"), -HISTORY_LIMIT, -1)
        result: list[Turn] = []
        for raw in rows:
            try:
                item = json.loads(raw)
            except (TypeError, ValueError):
                continue
            if (isinstance(item, dict)
                    and item.get("role") in ("user", "assistant")
                    and isinstance(item.get("content"), str)):
                result.append({"role": item["role"], "content": item["content"]})
        return result

    async def append_exchange(self, user_id: int, question: str, answer: str) -> bool:
        history_key = self._key(user_id, "history")
        consent_key = self._key(user_id, "consent")
        # Lua проверяет согласие и атомарно обновляет пару и TTL. Если согласие
        # истекло во время генерации, ответ не восстанавливает историю.
        written = await self.client.eval(
            """
            if redis.call('EXISTS', KEYS[2]) == 0 then return 0 end
            redis.call('RPUSH', KEYS[1], ARGV[1], ARGV[2])
            redis.call('LTRIM', KEYS[1], -tonumber(ARGV[3]), -1)
            redis.call('EXPIRE', KEYS[1], ARGV[4])
            redis.call('EXPIRE', KEYS[2], ARGV[4])
            return 1
            """,
            2, history_key, consent_key,
            json.dumps({"role": "user", "content": question}, ensure_ascii=False),
            json.dumps({"role": "assistant", "content": answer}, ensure_ascii=False),
            HISTORY_LIMIT, TTL_SECONDS,
        )
        return bool(written)

    async def forget(self, user_id: int) -> None:
        await self.client.delete(self._key(user_id, "history"), self._key(user_id, "consent"))
