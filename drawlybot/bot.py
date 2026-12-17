import csv
import io
import threading
import time
import telebot
from telebot import types
from .config import Config
from .db import Database
from .draw import choose_winners

class DrawlyBot:
    def __init__(self, config: Config):
        self.config = config
        self.db = Database(config.database_path)
        self.bot = telebot.TeleBot(config.bot_token, parse_mode="HTML")
        self._register_handlers()

    def is_admin(self, user_id):
        return user_id in self.config.admin_ids

    def contact_url(self):
        name = self.config.client_username
        return f"https://t.me/{name}" if name else None

    def _register_handlers(self):
        @self.bot.message_handler(commands=["start"])
        def start(message):
            parts = message.text.split(maxsplit=1)
            if len(parts) == 2 and parts[1].startswith("g_"):
                token = parts[1][2:]
                giveaway = self.db.get_giveaway_by_token(token)
                if not giveaway:
                    self.bot.reply_to(message, "Эта ссылка недействительна.")
                    return
                number, status = self.db.join(
                    giveaway["id"], message.from_user.id,
                    message.from_user.username,
                    message.from_user.full_name or str(message.from_user.id))
                if status == "closed":
                    self.bot.reply_to(message, "Регистрация в этом розыгрыше уже закрыта.")
                elif status == "existing":
                    self.bot.reply_to(message, f"Ты уже участвуешь! Твой номер: <b>№{number}</b>.")
                else:
                    self.bot.reply_to(message,
                        f"🎉 Регистрация успешна!\nТвой номер: <b>№{number}</b>.")
                return
            self.bot.reply_to(message,
                "🎁 Добро пожаловать в DrawlyBot!\nПерейди по ссылке конкретного розыгрыша, чтобы принять участие.")

        @self.bot.message_handler(commands=["panel"])
        def panel(message):
            if not self.is_admin(message.from_user.id):
                return
            kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
            kb.row("➕ Создать розыгрыш", "📋 Статистика")
            kb.row("🔒 Закрыть последний", "🏆 Подвести итоги")
            kb.row("📢 Рассылка", "📄 Экспорт участников")
            self.bot.send_message(message.chat.id, "Панель управления DrawlyBot", reply_markup=kb)

        @self.bot.message_handler(commands=["new"])
        def new_giveaway(message):
            if not self.is_admin(message.from_user.id):
                return
            msg = self.bot.reply_to(message, "Отправь название нового розыгрыша.")
            self.bot.register_next_step_handler(msg, self._create_from_title)

        @self.bot.message_handler(commands=["stats"])
        def stats(message):
            if not self.is_admin(message.from_user.id):
                return
            s = self.db.stats()
            self.bot.reply_to(message,
                f"👥 Участников: {s['users']}\n🎟 Регистраций: {s['entries']}\n"
                f"🎁 Розыгрышей: {s['giveaways']}\n🟢 Открытых: {s['open']}")

        @self.bot.message_handler(func=lambda m: m.text == "➕ Создать розыгрыш")
        def create_button(message):
            if self.is_admin(message.from_user.id):
                msg = self.bot.reply_to(message, "Напиши название розыгрыша.")
                self.bot.register_next_step_handler(msg, self._create_from_title)

        @self.bot.message_handler(func=lambda m: m.text == "📋 Статистика")
        def stats_button(message):
            if self.is_admin(message.from_user.id):
                s = self.db.stats()
                self.bot.send_message(message.chat.id,
                    f"👥 Участников: {s['users']}\n🎟 Регистраций: {s['entries']}\n"
                    f"🎁 Розыгрышей: {s['giveaways']}\n🟢 Открытых: {s['open']}")

        @self.bot.message_handler(func=lambda m: m.text == "🔒 Закрыть последний")
        def close_button(message):
            if self.is_admin(message.from_user.id):
                self._close_latest(message)

        @self.bot.message_handler(func=lambda m: m.text == "🏆 Подвести итоги")
        def draw_button(message):
            if self.is_admin(message.from_user.id):
                self._draw_latest(message)

    def _create_from_title(self, message):
        if not self.is_admin(message.from_user.id) or not message.text:
            return
        giveaway_id, token = self.db.create_giveaway(message.text.strip())
        self.db.log(message.from_user.id, "create_giveaway", str(giveaway_id))
        link = f"https://t.me/{self.bot.get_me().username}?start=g_{token}"
        self.bot.send_message(message.chat.id,
            f"✅ Розыгрыш создан!\nСсылка: {link}\nID: {giveaway_id}")

    def _latest_open(self):
        with self.db.connect() as con:
            return con.execute("SELECT * FROM giveaways WHERE status='open' ORDER BY id DESC LIMIT 1").fetchone()

    def _close_latest(self, message):
        giveaway = self._latest_open()
        if not giveaway:
            self.bot.send_message(message.chat.id, "Нет открытых розыгрышей.")
            return
        self.db.set_status(giveaway["id"], "closed")
        self.db.log(message.from_user.id, "close_giveaway", str(giveaway["id"]))
        count = self.db.participant_count(giveaway["id"])
        self.bot.send_message(message.chat.id,
            f"🔒 Набор закрыт. Участников: {count}. Через {self.config.draw_delay_seconds // 60} минут можно подвести итоги.")

    def _draw_latest(self, message):
        with self.db.connect() as con:
            giveaway = con.execute("SELECT * FROM giveaways WHERE status='closed' ORDER BY id DESC LIMIT 1").fetchone()
        if not giveaway:
            self.bot.send_message(message.chat.id, "Сначала закрой набор участников.")
            return
        self.db.set_status(giveaway["id"], "drawing")
        self.db.log(message.from_user.id, "draw_started", str(giveaway["id"]))
        self.bot.send_message(message.chat.id, "⏳ Итоги будут опубликованы через пять минут.")
        threading.Thread(target=self._complete_draw,
                         args=(giveaway["id"], giveaway["winner_count"], message.chat.id),
                         daemon=True).start()

    def _complete_draw(self, giveaway_id, winner_count, admin_chat_id):
        time.sleep(self.config.draw_delay_seconds)
        participants = self.db.participants(giveaway_id)
        if not participants:
            self.db.set_status(giveaway_id, "finished")
            self.bot.send_message(admin_chat_id, "В розыгрыше нет участников.")
            return
        winners = choose_winners(participants, min(winner_count, len(participants)))
        rows = self.db.finish_with_winners(giveaway_id, [p["id"] for p in winners])
        text = "🏆 <b>Итоги розыгрыша!</b>\n" + "\n".join(
            f"Победитель №{r['place']}: участник <b>№{r['entry_number']}</b>"
            for r in rows)
        self.bot.send_message(admin_chat_id, text)
        for admin_id in self.config.admin_ids:
            if admin_id != admin_chat_id:
                self.bot.send_message(admin_id, text)
        contact = self.contact_url()
        for r in rows:
            msg = "🎉 Поздравляем! Ты выиграл(а) в розыгрыше! "
            msg += f"Напиши организатору: {contact}" if contact else "Свяжись с организатором."
            try:
                self.bot.send_message(r["telegram_id"], msg)
            except Exception:
                pass

    def run(self):
        self.bot.infinity_polling(skip_pending=True, timeout=30, long_polling_timeout=30)
