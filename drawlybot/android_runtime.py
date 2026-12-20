"""Android entrypoint for the embedded Chaquopy runtime."""
import json
import threading
from datetime import datetime, timezone, timedelta
from .bot import DrawlyBot
from .config import Config
from .db import Database

_lock = threading.RLock()
_instance = None
_thread = None
_last_error = None
_database_path = None
_backup_thread = None
_backup_stop = threading.Event()


def _write_safety_backup(database_path):
    """Keep up to five rolling private SQLite snapshots."""
    from pathlib import Path
    backup_dir = Path(database_path).parent / "drawlybot-safety-backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    destination = backup_dir / f"drawlybot-{stamp}.sqlite3"
    Database(database_path).backup_to(str(destination))
    backups = sorted(backup_dir.glob("drawlybot-*.sqlite3"),
                     key=lambda path: path.stat().st_mtime, reverse=True)
    for old in backups[5:]:
        try:
            old.unlink()
        except OSError:
            pass
    return str(destination)


def _start_safety_backup_loop(database_path):
    global _backup_thread
    with _lock:
        if _backup_thread is not None and _backup_thread.is_alive():
            return
        _backup_stop.clear()

        def worker():
            while not _backup_stop.wait(300):
                try:
                    _write_safety_backup(database_path)
                except Exception:
                    # Backup failure must never stop Telegram polling.
                    pass

        _backup_thread = threading.Thread(
            target=worker, name="DrawlyBotSafetyBackup", daemon=True
        )
        _backup_thread.start()


def configure_database_path(database_path):
    global _database_path
    with _lock:
        _database_path = str(database_path)
    Database(_database_path)
    # Create a first copy immediately, then keep rolling copies every five minutes.
    _write_safety_backup(_database_path)
    _start_safety_backup_loop(_database_path)
    return _database_path


def app_export_cloud_snapshot_json():
    with _lock:
        database_path = _database_path
    if not database_path:
        raise RuntimeError("Не задан путь к локальной базе")
    return json.dumps(Database(database_path).export_cloud_snapshot(), ensure_ascii=False)


def app_import_cloud_snapshot_json(snapshot_json):
    with _lock:
        database_path = _database_path
    if not database_path:
        raise RuntimeError("Не задан путь к локальной базе")
    # merge_cloud_snapshot uses a single SQLite write transaction. WAL + busy_timeout
    # serialize this merge with active bot writes without stopping Telegram polling.
    return json.dumps(
        Database(database_path).merge_cloud_snapshot(str(snapshot_json)),
        ensure_ascii=False,
    )


def app_backup_to(destination_path):
    with _lock:
        database_path = _database_path
    if not database_path:
        raise RuntimeError("Сначала настрой путь к локальной базе приложения")
    size = Database(database_path).backup_to(str(destination_path))
    return json.dumps({"path": str(destination_path), "bytes": size}, ensure_ascii=False)


def app_restore_from(source_path):
    with _lock:
        thread = _thread
        database_path = _database_path
    if thread is not None and thread.is_alive():
        raise RuntimeError("Перед восстановлением останови Telegram-бота")
    if not database_path:
        raise RuntimeError("Сначала настрой путь к локальной базе приложения")
    size = Database(database_path).restore_from(str(source_path))
    Database(database_path)  # Apply migrations from the installed app version.
    return json.dumps({"restored": True, "bytes": size}, ensure_ascii=False)


def start_bot(token, developer_id, client_id, client_username, public_channel, database_path, developer_username=""):
    global _instance, _thread, _last_error, _database_path
    with _lock:
        if _thread is not None and _thread.is_alive():
            return "already_running"
        _database_path = str(database_path)
        Database(_database_path)
        _write_safety_backup(_database_path)
        _start_safety_backup_loop(_database_path)
        config = Config(
            bot_token=str(token), developer_id=int(developer_id), client_id=int(client_id),
            client_username=str(client_username or "").lstrip("@"),
            database_path=str(database_path), draw_delay_seconds=300,
            public_results_chat_id=(str(public_channel or "").split(",")[0].strip()),
            public_channel_ids=tuple(dict.fromkeys(v.strip() for v in str(public_channel or "").split(",") if v.strip())),
            developer_username=str(developer_username or "").lstrip("@"),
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



def app_create_giveaway(title, winner_count, description="", participation_mode=1,
                        required_channels_json="[]", organizer_id=None,
                        referral_chats_json="[]", referral_bots_json="[]",
                        close_year="", close_day_month="", close_time=""):
    """Create a giveaway, including optional referral links and Moscow auto-close."""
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
    try:
        sponsors = json.loads(str(required_channels_json or "[]"))
        referral_chats = json.loads(str(referral_chats_json or "[]"))
        referral_bots = json.loads(str(referral_bots_json or "[]"))
    except (TypeError, ValueError) as exc:
        raise ValueError("Некорректный список ссылок") from exc
    participation_mode = int(participation_mode)
    if participation_mode not in (1, 2):
        raise ValueError("Выбери режим участия 1 или 2")
    if participation_mode == 1:
        sponsors, referral_chats, referral_bots = [], [], []
    if len(sponsors) > 10 or len(referral_chats) > 20 or len(referral_bots) > 20:
        raise ValueError("Превышен лимит ссылок одного из типов")
    normalized_sponsors = []
    for link in sponsors:
        item = str(link).strip()
        if item.startswith("https://t.me/"):
            item = "@" + item.removeprefix("https://t.me/").strip("/").split("/")[0]
        elif item.startswith("t.me/"):
            item = "@" + item.removeprefix("t.me/").strip("/").split("/")[0]
        if not (item.startswith("@") or item.lstrip("-").isdigit()):
            raise ValueError("Для спонсоров используй публичные ссылки https://t.me/channel или @channel")
        if item not in normalized_sponsors:
            normalized_sponsors.append(item)
    # Only sponsor chats require the bot to be an administrator and allow membership checks.
    for channel in normalized_sponsors:
        try:
            instance.bot.get_chat(channel)
            bot_member = instance.bot.get_chat_member(channel, instance.bot.get_me().id)
            if bot_member.status not in ("administrator", "creator"):
                raise ValueError("bot is not an administrator")
        except Exception as exc:
            raise ValueError("Бот должен быть администратором спонсорского чата " + channel + ".") from exc
    referral_chats = [str(x).strip() for x in referral_chats if str(x).strip()]
    if any(not x.startswith(("https://t.me/", "http://t.me/")) for x in referral_chats):
        raise ValueError("Реферальные чаты должны быть ссылками https://t.me/...")
    referral_bots = [str(x).strip() for x in referral_bots if str(x).strip()]
    if any(not x.startswith("https://t.me/") or "?start=" not in x for x in referral_bots):
        raise ValueError("Реферальные боты: https://t.me/botname?start=код")
    organizer_id = int(organizer_id) if organizer_id is not None else int(instance.config.developer_id)
    if organizer_id not in instance.config.admin_ids:
        raise ValueError("Организатор должен быть одним из двух администраторов")
    organizer_username = (instance.config.developer_username if organizer_id == instance.config.developer_id
                          else instance.config.client_username)
    try:
        organizer_chat = instance.bot.get_chat(organizer_id)
        organizer_username = getattr(organizer_chat, "username", None) or organizer_username
    except Exception:
        pass
    requirements = {
        "referral_chats": referral_chats,
        "sponsor_chats": normalized_sponsors,
        "referral_bots": referral_bots,
    }
    giveaway_id, token = instance.db.create_giveaway(
        title, description, winner_count, participation_mode, normalized_sponsors,
        organizer_id, organizer_username, requirements
    )
    if any(str(value or "").strip() for value in (close_year, close_day_month, close_time)):
        try:
            year_text = str(close_year).strip()
            day_month_text = str(close_day_month).strip()
            clock_text = str(close_time).strip()
            if not (year_text.isdigit() and len(year_text) == 4):
                raise ValueError
            local_dt = datetime.strptime(
                f"{day_month_text}.{year_text} {clock_text}", "%d.%m.%Y %H:%M"
            ).replace(tzinfo=timezone(timedelta(hours=3)))
        except ValueError as exc:
            # Do not leave a half-created giveaway when the optional schedule is malformed.
            instance.db.delete_unstarted_giveaway(giveaway_id)
            raise ValueError("Автозакрытие: укажи год, дату ДД.ММ и время ЧЧ:ММ по Москве.") from exc
        if local_dt.astimezone(timezone.utc) <= datetime.now(timezone.utc):
            instance.db.delete_unstarted_giveaway(giveaway_id)
            raise ValueError("Время автозакрытия должно быть в будущем.")
        utc_value = local_dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        if not instance.db.set_scheduled_close(giveaway_id, utc_value):
            raise ValueError("Не удалось назначить автоматическое закрытие.")
        instance.queue_schedule_announcement(giveaway_id, utc_value)
    username = instance.bot.get_me().username
    link = f"https://t.me/{username}?start=g_{token}"
    instance.queue_open_announcement(giveaway_id, title, description, winner_count, link)
    instance.db.log(organizer_id, "create_giveaway_android", str(giveaway_id))
    return json.dumps({"id": giveaway_id, "title": title, "link": link}, ensure_ascii=False)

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
        "participants": row["participant_count"], "winners": row["winner_count"],
        "scheduled_close_at": row["scheduled_close_at"] or ""
    } for row in rows], ensure_ascii=False)



def _app_database():
    with _lock:
        instance = _instance
        database_path = _database_path
    db = instance.db if instance is not None else (Database(database_path) if database_path else None)
    if db is None:
        raise RuntimeError("Сначала настрой локальную базу приложения")
    return instance, db


def app_set_confirmation_deadline(giveaway_id, hours, actor_id):
    instance, db = _app_database()
    actor_id = int(actor_id)
    if instance is not None and actor_id not in instance.config.admin_ids:
        raise PermissionError("Недостаточно прав")
    hours = int(hours)
    if not 1 <= hours <= 720 or not db.set_confirmation_hours(int(giveaway_id), hours):
        raise ValueError("Проверь ID розыгрыша и срок от 1 до 720 часов")
    db.log(actor_id, "winner_deadline_changed_android", f"{int(giveaway_id)}:{hours}")
    return f"Срок подтверждения установлен: {hours} ч."


def app_giveaway_reserves_json(giveaway_id):
    _, db = _app_database()
    return json.dumps([dict(row) for row in db.backup_winner_rows(int(giveaway_id))], ensure_ascii=False)


def app_giveaway_claims_json(giveaway_id):
    _, db = _app_database()
    return json.dumps([dict(row) for row in db.claims_for_giveaway(int(giveaway_id))], ensure_ascii=False)


def app_appeals_json():
    _, db = _app_database()
    return json.dumps([dict(row) for row in db.list_appeals("open", 50)], ensure_ascii=False)


def app_resolve_appeal(appeal_id, actor_id, resolution, rejected=False):
    instance, db = _app_database()
    actor_id = int(actor_id)
    if instance is not None and actor_id not in instance.config.admin_ids:
        raise PermissionError("Недостаточно прав")
    row = db.resolve_appeal(int(appeal_id), actor_id, str(resolution), bool(rejected))
    if row is None:
        raise ValueError("Открытое обращение не найдено")
    if instance is not None:
        try:
            instance.bot.send_message(row["telegram_id"],
                f"📨 По обращению №{row['id']} принято решение: "
                f"{'отклонено' if row['status']=='rejected' else 'рассмотрено'}. "
                f"Комментарий: {row['resolution']}")
        except Exception:
            pass
    return f"Обращение №{appeal_id} закрыто."


def app_promote_backup_winner(giveaway_id, actor_id):
    instance, db = _app_database()
    if instance is None:
        raise RuntimeError("Для назначения резервного победителя запусти бота")
    actor_id = int(actor_id)
    if actor_id not in instance.config.admin_ids:
        raise PermissionError("Недостаточно прав")
    winner, status = db.promote_backup_winner(int(giveaway_id), actor_id)
    if status == "no_expired_claim":
        raise ValueError("Срок подтверждения ещё не истёк либо победитель подтвердил выигрыш")
    if status == "no_reserve":
        raise ValueError("Резервных кандидатов больше нет")
    giveaway = db.get_giveaway_by_id(int(giveaway_id))
    organizer_id = int(giveaway["organizer_id"] or instance.config.developer_id)
    organizer_username = giveaway["organizer_username"]
    contact = f"https://t.me/{organizer_username}" if organizer_username else f"tg://user?id={organizer_id}"
    try:
        instance.bot.send_message(winner["telegram_id"],
            f"🎉 Ты выбран(а) следующим победителем розыгрыша «{giveaway['title']}». "
            f"Свяжись с организатором: {contact}. Команда подтверждения: /confirm {giveaway_id}")
    except Exception as exc:
        db.log(actor_id, "backup_winner_delivery_error", f"{giveaway_id}:{type(exc).__name__}")
    return f"Резервный кандидат назначен победителем: Telegram ID {winner['telegram_id']}."


def app_schedule_close(giveaway_id, year, day_month, clock):
    """Schedule an automatic close from four explicit fields in Moscow time."""
    with _lock:
        instance = _instance
    if instance is None:
        raise RuntimeError("Сначала запусти Telegram-бота")
    try:
        year_text = str(year).strip()
        day_month_text = str(day_month).strip()
        clock_text = str(clock).strip()
        if not (year_text.isdigit() and len(year_text) == 4):
            raise ValueError("Год должен содержать четыре цифры")
        local_dt = datetime.strptime(
            f"{day_month_text}.{year_text} {clock_text}", "%d.%m.%Y %H:%M"
        ).replace(tzinfo=timezone(timedelta(hours=3)))
    except ValueError as exc:
        raise ValueError("Проверь поля: год — 2026, число и месяц — 20.12, время — 19:30") from exc
    if local_dt.astimezone(timezone.utc) <= datetime.now(timezone.utc):
        raise ValueError("Время закрытия должно быть в будущем")
    utc_value = local_dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    giveaway_id = int(giveaway_id)
    if not instance.db.set_scheduled_close(giveaway_id, utc_value):
        raise ValueError("Открытый розыгрыш не найден или уже закрыт")
    instance.db.log(instance.config.developer_id, "schedule_close_android", f"{giveaway_id}:{utc_value}")
    instance.queue_schedule_announcement(giveaway_id, utc_value)
    return f"Автозакрытие розыгрыша #{giveaway_id} назначено на {day_month_text}.{year_text} {clock_text} по Москве"


def app_close_giveaway(giveaway_id):
    with _lock:
        instance = _instance
        database_path = _database_path
    db = instance.db if instance is not None else (Database(database_path) if database_path else None)
    if db is None:
        raise RuntimeError("Не настроена локальная база")
    giveaway = db.get_giveaway_by_id(int(giveaway_id))
    if giveaway is None or giveaway["status"] != "open":
        raise ValueError("Этот розыгрыш не найден или набор уже закрыт")
    if not db.close_giveaway(int(giveaway_id)):
        raise RuntimeError("Не удалось закрыть набор")
    actor = instance.config.developer_id if instance is not None else 0
    db.log(actor, "close_giveaway_android", str(giveaway_id))
    info = db.snapshot_info(int(giveaway_id)) or {}
    digest = str(info.get("participant_snapshot_hash") or "")
    return f"Набор закрыт. Участники зафиксированы: {db.participant_count(int(giveaway_id))}. SHA-256: {digest[:16]}"



def _app_moderate_username(username, banned, channel=""):
    with _lock:
        instance = _instance
    if instance is None:
        raise RuntimeError("Сначала запусти Telegram-бота")
    normalized = str(username or "").strip().lstrip("@").casefold()
    if not normalized or any(ch.isspace() for ch in normalized):
        raise ValueError("Укажи username, например @example")
    target = instance.db.find_user_by_username(normalized)
    if target is None:
        raise ValueError("Пользователь не найден. Он должен хотя бы один раз открыть бота через /start. Telegram не позволяет найти произвольный ID только по username.")
    telegram_id = int(target["telegram_id"])
    if telegram_id in instance.config.admin_ids:
        raise ValueError("Нельзя заблокировать одного из администраторов")
    instance.db.set_user_banned(telegram_id, banned)
    instance.db.log(instance.config.developer_id,
                    "user_ban_android" if banned else "user_unban_android",
                    f"{telegram_id}@{normalized}")
    channels = [str(channel).strip()] if str(channel or "").strip() else list(instance.config.public_channel_ids)
    results = []
    for chat_ref in dict.fromkeys(channels):
        try:
            chat = instance.bot.get_chat(chat_ref)
            if banned:
                instance.bot.ban_chat_member(chat.id, telegram_id)
                results.append(f"Канал {getattr(chat, 'title', chat_ref)}: бан применён")
            else:
                instance.bot.unban_chat_member(chat.id, telegram_id, only_if_banned=True)
                results.append(f"Канал {getattr(chat, 'title', chat_ref)}: разбан выполнен")
        except Exception as exc:
            results.append(f"Канал {chat_ref}: ошибка — {str(exc)[:180]}")
    state = "заблокирован" if banned else "разблокирован"
    text = f"@{normalized} ({telegram_id}) {state} в боте."
    if results:
        text += "\n" + "\n".join(results)
    elif not channels:
        text += "\nКаналы не настроены; выполнено только действие в боте."
    return text


def app_ban_user(username, channel=""):
    return _app_moderate_username(username, True, channel)


def app_unban_user(username, channel=""):
    return _app_moderate_username(username, False, channel)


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
