"""Android entrypoint for the embedded Chaquopy runtime."""
import json
import threading
from .bot import DrawlyBot
from .config import Config
from .db import Database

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
