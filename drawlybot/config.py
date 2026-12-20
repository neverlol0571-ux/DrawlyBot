import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()

@dataclass(frozen=True)
class Config:
    bot_token: str
    developer_id: int
    client_id: int
    client_username: str
    database_path: str
    draw_delay_seconds: int
    public_results_chat_id: str = ""
    public_channel_ids: tuple = ()
    developer_username: str = ""

    @classmethod
    def from_env(cls):
        token = os.getenv("BOT_TOKEN", "").strip()
        developer_id = int(os.getenv("DEVELOPER_TELEGRAM_ID", "0"))
        client_id = int(os.getenv("CLIENT_TELEGRAM_ID", "0"))
        if not token:
            raise ValueError("Не задан BOT_TOKEN в .env")
        if developer_id <= 0 or client_id <= 0 or developer_id == client_id:
            raise ValueError("Укажите два разных корректных Telegram ID администраторов")
        return cls(token, developer_id, client_id,
                   os.getenv("CLIENT_USERNAME", "").lstrip("@"),
                   os.getenv("DATABASE_PATH", "drawlybot.sqlite3"),
                   max(0, int(os.getenv("DRAW_DELAY_SECONDS", "300"))),
                   os.getenv("PUBLIC_RESULTS_CHAT_ID", "").strip(),
                   tuple(dict.fromkeys(value.strip() for value in os.getenv("PUBLIC_CHANNEL_IDS", "").split(",") if value.strip())),
                   os.getenv("DEVELOPER_USERNAME", "").lstrip("@"))

    @property
    def admin_ids(self):
        return {self.developer_id, self.client_id}
