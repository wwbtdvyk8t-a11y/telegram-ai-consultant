import unittest

from fakeredis import FakeAsyncRedis

from services.redis_service import HISTORY_LIMIT, RedisHistory
from services.text import split_for_telegram


class SplitForTelegramTests(unittest.TestCase):
    def assert_valid_chunks(self, text: str, chunks: list[str]) -> None:
        self.assertEqual("".join(chunks), text)
        for chunk in chunks:
            self.assertTrue(chunk)
            self.assertLessEqual(len(chunk.encode("utf-16-le")) // 2, 4096)

    def test_empty_short_and_exact_limit(self):
        self.assertEqual(split_for_telegram(""), [])
        self.assertEqual(split_for_telegram("Короткий ответ"), ["Короткий ответ"])
        text = "я" * 4096
        self.assertEqual(split_for_telegram(text), [text])

    def test_splits_long_word_without_losing_text(self):
        text = "я" * 4097
        chunks = split_for_telegram(text)
        self.assertEqual([len(chunk) for chunk in chunks], [4096, 1])
        self.assert_valid_chunks(text, chunks)

    def test_preserves_whitespace(self):
        text = ("Первое слово.\nВторое   слово. " * 400) + " \n"
        chunks = split_for_telegram(text)
        self.assertGreater(len(chunks), 1)
        self.assert_valid_chunks(text, chunks)

    def test_emoji_use_two_utf16_units(self):
        text = "🙂" * 2049
        chunks = split_for_telegram(text)
        self.assertEqual([len(chunk) for chunk in chunks], [2048, 1])
        self.assert_valid_chunks(text, chunks)


class RedisHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.redis = FakeAsyncRedis(decode_responses=True)
        self.addAsyncCleanup(self.redis.aclose)
        self.history = RedisHistory(self.redis, bot_id=100)

    async def test_writes_only_after_consent(self):
        user_id = 1
        self.assertFalse(await self.history.consented(user_id))
        self.assertFalse(await self.history.append_exchange(user_id, "Вопрос", "Ответ"))
        self.assertEqual(await self.history.load(user_id), [])

        await self.history.accept(user_id)
        self.assertTrue(await self.history.consented(user_id))
        self.assertTrue(await self.history.append_exchange(user_id, "Вопрос", "Ответ"))
        self.assertEqual(
            await self.history.load(user_id),
            [
                {"role": "user", "content": "Вопрос"},
                {"role": "assistant", "content": "Ответ"},
            ],
        )

    async def test_keeps_only_last_ten_messages_in_order(self):
        user_id = 1
        await self.history.accept(user_id)
        for i in range(7):
            self.assertTrue(await self.history.append_exchange(user_id, f"Q{i}", f"A{i}"))

        expected = []
        for i in range(2, 7):
            expected.extend([
                {"role": "user", "content": f"Q{i}"},
                {"role": "assistant", "content": f"A{i}"},
            ])

        self.assertEqual(HISTORY_LIMIT, 10)
        self.assertEqual(await self.history.load(user_id), expected)

    async def test_isolates_users_and_clears_history_on_forget(self):
        await self.history.accept(1)
        await self.history.accept(2)
        await self.history.append_exchange(1, "Q1", "A1")
        await self.history.append_exchange(2, "Q2", "A2")

        self.assertEqual((await self.history.load(1))[0]["content"], "Q1")
        self.assertEqual((await self.history.load(2))[0]["content"], "Q2")

        await self.history.forget(1)
        self.assertFalse(await self.history.consented(1))
        self.assertEqual(await self.history.load(1), [])
        self.assertFalse(await self.history.append_exchange(1, "Q3", "A3"))
        self.assertTrue(await self.history.consented(2))
        self.assertEqual((await self.history.load(2))[0]["content"], "Q2")


if __name__ == "__main__":
    unittest.main()
