"""Консервативное разбиение длинных ответов под лимит Telegram."""


def split_for_telegram(text: str, limit: int = 4096) -> list[str]:
    """Меряем UTF-16, не теряем пробелы, не разрезаем Unicode-символ пополам."""
    if limit < 2:
        raise ValueError("limit must be at least 2")
    parts: list[str] = []
    pos = 0
    while pos < len(text):
        end, units, boundary = pos, 0, pos
        while end < len(text):
            weight = 2 if ord(text[end]) >= 0x10000 else 1
            if units + weight > limit:
                break
            units += weight
            end += 1
            if text[end - 1].isspace():
                boundary = end
        # Переносим по пробелу, если не получим чрезмерно короткую часть.
        if end < len(text) and boundary - pos >= (end - pos) // 2 and boundary > pos:
            end = boundary
        parts.append(text[pos:end])
        pos = end
    return parts
