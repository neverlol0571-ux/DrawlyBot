"""Android entrypoint for the embedded Chaquopy runtime."""
import json
import threading
from .bot import DrawlyBot
from .config import Config
from .db import Database
from .schedule import parse_moscow_deadline, format_moscow_deadline

_lock = threading.RLock()
_instance = None
_thread = None
_last_error = None
_database_path = None


def start_bot(token, developer_id, client_id, client_username, public_channel, database_path):
    global _instance, _thread, _last_error, _database_path
    with _lock:
        if _thread is not None and _thread.is_alive():
            return "already_running"
        _database_path = str(database_path)
        config = Config(
            bot_token=str(token), developer_id=int(developer_id), client_id=int(client_id),
            client_username=str(client_username or "").lstrip("@"),
            database_path=str(database_path), draw_delay_seconds=300,
            public_results_chat_id=str(public_channel or "").strip(),
        )
        if config.developer_id <= 0 or config.client_id <= 0 or config.developer_id == config.client_id:
            raise ValueError("Нужны два разных корректных Telegram ID")
        instance = DrawlyBot(config)
        # Verify the token and Telegram connectivity before reporting a successful start.
        instance.bot.get_me()
        _instance = instance
        _last_error = None

        def run():
            global _last_error, _instance, _thread
            try:
                instance.run()
            except Exception as exc:
                _last_error = f"{type(exc).__name__}: {exc}"
            finally:
                with _lock:
                    if _thread is threading.current_thread():
                        _thread = None
                    if _instance is instance:
                        _instance = None

        _thread = threading.Thread(target=run, name="DrawlyBotPolling", daemon=True)
        _thread.start()
        return "started"


def stop_bot():
    global _instance, _thread
    with _lock:
        instance = _instance
        thread = _thread
    if instance is not None:
        instance.shutdown()
    if thread is not None and thread is not threading.current_thread():
        thread.join(timeout=5)
    with _lock:
        if thread is not None and not thread.is_alive() and _thread is thread:
            _thread = None
            _instance = None
    return "stopped" if thread is None or not thread.is_alive() else "stopping"


def runtime_status():
    with _lock:
        if _last_error:
            return f"error: {_last_error}"
        if _thread is not None and _thread.is_alive():
            return "running"
        return "stopped"


def runtime_stats_json():
    with _lock:
        instance = _instance
        database_path = _database_path
    try:
        stats = instance.db.stats() if instance is not None else (
            Database(database_path).stats() if database_path else
            {"users": 0, "entries": 0, "giveaways": 0, "open": 0, "active": 0}
        )
    except Exception:
        stats = {"users": 0, "entries": 0, "giveaways": 0, "open": 0, "active": 0}
    return json.dumps(stats, ensure_ascii=False)



def app_create_giveaway(title, winner_count, description="", close_at_msk=""):
    """Create a giveaway from the Android admin dashboard."""
    with _lock:
        instance = _instance
    if instance is None:
        raise RuntimeError("Сначала запусти Telegram-бота")
    title = str(title).strip()
    description = str(description or "").strip()
    winner_count = int(winner_count)
    if not title or len(title) > 120:
        raise ValueError("Название должно содержать от 1 до 120 символов")
    if not 1 <= winner_count <= 100:
        raise ValueError("Число победителей должно быть от 1 до 100")
    if len(description) > 1000:
        raise ValueError("Описание не должно превышать 1000 символов")
    close_at_utc = parse_moscow_deadline(close_at_msk)
    giveaway_id, token = instance.db.create_giveaway(title, description, winner_count, close_at_utc)
    username = instance.bot.get_me().username
    link = f"https://t.me/{username}?start=g_{token}"
    close_text = format_moscow_deadline(close_at_utc) if close_at_utc else "вручную администратором"
    opening = (f"🎉 <b>ОТКРЫТ РОЗЫГРЫШ</b>\n🎁 <b>{title}</b>\n"
               f"🏆 Максимум победителей: <b>{winner_count}</b>\n"
               f"📝 Описание: {description or '—'}\n"
               f"⏰ Закрытие набора: <b>{close_text}</b>\n"
               f"🔗 <a href='{link}'>Участвовать</a>")
    instance.db.queue_channel_notice(giveaway_id, "opened", instance.config.public_channels, opening)
    instance.db.log(instance.config.developer_id, "create_giveaway_android", str(giveaway_id))
    return json.dumps({"id": giveaway_id, "title": title, "link": link, "close_at": close_text}, ensure_ascii=False)


def app_giveaways_json():
    with _lock:
        instance = _instance
        database_path = _database_path
    db = instance.db if instance is not None else (Database(database_path) if database_path else None)
    if db is None:
        return "[]"
    rows = db.list_giveaways(30)
    return json.dumps([{
        "id": row["id"], "title": row["title"], "status": row["status"],
        "participants": row["participant_count"], "winners": row["winner_count"], "close_at": row["close_at_utc"] or ""
    } for row in rows], ensure_ascii=False)


def app_close_giveaway(giveaway_id):
    with _lock:
        instance = _instance
    if instance is None:
        raise RuntimeError("Сначала запусти Telegram-бота")
    giveaway = instance.db.get_giveaway_by_id(int(giveaway_id))
    if giveaway is None or giveaway["status"] != "open":
        raise ValueError("Этот розыгрыш не найден или набор уже закрыт")
    if not instance.db.close_giveaway(int(giveaway_id)):
        raise RuntimeError("Не удалось закрыть набор")
    instance.db.claim_draw(int(giveaway_id), 300)
    title = str(giveaway["title"]).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    count = instance.db.participant_count(int(giveaway_id))
    instance.db.queue_channel_notice(int(giveaway_id), "closed", instance.config.public_channels,
        f"🔒 <b>Набор закрыт!</b>\n🎁 {title}\n👥 Участников: {count}")
    instance.db.queue_channel_notice(int(giveaway_id), "results_in_5", instance.config.public_channels,
        f"🏆 <b>Итоги через 5 минут!</b>\nРезультаты розыгрыша «{title}» скоро появятся здесь.")
    instance.db.log(instance.config.developer_id, "close_giveaway_android", str(giveaway_id))
    return "Набор закрыт. Итоги автоматически через 5 минут."



def app_broadcast(caption, file_paths_json="[]"):
    """Broadcast text and up to ten local files to users who started the bot."""
    import os
    with _lock:
        instance = _instance
    if instance is None:
        raise RuntimeError("Сначала запусти Telegram-бота")
    caption = str(caption or "").strip()
    try:
        paths = json.loads(str(file_paths_json or "[]"))
    except Exception as exc:
        raise ValueError("Некорректный список файлов") from exc
    if not isinstance(paths, list) or len(paths) > 10:
        raise ValueError("Можно прикрепить не более 10 файлов за одну рассылку")
    paths = [str(path) for path in paths]
    if not caption and not paths:
        raise ValueError("Добавь текст или хотя бы один файл")
    for path in paths:
        if not os.path.isfile(path):
            raise ValueError("Файл не найден: " + os.path.basename(path))
        if os.path.getsize(path) > 49 * 1024 * 1024:
            raise ValueError("Файл больше лимита Telegram Bot API: " + os.path.basename(path))
    targets = instance.db.broadcast_targets()
    sent, failed = 0, 0
    for target in targets:
        try:
            if not paths:
                instance.bot.send_message(target["telegram_id"], caption)
            else:
                for index, path in enumerate(paths):
                    with open(path, "rb") as stream:
                        if index == 0 and caption:
                            instance.bot.send_document(target["telegram_id"], stream, caption=caption)
                        else:
                            instance.bot.send_document(target["telegram_id"], stream)
            sent += 1
        except Exception as exc:
            failed += 1
            if instance._is_permanent_delivery_error(exc):
                instance.db.set_user_blocked(target["telegram_id"])
            else:
                instance.db.log(0, "broadcast_delivery_error",
                                str(target["telegram_id"]) + ":" + type(exc).__name__)
    instance.db.log(instance.config.developer_id, "broadcast_completed",
                    json.dumps({"sent": sent, "failed": failed, "files": len(paths)}, ensure_ascii=False))
    return json.dumps({"sent": sent, "failed": failed, "total": len(targets)}, ensure_ascii=False)


def app_draw_giveaway(giveaway_id):
    with _lock:
        instance = _instance
    if instance is None:
        raise RuntimeError("Сначала запусти Telegram-бота")
    giveaway = instance.db.get_giveaway_by_id(int(giveaway_id))
    if giveaway is None or giveaway["status"] != "closed":
        raise ValueError("Сначала закрой набор")
    if not instance.db.claim_draw(int(giveaway_id), instance.config.draw_delay_seconds):
        raise RuntimeError("Не удалось запланировать подведение итогов")
    instance.db.log(instance.config.developer_id, "draw_started_android", str(giveaway_id))
    return "Итоги будут подведены через 5 минут"
