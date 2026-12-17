"""Парсинг времени закрытия розыгрыша по московскому времени."""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

MOSCOW = ZoneInfo("Europe/Moscow")

def parse_moscow_deadline(value):
    value = str(value or "").strip()
    if not value:
        return None
    try:
        local = datetime.strptime(value, "%Y-%m-%d %H:%M").replace(tzinfo=MOSCOW)
    except ValueError as exc:
        raise ValueError("Введи дату и время в формате ГГГГ-ММ-ДД ЧЧ:ММ (МСК)") from exc
    if local.timestamp() <= datetime.now(MOSCOW).timestamp():
        raise ValueError("Время закрытия должно быть в будущем по Москве")
    return local.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")

def format_moscow_deadline(value):
    if not value:
        return ""
    parsed = datetime.strptime(value, "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
    return parsed.astimezone(MOSCOW).strftime("%d.%m.%Y в %H:%M МСК")
