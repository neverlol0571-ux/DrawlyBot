import csv
import html
import json
import io
import threading
import time
from datetime import datetime, timezone, timedelta

import telebot
from telebot import types
from .config import Config
from .db import Database
from .draw import choose_winners


class DrawlyBot:
    def __init__(self, config: Config):
        self.config = config
        self.db = Database(config.database_path)
        # Clean legacy admin entries from unfinished giveaways as well.
        self.db.remove_admin_participants(config.admin_ids)
        self._stop_event = threading.Event()
        self._broadcast_waiting = {}
        self.bot = telebot.TeleBot(config.bot_token, parse_mode="HTML")
        self._register_handlers()

    def is_admin(self, user_id):
        return user_id in self.config.admin_ids

    def contact_url(self, user_id=None):
        """Return the selected admin's own public Telegram URL, never a global client URL."""
        if user_id == self.config.developer_id:
            name = self.config.developer_username
        elif user_id == self.config.client_id:
            name = self.config.client_username
        else:
            name = ""
        if name:
            return f"https://t.me/{name.lstrip('@')}"
        if user_id in self.config.admin_ids:
            return f"tg://user?id={int(user_id)}"
        return None

    def _admin_only(self, message):
        if not self.is_admin(message.from_user.id):
            self.bot.reply_to(message, "Эта команда доступна только администраторам.")
            return False
        return True

    @staticmethod
    def _is_permanent_delivery_error(exc):
        description = str(exc).lower()
        return any(marker in description for marker in (
            "bot was blocked by the user", "user is deactivated",
            "chat not found", "peer_id_invalid"
        ))

    @staticmethod
    def _retry_after_seconds(exc):
        payload = getattr(exc, "result_json", None) or {}
        parameters = payload.get("parameters", {}) if isinstance(payload, dict) else {}
        try:
            return max(0, min(3600, int(parameters.get("retry_after", 0))))
        except (TypeError, ValueError):
            return 0

    def _panel_keyboard(self):
        kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
        kb.row("➕ Создать розыгрыш", "📚 Мои розыгрыши")
        kb.row("📋 Статистика", "🔒 Закрыть набор")
        kb.row("🏆 Подвести итоги")
        kb.row("📢 Рассылка", "📄 Экспорт участников")
        kb.row("⏰ Автозакрытие по МСК", "⚖️ Апелляции")
        return kb

    @staticmethod
    def _telegram_link_kind(ref, known_type=None):
        """Return a presentation label for a Telegram destination; never infer membership."""
        from urllib.parse import urlparse
        raw = str(ref or "").strip()
        parsed = urlparse(raw if "://" in raw else "https://t.me/" + raw.lstrip("@/"))
        host = (parsed.netloc or "").lower().split(":")[0]
        path = parsed.path.strip("/")
        if host not in ("t.me", "telegram.me", "www.t.me", "www.telegram.me"):
            return "link", "🔗 Открыть ссылку"
        username = path.split("/", 1)[0].lstrip("@")
        if username.lower().endswith("bot") or known_type == "bot":
            return "bot", "🤖 Запустить бота"
        if known_type in ("group", "supergroup"):
            return "group", "👥 Открыть группу"
        if known_type == "channel":
            return "channel", "📣 Подписаться на канал"
        return "chat", "🔗 Открыть Telegram"

    def _admin_giveaway_overview(self, chat_id, giveaway):
        """Render a compact admin overview; destinations are shown as labeled buttons."""
        import json
        from urllib.parse import urlparse

        giveaway_id = int(giveaway["id"])
        total = len(self.db.participants(giveaway_id))
        mode = int(giveaway["participation_mode"] or 1)
        try:
            required = json.loads(giveaway["required_channels_json"] or "[]")
        except (TypeError, ValueError):
            required = []
        try:
            requirements = json.loads(giveaway["requirements_json"] or "{}")
        except (TypeError, ValueError):
            requirements = {}
        if not isinstance(requirements, dict):
            requirements = {}
        referral_chats = requirements.get("referral_chats", [])
        referral_bots = requirements.get("referral_bots", [])
        status_names = {
            "open": "🟢 Открыт",
            "closed": "🔒 Закрыт",
            "drawing": "⏳ Обработка",
            "finished": "🏁 Завершён",
        }
        title = html.escape(str(giveaway["title"] or "Без названия"))
        lines = [
            "╭━━━ <b>КАРТОЧКА</b> ━━━╮",
            f"🏷 <b>{title}</b>",
            f"🆔 ID: <code>#{giveaway_id}</code>",
            f"📌 {status_names.get(giveaway['status'], html.escape(str(giveaway['status'])))}",
            f"👥 Всего записей: <b>{total}</b>",
        ]
        if giveaway["description"]:
            lines += ["", "📝 <b>Описание</b>", html.escape(str(giveaway["description"]))]
        keyboard = types.InlineKeyboardMarkup(row_width=1)

        def add_destination(ref, fallback_label, expected_kind=None):
            raw = str(ref or "").strip()
            if not raw:
                return
            url = raw
            known_type = expected_kind
            try:
                chat = self.bot.get_chat(raw)
                username = getattr(chat, "username", None)
                invite = getattr(chat, "invite_link", None)
                known_type = getattr(chat, "type", None) or known_type
                if username:
                    url = "https://t.me/" + username
                elif invite:
                    url = invite
            except Exception:
                if raw.startswith("@"):
                    url = "https://t.me/" + raw[1:]
            if not url.startswith(("https://t.me/", "http://t.me/", "tg://")):
                return
            _, label = self._telegram_link_kind(url, known_type)
            if expected_kind == "bot":
                label = "🤖 Запустить бота"
            elif expected_kind == "channel" and known_type == "channel":
                label = "📣 Подписаться на канал"
            elif expected_kind == "group" and known_type in ("group", "supergroup"):
                label = "👥 Открыть группу"
            keyboard.add(types.InlineKeyboardButton(text=label if fallback_label is None else fallback_label, url=url))

        if mode == 2:
            lines += ["", "✅ <b>Условия</b>", "ℹ️ Ссылки собраны в кнопки ниже."]
            if required:
                lines += ["", "📌 <b>Обязательные сообщества</b>"]
                for ref in required:
                    add_destination(ref, None, "channel")
            if referral_chats or referral_bots:
                lines += ["", "🤝 <b>Партнёрские ссылки</b>"]
                for ref in referral_chats:
                    add_destination(ref, None, "group")
                for ref in referral_bots:
                    add_destination(ref, None, "bot")
        else:
            lines += ["", "✨ <b>Дополнительные ссылки не указаны.</b>"]
        lines += ["", "🛡 <i>Режим просмотра администратора.</i>", "╰━━━━━━━━━━━━━━━━━━━━╯"]
        self.bot.send_message(
            chat_id,
            "\\n".join(lines),
            reply_markup=keyboard if keyboard.keyboard else None,
            disable_web_page_preview=True,
        )

    def _register_handlers(self):
        @self.bot.callback_query_handler(func=lambda call: (call.data or "").startswith("refdone:"))
        def confirm_referral_chats(call):
            try:
                giveaway_id = int((call.data or "").split(":", 1)[1])
                giveaway = self.db.get_giveaway_by_id(giveaway_id)
                user = call.from_user
                if not giveaway or giveaway["status"] != "open":
                    self.bot.answer_callback_query(call.id, "Приём заявок уже закрыт.", show_alert=True)
                    return
                if self.is_admin(user.id):
                    self.bot.answer_callback_query(call.id, "Администраторы не участвуют.", show_alert=True)
                    return
                required = json.loads(giveaway["required_channels_json"] or "[]")
                for channel in required:
                    try:
                        member = self.bot.get_chat_member(channel, user.id)
                        if member.status not in ("creator", "administrator", "member") and not (member.status == "restricted" and getattr(member, "is_member", False)):
                            self.bot.answer_callback_query(call.id, "Сначала подпишись на все спонсорские каналы.", show_alert=True)
                            return
                    except Exception:
                        self.bot.answer_callback_query(call.id, "Не удалось проверить спонсорскую подписку. Попробуй позже.", show_alert=True)
                        return
                number, status = self.db.join(
                    giveaway_id, user.id, user.username, user.full_name or str(user.id),
                    excluded_telegram_ids=self.config.admin_ids
                )
                if status == "joined":
                    self.bot.send_message(call.message.chat.id, f"🎉 Готово! Ты зарегистрирован(а) под номером <b>#{number}</b>.")
                elif status == "existing":
                    self.bot.send_message(call.message.chat.id, f"ℹ️ Ты уже участвуешь под номером <b>#{number}</b>.")
                elif status == "closed":
                    self.bot.send_message(call.message.chat.id, "🔒 Приём заявок уже закрыт.")
                self.bot.answer_callback_query(call.id, "Подтверждение принято.")
            except Exception:
                self.bot.answer_callback_query(call.id, "Не удалось подтвердить участие. Открой ссылку розыгрыша ещё раз.", show_alert=True)

        @self.bot.message_handler(commands=["start"])
        def start(message):
            user = message.from_user
            self.db.remember_user(user.id, user.username, user.full_name or str(user.id))
            if self.db.is_user_banned(user.id):
                self.bot.reply_to(message, "🚫 Доступ к этому боту ограничен администрацией.")
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) == 2 and parts[1].startswith("g_"):
                giveaway = self.db.get_giveaway_by_token(parts[1][2:])
                if not giveaway:
                    self.bot.reply_to(message, "Эта ссылка недействительна.")
                    return
                if self.is_admin(user.id):
                    self._admin_giveaway_overview(message.chat.id, giveaway)
                    return
                if int(giveaway["participation_mode"] or 1) == 2:
                    import json
                    try:
                        requirements = json.loads(giveaway["requirements_json"] or "{}")
                    except (TypeError, ValueError):
                        requirements = {}
                    referral_chats = requirements.get("referral_chats", []) if isinstance(requirements, dict) else []
                    referral_bots = requirements.get("referral_bots", []) if isinstance(requirements, dict) else []
                    if referral_chats:
                        referral_kb = types.InlineKeyboardMarkup(row_width=1)
                        for index, link in enumerate(referral_chats, 1):
                            referral_kb.add(types.InlineKeyboardButton(text=f"📣 Открыть чат/канал {index}", url=link))
                        self.bot.send_message(message.chat.id,
                            "🤝 <b>Реферальные каналы и группы</b>\\nПерейди по ссылкам, выполни условия организатора, затем нажми кнопку подтверждения. Подписку в этих чатах бот не проверяет.",
                            reply_markup=referral_kb, disable_web_page_preview=True)
                    if referral_bots:
                        bot_kb = types.InlineKeyboardMarkup(row_width=1)
                        for index, link in enumerate(referral_bots, 1):
                            bot_kb.add(types.InlineKeyboardButton(text=f"🤖 Открыть реферального бота {index}", url=link))
                        self.bot.send_message(message.chat.id,
                            "🤖 <b>Реферальные боты</b>\\nОткрой нужные боты по ссылкам ниже:",
                            reply_markup=bot_kb, disable_web_page_preview=True)
                    try:
                        required = json.loads(giveaway["required_channels_json"] or "[]")
                    except (TypeError, ValueError):
                        required = []
                    missing = []
                    for channel in required:
                        try:
                            membership = self.bot.get_chat_member(channel, user.id)
                            if membership.status not in ("creator", "administrator", "member") and not (membership.status == "restricted" and getattr(membership, "is_member", False)):
                                missing.append(channel)
                        except Exception:
                            missing.append(channel)
                    if missing:
                        links = "\\n".join(f"• {html.escape(str(item))}" for item in required)
                        self.bot.reply_to(message, "Чтобы участвовать, вступи во все каналы и группы спонсоров, затем снова перейди по ссылке розыгрыша.\\n\\n" + links, disable_web_page_preview=True)
                        return
                    if referral_chats:
                        confirm_kb = types.InlineKeyboardMarkup()
                        confirm_kb.add(types.InlineKeyboardButton(
                            text="✅ Я выполнил(а) условия",
                            callback_data=f"refdone:{int(giveaway['id'])}"
                        ))
                        self.bot.send_message(message.chat.id,
                            "Когда выполнишь условия в реферальных чатах и каналах, нажми подтверждение ниже.",
                            reply_markup=confirm_kb)
                        return
                number, status = self.db.join(
                    giveaway["id"], user.id, user.username,
                    user.full_name or str(user.id), excluded_telegram_ids=self.config.admin_ids
                )
                if status == "admin_forbidden":
                    self.bot.reply_to(message, "🛡 Администраторам запрещено участвовать в розыгрышах.")
                elif status == "closed":
                    self.bot.reply_to(message, "Регистрация в этом розыгрыше уже закрыта.")
                elif status == "existing":
                    self.bot.reply_to(
                        message,
                        f"Ты уже участвуешь в розыгрыше <b>{html.escape(giveaway['title'])}</b>! "
                        f"Твой номер: <b>№{number}</b>.\\n"
                        f"Если возникнет спорный вопрос: /appeal {giveaway['id']} причина."
                    )
                else:
                    intro = f"🎉 Регистрация в розыгрыше <b>{html.escape(giveaway['title'])}</b> успешна!\n"
                    if giveaway["description"]:
                        intro += f"\n{html.escape(giveaway['description'])}\n"
                    intro += f"\nТвой номер: <b>№{number}</b>.\n"
                    intro += f"Если возникнет спорный вопрос: /appeal {giveaway['id']} причина."
                    self.bot.reply_to(message, intro)
                return
            if self.is_admin(user.id):
                role = "разработчик" if user.id == self.config.developer_id else "заказчик"
                self.bot.send_message(
                    message.chat.id,
                    f"🛠 <b>Панель администратора DrawlyBot</b>\n"
                    f"Роль: <b>{role}</b>\n"
                    "Выбери действие в меню ниже.",
                    reply_markup=self._panel_keyboard(),
                )
            else:
                self.bot.send_message(
                    message.chat.id,
                    "🎁 Добро пожаловать в DrawlyBot!\n"
                    "Перейди по ссылке конкретного розыгрыша, чтобы принять участие.\n\n"
                    f"Твой Telegram ID: <code>{user.id}</code>\n"
                    "Если ты администратор, но не видишь панель, проверь этот ID в настройках приложения."
                )

        @self.bot.message_handler(commands=["panel"])
        def panel(message):
            if self._admin_only(message):
                self.bot.send_message(message.chat.id, "Панель управления DrawlyBot", reply_markup=self._panel_keyboard())

        @self.bot.message_handler(commands=["new"])
        def new_giveaway(message):
            if self._admin_only(message):
                prompt = self.bot.reply_to(message, "Шаг 1/3. Отправь название нового розыгрыша. Для отмены — /cancel.")
                self.bot.register_next_step_handler(prompt, self._create_from_title)

        @self.bot.message_handler(commands=["cancel"])
        def cancel_command(message):
            if self._admin_only(message):
                self.bot.clear_step_handler_by_chat_id(message.chat.id)
                self._broadcast_waiting.pop(message.from_user.id, None)
                self.bot.reply_to(message, "Текущий сценарий отменён.")

        @self.bot.message_handler(commands=["list"])
        def list_giveaways(message):
            if self._admin_only(message):
                self._send_giveaway_list(message.chat.id)

        @self.bot.message_handler(commands=["stats"])
        def stats(message):
            if self._admin_only(message):
                self._send_stats(message.chat.id)

        @self.bot.message_handler(func=lambda message: (message.text or "").strip() == "⏰ Автозакрытие по МСК")
        def schedule_menu(message):
            if not self._admin_only(message):
                return
            prompt = self.bot.reply_to(
                message,
                "⏰ <b>Настройка автозакрытия</b>\n\n"
                "Шаг 1 из 4 — отправь <b>ID розыгрыша</b> отдельным сообщением.\n"
                "Например: <code>12</code>",
            )
            self.bot.register_next_step_handler(prompt, self._schedule_read_id)

        @self.bot.message_handler(commands=["schedule"])
        def schedule_close_command(message):
            if not self._admin_only(message):
                return
            prompt = self.bot.reply_to(
                message,
                "⏰ <b>Настройка автозакрытия</b>\n\n"
                "Шаг 1 из 4 — отправь <b>ID розыгрыша</b> отдельным сообщением.\n"
                "Например: <code>12</code>",
            )
            self.bot.register_next_step_handler(prompt, self._schedule_read_id)

        @self.bot.message_handler(commands=["unschedule"])
        def unschedule_close_command(message):
            if not self._admin_only(message):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) != 2 or not parts[1].isdigit():
                self.bot.reply_to(message, "Формат: /unschedule ID")
                return
            giveaway_id = int(parts[1])
            cancelled = self.db.cancel_scheduled_close(giveaway_id)
            if cancelled:
                self.db.log(message.from_user.id, "unschedule_close", str(giveaway_id))
            self.bot.reply_to(
                message,
                "Автозакрытие отменено. Неотправленные объявления о старом времени удалены."
                if cancelled else "Активное расписание для этого открытого розыгрыша не найдено."
            )

        @self.bot.message_handler(commands=["close"])
        def close_command(message):
            if not self._admin_only(message):
                return
            giveaway_id = self._parse_giveaway_id(message)
            if giveaway_id is False:
                return
            self._close_latest(message, giveaway_id)

        @self.bot.message_handler(commands=["draw"])
        def draw_command(message):
            if not self._admin_only(message):
                return
            giveaway_id = self._parse_giveaway_id(message)
            if giveaway_id is False:
                return
            self._draw_latest(message, giveaway_id)

        @self.bot.message_handler(commands=["export"])
        def export_command(message):
            if not self._admin_only(message):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) == 1:
                self._export_latest(message.chat.id)
                return
            try:
                giveaway_id = int(parts[1])
                if giveaway_id <= 0:
                    raise ValueError
            except ValueError:
                self.bot.reply_to(message, "Укажи положительный ID розыгрыша: /export 12")
                return
            self._export_latest(message.chat.id, giveaway_id)

        @self.bot.message_handler(commands=["broadcast"])
        def broadcast_command(message):
            if self._admin_only(message):
                self._begin_broadcast(message)

        @self.bot.message_handler(commands=["send"])
        def send_broadcast_command(message):
            if self._admin_only(message):
                self._finish_broadcast(message)

        @self.bot.message_handler(commands=["ban"])
        def ban_user_command(message):
            if self._admin_only(message):
                self._moderate_username(message, banned=True)

        @self.bot.message_handler(commands=["unban"])
        def unban_user_command(message):
            if self._admin_only(message):
                self._moderate_username(message, banned=False)


        @self.bot.message_handler(commands=["appeal"])
        def participant_appeal(message):
            parts = (message.text or "").split(maxsplit=2)
            if len(parts) < 3 or not parts[1].isdigit():
                self.bot.reply_to(message, "Формат: /appeal ID розыгрыша причина обращения")
                return
            try:
                appeal_id, status = self.db.add_appeal(int(parts[1]), message.from_user.id, parts[2])
            except ValueError as exc:
                self.bot.reply_to(message, str(exc))
                return
            if status == "not_participant":
                self.bot.reply_to(message, "Обращение доступно участникам указанного розыгрыша.")
            elif status == "already_open":
                self.bot.reply_to(message, f"У тебя уже есть открытое обращение №{appeal_id} по этому розыгрышу.")
            else:
                self.bot.reply_to(message, f"✅ Обращение №{appeal_id} принято. Администратор рассмотрит его.")
                giveaway = self.db.get_giveaway_by_id(int(parts[1]))
                if giveaway:
                    organizer_id = int(giveaway["organizer_id"] or self.config.developer_id)
                    try:
                        self.bot.send_message(organizer_id,
                            f"⚖️ Новое обращение №{appeal_id} по розыгрышу #{parts[1]}: "
                            f"{html.escape(parts[2][:500])}\nКоманда для просмотра: /appeals")
                    except Exception:
                        pass
                self.db.log(message.from_user.id, "appeal_created", f"{appeal_id}:{parts[1]}")

        @self.bot.message_handler(commands=["confirm"])
        def confirm_winner(message):
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) != 2 or not parts[1].isdigit():
                self.bot.reply_to(message, "Формат: /confirm ID розыгрыша")
                return
            if self.db.confirm_winner(int(parts[1]), message.from_user.id):
                self.bot.reply_to(message, "🎉 Подтверждение получено! Организатор уведомлён.")
                giveaway = self.db.get_giveaway_by_id(int(parts[1]))
                if giveaway:
                    organizer_id = int(giveaway["organizer_id"] or self.config.developer_id)
                    try:
                        self.bot.send_message(organizer_id,
                            f"✅ Победитель подтвердил получение выигрыша в розыгрыше #{parts[1]} "
                            f"«{html.escape(giveaway['title'])}».")
                    except Exception:
                        pass
            else:
                self.bot.reply_to(message, "Не удалось подтвердить выигрыш: проверь ID, статус победителя и срок подтверждения.")

        @self.bot.message_handler(commands=["appeals"])
        def appeals_command(message):
            if self._admin_only(message):
                self._send_appeals(message.chat.id)

        @self.bot.message_handler(commands=["resolve", "reject"])
        def resolve_appeal_command(message):
            if not self._admin_only(message):
                return
            parts = (message.text or "").split(maxsplit=2)
            if len(parts) < 3 or not parts[1].isdigit():
                self.bot.reply_to(message, "Формат: /resolve ID комментарий или /reject ID причина")
                return
            try:
                row = self.db.resolve_appeal(int(parts[1]), message.from_user.id, parts[2],
                                             rejected=(parts[0].split("@")[0] == "/reject"))
            except ValueError as exc:
                self.bot.reply_to(message, str(exc))
                return
            if not row:
                self.bot.reply_to(message, "Открытое обращение с таким ID не найдено.")
                return
            try:
                self.bot.send_message(row["telegram_id"],
                    f"📨 По твоему обращению №{row['id']} принято решение: "
                    f"{'отклонено' if row['status']=='rejected' else 'рассмотрено'}.\n"
                    f"Комментарий: {html.escape(row['resolution'])}")
            except Exception:
                pass
            self.bot.reply_to(message, f"✅ Обращение №{row['id']} закрыто.")
            self.db.log(message.from_user.id, "appeal_resolved", str(row["id"]))

        @self.bot.message_handler(commands=["reserves"])
        def reserves_command(message):
            if not self._admin_only(message):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) != 2 or not parts[1].isdigit():
                self.bot.reply_to(message, "Формат: /reserves ID")
                return
            rows = self.db.backup_winner_rows(int(parts[1]))
            if not rows:
                self.bot.reply_to(message, "Резервных победителей нет.")
                return
            lines = [f"🧩 <b>Резервные победители розыгрыша #{parts[1]}</b>"]
            for row in rows:
                label = "@" + html.escape(row["username"]) if row["username"] else html.escape(row["display_name"])
                lines.append(f"{row['reserve_place']}. {label} · №{row['entry_number']} · {row['status']}")
            self.bot.reply_to(message, "\n".join(lines))

        @self.bot.message_handler(commands=["claims"])
        def claims_command(message):
            if not self._admin_only(message):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) != 2 or not parts[1].isdigit():
                self.bot.reply_to(message, "Формат: /claims ID")
                return
            rows = self.db.claims_for_giveaway(int(parts[1]))
            if not rows:
                self.bot.reply_to(message, "Записей о подтверждении пока нет.")
                return
            lines = [f"⏰ <b>Подтверждения выигрышей · #{parts[1]}</b>"]
            for row in rows:
                label = "@" + html.escape(row["username"]) if row["username"] else html.escape(row["display_name"])
                lines.append(f"{row['place'] or '—'}. {label} · {row['status']} · срок: {row['deadline_at']}")
            self.bot.reply_to(message, "\n".join(lines))

        @self.bot.message_handler(commands=["deadline"])
        def deadline_command(message):
            if not self._admin_only(message):
                return
            parts = (message.text or "").split()
            if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
                self.bot.reply_to(message, "Формат: /deadline ID часы (от 1 до 720)")
                return
            hours = int(parts[2])
            if not 1 <= hours <= 720 or not self.db.set_confirmation_hours(int(parts[1]), hours):
                self.bot.reply_to(message, "Не удалось изменить срок. Проверь ID и укажи от 1 до 720 часов.")
                return
            self.db.log(message.from_user.id, "winner_deadline_changed", f"{parts[1]}:{hours}")
            self.bot.reply_to(message, f"⏰ Срок подтверждения для розыгрыша #{parts[1]} установлен: {hours} ч.")

        @self.bot.message_handler(commands=["nextwinner"])
        def next_winner_command(message):
            if not self._admin_only(message):
                return
            parts = (message.text or "").split(maxsplit=1)
            if len(parts) != 2 or not parts[1].isdigit():
                self.bot.reply_to(message, "Формат: /nextwinner ID")
                return
            winner, status = self.db.promote_backup_winner(int(parts[1]), message.from_user.id)
            if status == "no_expired_claim":
                self.bot.reply_to(message, "Срок подтверждения текущего победителя ещё не истёк либо он уже подтвердил выигрыш.")
                return
            if status == "no_reserve":
                self.bot.reply_to(message, "Резервных кандидатов больше нет.")
                return
            giveaway = self.db.get_giveaway_by_id(int(parts[1]))
            organizer_id = int(giveaway["organizer_id"] or self.config.developer_id)
            label = "@" + winner["username"] if winner["username"] else winner["display_name"]
            organizer_username = giveaway["organizer_username"]
            contact = f"https://t.me/{organizer_username}" if organizer_username else f"tg://user?id={organizer_id}"
            try:
                self.bot.send_message(winner["telegram_id"],
                    f"🎉 Ты выбран(а) следующим победителем розыгрыша «{html.escape(giveaway['title'])}»!\n"
                    f"Свяжись с организатором: {contact}\n"
                    f"Подтверди получение командой /confirm {parts[1]}")
            except Exception:
                pass
            self.bot.reply_to(message, f"✅ Резервный кандидат назначен победителем: {html.escape(str(label))}, место {winner['place']}.")
            self.db.log(message.from_user.id, "backup_winner_notified", f"{parts[1]}:{winner['telegram_id']}")

        @self.bot.message_handler(commands=["id"])
        def show_telegram_id(message):
            self.bot.reply_to(message, f"Твой Telegram ID: <code>{message.from_user.id}</code>")

        @self.bot.message_handler(func=lambda m: m.text == "➕ Создать розыгрыш")
        def create_button(message):
            if self._admin_only(message):
                prompt = self.bot.reply_to(message, "Шаг 1/3. Напиши название розыгрыша. Для отмены — /cancel.")
                self.bot.register_next_step_handler(prompt, self._create_from_title)

        @self.bot.message_handler(func=lambda m: m.text == "📚 Мои розыгрыши")
        def list_button(message):
            if self._admin_only(message):
                self._send_giveaway_list(message.chat.id)

        @self.bot.message_handler(func=lambda m: m.text == "📋 Статистика")
        def stats_button(message):
            if self._admin_only(message):
                self._send_stats(message.chat.id)

        @self.bot.message_handler(func=lambda m: m.text == "🔒 Закрыть набор")
        def close_button(message):
            if self._admin_only(message):
                self._close_latest(message)

        @self.bot.message_handler(func=lambda m: m.text == "🏆 Подвести итоги")
        def draw_button(message):
            if self._admin_only(message):
                self._draw_latest(message)

        @self.bot.message_handler(func=lambda m: m.text == "📢 Рассылка")
        def broadcast_button(message):
            if self._admin_only(message):
                self._begin_broadcast(message)

        @self.bot.message_handler(
            content_types=["text", "photo", "video", "document", "audio", "voice", "animation", "video_note"],
            func=lambda m: m.from_user.id in self._broadcast_waiting and not ((m.text or "").startswith("/"))
        )
        def collect_broadcast_item(message):
            self._collect_broadcast_item(message)

        @self.bot.message_handler(func=lambda m: m.text == "⚖️ Апелляции")
        def appeals_button(message):
            if self._admin_only(message):
                self._send_appeals(message.chat.id)

        @self.bot.message_handler(func=lambda m: m.text == "📄 Экспорт участников")
        def export_button(message):
            if self._admin_only(message):
                self._export_latest(message.chat.id)


    def _send_appeals(self, chat_id):
        rows = self.db.list_appeals("open", 30)
        if not rows:
            self.bot.send_message(chat_id, "✅ Открытых обращений нет.")
            return
        lines = ["⚖️ <b>Открытые обращения</b>"]
        for row in rows:
            user = "@" + html.escape(row["username"]) if row["username"] else str(row["telegram_id"])
            lines.append(
                f"\n<b>#{row['id']} · розыгрыш #{row['giveaway_id']}</b> · {user}\n"
                f"{html.escape(row['reason'][:500])}\n"
                f"Ответ: /resolve {row['id']} текст или /reject {row['id']} причина"
            )
        self.bot.send_message(chat_id, "\n".join(lines))

    def _moderate_username(self, message, banned):
        parts = (message.text or "").split()
        action = "бан" if banned else "разбан"
        if len(parts) < 2 or not parts[1].startswith("@"):
            self.bot.reply_to(
                message,
                f"Формат: /{'ban' if banned else 'unban'} @username [@channel]\n"
                "Пользователь должен хотя бы один раз запустить бота, чтобы его можно было найти по username.",
            )
            return
        username = parts[1].lstrip("@").casefold()
        target = self.db.find_user_by_username(username)
        if not target:
            self.bot.reply_to(
                message,
                f"Не нашёл @{html.escape(username)} в базе бота. Telegram не позволяет боту получить ID любого человека только по username. Попроси пользователя открыть бота командой /start.",
            )
            return
        if int(target["telegram_id"]) in self.config.admin_ids:
            self.bot.reply_to(message, "Нельзя заблокировать одного из двух администраторов.")
            return
        self.db.set_user_banned(target["telegram_id"], banned)
        self.db.log(message.from_user.id, "user_ban" if banned else "user_unban",
                    f"{target['telegram_id']}@{username}")
        channels = parts[2:] if len(parts) > 2 else list(self.config.public_channel_ids)
        if isinstance(channels, str):
            channels = [channels]
        channel_results = []
        for channel in dict.fromkeys(str(item).strip() for item in channels if str(item).strip()):
            try:
                chat = self.bot.get_chat(channel)
                if banned:
                    self.bot.ban_chat_member(chat.id, target["telegram_id"])
                    channel_results.append(f"✅ {html.escape(str(getattr(chat, 'title', channel)))}: заблокирован")
                else:
                    self.bot.unban_chat_member(chat.id, target["telegram_id"], only_if_banned=True)
                    channel_results.append(f"✅ {html.escape(str(getattr(chat, 'title', channel)))}: разблокирован")
            except Exception as exc:
                channel_results.append(f"⚠️ {html.escape(channel)}: {html.escape(str(exc)[:180])}")
        summary = "заблокирован" if banned else "разблокирован"
        text = f"Пользователь @{html.escape(username)} ({target['telegram_id']}) {summary} в боте."
        if channel_results:
            text += "\n\n<b>Каналы:</b>\n" + "\n".join(channel_results)
        elif not channels:
            text += "\nКаналы не настроены. Для бана в канале укажи @channel или добавь канал в настройки приложения."
        self.bot.reply_to(message, text)

    def _parse_giveaway_id(self, message):
        parts = (message.text or "").split(maxsplit=1)
        if len(parts) == 1:
            return None
        try:
            giveaway_id = int(parts[1])
            if giveaway_id <= 0:
                raise ValueError
            return giveaway_id
        except ValueError:
            self.bot.reply_to(message, "Укажи положительный ID розыгрыша, например: /draw 12")
            return False

    def _send_giveaway_list(self, chat_id):
        rows = self.db.list_giveaways(10)
        if not rows:
            self.bot.send_message(chat_id, "Пока нет созданных розыгрышей.")
            return
        labels = {
            "open": "🟢 набор открыт",
            "closed": "🔒 набор закрыт",
            "drawing": "⏳ подведение итогов",
            "finished": "🏁 завершён",
        }
        lines = ["📚 <b>Последние розыгрыши</b>"]
        for row in rows:
            lines.append(
                f"\n<b>#{row['id']} · {html.escape(row['title'])}</b>\n"
                f"{labels.get(row['status'], row['status'])} · "
                f"участников: {row['participant_count']} · победителей: {row['winner_count']}"
            )
        self.bot.send_message(chat_id, "\n".join(lines))

    def _send_stats(self, chat_id):
        s = self.db.stats()
        self.bot.send_message(chat_id,
            f"👥 Уникальных пользователей: {s['users']}\n"
            f"🎟 Регистраций во всех розыгрышах: {s['entries']}\n"
            f"🎁 Всего розыгрышей: {s['giveaways']}\n"
            f"🟢 Открытых розыгрышей: {s['open']}\n"
            f"📅 Запускали бота за 7 дней: {s['active']}")

    def _create_from_title(self, message):
        if not self.is_admin(message.from_user.id):
            return
        title = (message.text or "").strip()
        if title.lower() == "/cancel":
            self.bot.reply_to(message, "Создание розыгрыша отменено.")
            return
        if not title or title.startswith("/") or len(title) > 120:
            self.bot.reply_to(message, "Название должно содержать от 1 до 120 символов. Создание отменено.")
            return
        prompt = self.bot.reply_to(
            message,
            "Шаг 2/3. Сколько победителей выбрать? От 1 до 100."
        )
        self.bot.register_next_step_handler(prompt, self._create_from_winner_count, title)

    def _create_from_winner_count(self, message, title):
        if not self.is_admin(message.from_user.id):
            return
        value = (message.text or "").strip()
        if value.lower() == "/cancel":
            self.bot.reply_to(message, "Создание розыгрыша отменено.")
            return
        try:
            winner_count = int(value)
            if not 1 <= winner_count <= 100:
                raise ValueError
        except ValueError:
            self.bot.reply_to(message, "Нужно указать целое число от 1 до 100. Создание отменено.")
            return
        prompt = self.bot.reply_to(
            message,
            "Шаг 3/3. Отправь описание розыгрыша или /skip, чтобы пропустить. Для отмены — /cancel."
        )
        self.bot.register_next_step_handler(prompt, self._create_from_description, title, winner_count)

    def _create_from_description(self, message, title, winner_count):
        if not self.is_admin(message.from_user.id):
            return
        description = (message.text or "").strip()
        if description.lower() == "/cancel":
            self.bot.reply_to(message, "Создание розыгрыша отменено.")
            return
        if description.lower() == "/skip":
            description = ""
        elif description.startswith("/") or len(description) > 1000:
            self.bot.reply_to(message, "Описание должно быть обычным текстом до 1000 символов. Используй /skip или начни заново через /new.")
            return
        kb = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
        kb.row("🎟 Без условий", "📣 С условиями")
        prompt = self.bot.send_message(message.chat.id, "🎯 <b>Как будут участвовать?</b>\n\n🎟 <b>Без условий</b> — открыть ссылку и зарегистрироваться.\n📣 <b>С условиями</b> — реферальные ссылки и требования спонсоров.\n\nВыбери вариант кнопкой ниже. Для отмены — /cancel.", reply_markup=kb)
        self.bot.register_next_step_handler(prompt, self._create_from_mode, title, winner_count, description)

    def _create_from_mode(self, message, title, winner_count, description):
        if not self.is_admin(message.from_user.id): return
        value = (message.text or "").strip()
        if value == "/cancel":
            self.bot.reply_to(message, "Создание отменено.")
            return
        if value in ("🎟 Без условий", "1"):
            self._prompt_create_schedule(message, title, winner_count, description, 1, [], {})
            return
        if value not in ("📣 С условиями", "2"):
            kb = types.ReplyKeyboardMarkup(resize_keyboard=True, one_time_keyboard=True)
            kb.row("🎟 Без условий", "📣 С условиями")
            prompt = self.bot.reply_to(message, "Выбери один из вариантов кнопкой.", reply_markup=kb)
            self.bot.register_next_step_handler(prompt, self._create_from_mode, title, winner_count, description)
            return
        prompt = self.bot.send_message(message.chat.id, "1️⃣ <b>Реферальные Telegram-каналы и группы</b>\nОтправь ссылки через запятую. Если нет — /skip.", reply_markup=types.ReplyKeyboardRemove())
        self.bot.register_next_step_handler(prompt, self._create_referral_chats, title, winner_count, description)

    @staticmethod
    def _parse_public_chat_links(raw):
        values = [x.strip() for x in raw.replace("\\n", ",").split(",") if x.strip()]
        out = []
        for value in values:
            if value.startswith("t.me/"): value = "https://" + value
            if not value.startswith(("https://t.me/", "http://t.me/")) or "?" in value:
                raise ValueError("Нужны публичные ссылки https://t.me/... на каналы или группы")
            out.append(value)
        return list(dict.fromkeys(out))

    def _create_referral_chats(self, message, title, winner_count, description):
        if not self.is_admin(message.from_user.id): return
        raw = (message.text or "").strip()
        if raw == "/cancel": self.bot.reply_to(message, "Создание отменено."); return
        try:
            referrals = [] if raw == "/skip" else self._parse_public_chat_links(raw)
            if len(referrals) > 20: raise ValueError("Максимум 20 реферальных ссылок")
        except ValueError as exc:
            prompt = self.bot.reply_to(message, str(exc) + ". Отправь ссылки снова или /skip.")
            self.bot.register_next_step_handler(prompt, self._create_referral_chats, title, winner_count, description)
            return
        prompt = self.bot.send_message(message.chat.id, "2️⃣ <b>Каналы и группы спонсоров</b>\nОтправь ссылки через запятую. Бот должен быть администратором каждого чата, чтобы проверять участников. Если спонсоров нет — /skip.")
        self.bot.register_next_step_handler(prompt, self._create_sponsor_chats, title, winner_count, description, referrals)

    def _create_sponsor_chats(self, message, title, winner_count, description, referrals):
        if not self.is_admin(message.from_user.id): return
        raw = (message.text or "").strip()
        if raw == "/cancel": self.bot.reply_to(message, "Создание отменено."); return
        try:
            sponsors = [] if raw == "/skip" else self._parse_public_chat_links(raw)
            if len(sponsors) > 10: raise ValueError("Максимум 10 чатов спонсоров")
        except ValueError as exc:
            prompt = self.bot.reply_to(message, str(exc) + ". Отправь ссылки снова или /skip.")
            self.bot.register_next_step_handler(prompt, self._create_sponsor_chats, title, winner_count, description, referrals)
            return
        bad = []
        checked_sponsors = []
        for link in sponsors:
            try:
                chat = self.bot.get_chat(link)
                member = self.bot.get_chat_member(chat.id, self.bot.get_me().id)
                if member.status not in ("administrator", "creator"):
                    bad.append(link)
                else:
                    # Store a Bot API chat identifier for reliable member checks later.
                    checked_sponsors.append(str(chat.id))
            except Exception:
                bad.append(link)
        if bad:
            prompt = self.bot.send_message(message.chat.id, "⚠️ Добавь бота администратором в эти чаты и отправь ссылки снова:\\n" + "\\n".join(bad) + "\\nИли /skip, чтобы не добавлять спонсоров.")
            self.bot.register_next_step_handler(prompt, self._create_sponsor_chats, title, winner_count, description, referrals)
            return
        prompt = self.bot.send_message(message.chat.id, "3️⃣ <b>Реферальные ссылки на ботов</b>\\nОтправь ссылки через запятую. Нужен формат https://t.me/botname?start=код. Если нет — /skip.")
        self.bot.register_next_step_handler(prompt, self._create_referral_bots, title, winner_count, description, referrals, checked_sponsors)

    def _create_referral_bots(self, message, title, winner_count, description, referrals, sponsors):
        if not self.is_admin(message.from_user.id): return
        raw = (message.text or "").strip()
        if raw == "/cancel": self.bot.reply_to(message, "Создание отменено."); return
        bots = [] if raw == "/skip" else [x.strip() for x in raw.split(",") if x.strip()]
        if len(bots) > 20 or any(not x.startswith("https://t.me/") or "?start=" not in x for x in bots):
            prompt = self.bot.reply_to(message, "Проверь ссылки: https://t.me/botname?start=код, через запятую. Или /skip.")
            self.bot.register_next_step_handler(prompt, self._create_referral_bots, title, winner_count, description, referrals, sponsors)
            return
        requirements = {"referral_chats": referrals, "sponsor_chats": sponsors, "referral_bots": bots}
        self._prompt_create_schedule(message, title, winner_count, description, 2, sponsors, requirements)
    def configured_channels(self):
        return tuple(dict.fromkeys(
            list(getattr(self.config, "public_channel_ids", ()) or ())
            + ([self.config.public_results_chat_id] if self.config.public_results_chat_id else [])
        ))

    def queue_open_announcement(self, giveaway_id, title, description, winner_count, link):
        channels = self.configured_channels()
        if not channels:
            return 0
        message = (
            "🎉 <b>ОТКРЫТ НОВЫЙ РОЗЫГРЫШ!</b>\n"
            f"🎁 <b>{html.escape(title)}</b>\n\n"
            f"🏆 Победителей: <b>{int(winner_count)}</b>\n"
            f"📝 Описание: {html.escape(description) if description else '—'}\n"
            "🕒 Закрытие по Москве: <i>время будет объявлено отдельно</i>\n\n"
            f"👇 <a href=\"{html.escape(link, quote=True)}\">УЧАСТВОВАТЬ</a>"
        )
        queued = 0
        for channel in channels:
            queued += int(self.db.enqueue_channel_message(
                giveaway_id, channel, "opened", message
            ))
        return queued

    def queue_schedule_announcement(self, giveaway_id, utc_value):
        giveaway = self.db.get_giveaway_by_id(int(giveaway_id))
        if not giveaway:
            return 0
        try:
            local_dt = datetime.strptime(utc_value, "%Y-%m-%d %H:%M:%S").replace(
                tzinfo=timezone.utc
            ).astimezone(timezone(timedelta(hours=3)))
            local_text = local_dt.strftime("%d.%m.%Y в %H:%M")
            remaining_seconds = max(0, int((local_dt - datetime.now(timezone(timedelta(hours=3)))).total_seconds()))
            days, remainder = divmod(remaining_seconds, 86400)
            hours, remainder = divmod(remainder, 3600)
            minutes = (remainder + 59) // 60
            if days:
                remaining_text = f"{days} дн. {hours} ч. {minutes} мин."
            elif hours:
                remaining_text = f"{hours} ч. {minutes} мин."
            else:
                remaining_text = f"{minutes} мин."
        except (ValueError, TypeError):
            local_text = str(utc_value)
            remaining_text = "время рассчитывается"
        message = (
            "🕒 <b>ВРЕМЯ ЗАКРЫТИЯ РОЗЫГРЫША НАЗНАЧЕНО</b>\n"
            f"🎁 <b>{html.escape(giveaway['title'])}</b>\n"
            f"🏆 Победителей: <b>{giveaway['winner_count']}</b>\n"
            f"📝 Описание: {html.escape(giveaway['description']) if giveaway['description'] else '—'}\n"
            f"⏰ Закрытие набора по Москве: <b>{local_text}</b>\n"
            f"⌛ До закрытия осталось: <b>{remaining_text}</b>\n"
            "📣 Напоминания будут опубликованы автоматически."
        )
        event_key = "schedule_" + str(utc_value).replace(":", "").replace(" ", "_")
        queued = 0
        for channel in self.configured_channels():
            queued += int(self.db.enqueue_channel_message(
                giveaway_id, channel, event_key, message
            ))
        return queued

    def _schedule_read_id(self, message):
        if not self._admin_only(message):
            return
        try:
            giveaway_id = int((message.text or "").strip())
            if giveaway_id <= 0:
                raise ValueError
        except ValueError:
            prompt = self.bot.reply_to(message, "❌ Нужен положительный ID, например <code>12</code>. Попробуй ещё раз.")
            self.bot.register_next_step_handler(prompt, self._schedule_read_id)
            return
        prompt = self.bot.reply_to(
            message,
            "Шаг 2 из 4 — отправь <b>год закрытия</b> четырьмя цифрами.\nНапример: <code>2026</code>",
        )
        self.bot.register_next_step_handler(prompt, self._schedule_read_year, giveaway_id)

    def _schedule_read_year(self, message, giveaway_id):
        if not self._admin_only(message):
            return
        year = (message.text or "").strip()
        if not (year.isdigit() and len(year) == 4):
            prompt = self.bot.reply_to(message, "❌ Введи год четырьмя цифрами, например <code>2026</code>.")
            self.bot.register_next_step_handler(prompt, self._schedule_read_year, giveaway_id)
            return
        prompt = self.bot.reply_to(
            message,
            "Шаг 3 из 4 — отправь <b>число и месяц</b> в формате <code>ДД.ММ</code>.\nНапример: <code>20.12</code>",
        )
        self.bot.register_next_step_handler(prompt, self._schedule_read_day_month, giveaway_id, int(year))

    def _schedule_read_day_month(self, message, giveaway_id, year):
        if not self._admin_only(message):
            return
        day_month = (message.text or "").strip()
        try:
            datetime.strptime(f"{day_month}.{year}", "%d.%m.%Y")
        except ValueError:
            prompt = self.bot.reply_to(message, "❌ Формат должен быть ДД.ММ, например <code>20.12</code>.")
            self.bot.register_next_step_handler(prompt, self._schedule_read_day_month, giveaway_id, year)
            return
        prompt = self.bot.reply_to(
            message,
            "Шаг 4 из 4 — отправь <b>время по Москве</b> в формате <code>ЧЧ:ММ</code>.\nНапример: <code>19:30</code>",
        )
        self.bot.register_next_step_handler(prompt, self._schedule_finish, giveaway_id, year, day_month)

    def _schedule_finish(self, message, giveaway_id, year, day_month):
        if not self._admin_only(message):
            return
        clock = (message.text or "").strip()
        try:
            local_dt = datetime.strptime(f"{day_month}.{year} {clock}", "%d.%m.%Y %H:%M").replace(
                tzinfo=timezone(timedelta(hours=3))
            )
            if local_dt.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                raise ValueError("deadline must be in the future")
            utc_value = local_dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        except (ValueError, TypeError):
            prompt = self.bot.reply_to(message, "❌ Введи время как <code>ЧЧ:ММ</code>, например <code>19:30</code>. Оно должно быть в будущем.")
            self.bot.register_next_step_handler(prompt, self._schedule_finish, giveaway_id, year, day_month)
            return
        if not self.db.set_scheduled_close(giveaway_id, utc_value):
            self.bot.reply_to(message, "❌ Розыгрыш не найден или уже закрыт.")
            return
        self.db.log(message.from_user.id, "schedule_close_panel", f"{giveaway_id}:{utc_value}")
        self.queue_schedule_announcement(giveaway_id, utc_value)
        self.bot.reply_to(
            message,
            f"✅ Автозакрытие розыгрыша <b>#{giveaway_id}</b> назначено на "
            f"<b>{day_month}.{year} {clock}</b> по Москве.",
        )

    def _prompt_create_schedule(self, message, title, winner_count, description, participation_mode, required_channels, requirements):
        prompt = self.bot.send_message(
            message.chat.id,
            "⏰ <b>Автоматическое закрытие набора</b>\\n"
            "Укажи дату и время по Москве в формате <code>ДД.ММ.ГГГГ ЧЧ:ММ</code>.\\n"
            "Например: <code>25.12.2027 19:30</code>.\\n"
            "Если автозакрытие не нужно — отправь /skip. Для отмены — /cancel."
        )
        self.bot.register_next_step_handler(
            prompt, self._create_schedule_finish, title, winner_count, description,
            participation_mode, required_channels, requirements
        )

    def _create_schedule_finish(self, message, title, winner_count, description, participation_mode, required_channels, requirements):
        if not self.is_admin(message.from_user.id):
            return
        raw = (message.text or "").strip()
        if raw.lower() == "/cancel":
            self.bot.reply_to(message, "Создание розыгрыша отменено.")
            return
        utc_value = None
        if raw.lower() != "/skip":
            try:
                local_dt = datetime.strptime(raw, "%d.%m.%Y %H:%M").replace(
                    tzinfo=timezone(timedelta(hours=3))
                )
                if local_dt.astimezone(timezone.utc) <= datetime.now(timezone.utc):
                    raise ValueError
                utc_value = local_dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
            except ValueError:
                prompt = self.bot.reply_to(
                    message,
                    "❗ Формат не распознан или время уже прошло. Введи ДД.ММ.ГГГГ ЧЧ:ММ по Москве либо /skip."
                )
                self.bot.register_next_step_handler(
                    prompt, self._create_schedule_finish, title, winner_count, description,
                    participation_mode, required_channels, requirements
                )
                return
        self._finish_create_giveaway(
            message, title, winner_count, description, participation_mode,
            required_channels, requirements, scheduled_close_utc=utc_value
        )

    def _finish_create_giveaway(self, message, title, winner_count, description, participation_mode=1, required_channels=None, requirements=None, scheduled_close_utc=None):
        giveaway_id, token = self.db.create_giveaway(
            title, description=description, winner_count=winner_count,
            participation_mode=participation_mode, required_channels=required_channels or [],
            organizer_id=message.from_user.id, organizer_username=message.from_user.username,
            requirements=requirements or {},
        )
        if scheduled_close_utc:
            if not self.db.set_scheduled_close(giveaway_id, scheduled_close_utc):
                raise ValueError("Не удалось назначить автоматическое закрытие.")
            self.queue_schedule_announcement(giveaway_id, scheduled_close_utc)
        self.db.log(message.from_user.id, "create_giveaway", str(giveaway_id))
        link = f"https://t.me/{self.bot.get_me().username}?start=g_{token}"
        self.queue_open_announcement(giveaway_id, title, description, winner_count, link)
        details = f"Победителей: <b>{winner_count}</b>\\nРежим: <b>{'без условий' if participation_mode == 1 else 'реферальные ссылки + спонсоры'}</b>"
        if description:
            details += f"\nОписание: {html.escape(description)}"
        self.bot.send_message(
            message.chat.id,
            f"✅ Розыгрыш создан!\nНазвание: <b>{html.escape(title)}</b>\n"
            f"{details}\nСсылка: {link}\nID: <code>{giveaway_id}</code>"
        )

    def _close_latest(self, message, giveaway_id=None):
        giveaway = self.db.latest(["open"]) if giveaway_id is None else self.db.get_giveaway_by_id(giveaway_id)
        if not giveaway or giveaway["status"] != "open":
            self.bot.send_message(message.chat.id, "Нет открытого розыгрыша с таким ID." if giveaway_id is not None
                                  else "Нет открытых розыгрышей.")
            return
        if not self.db.close_giveaway(giveaway["id"]):
            self.bot.send_message(message.chat.id, "Не удалось закрыть розыгрыш: статус уже изменился.")
            return
        self.db.log(message.from_user.id, "close_giveaway", str(giveaway["id"]))
        count = self.db.participant_count(giveaway["id"])
        snapshot = self.db.snapshot_info(giveaway["id"]) or {}
        fingerprint = str(snapshot.get("participant_snapshot_hash") or "")[:16]
        self.bot.send_message(message.chat.id,
            f"🔒 Набор закрыт: <b>{html.escape(giveaway['title'])}</b>\n"
            f"Участников зафиксировано: <b>{count}</b>.\n"
            f"Хеш снимка: <code>{fingerprint or 'недоступен'}</code>.\n"
            "Состав участников больше не изменится. Теперь можно нажать «Подвести итоги».")

    def _draw_latest(self, message, giveaway_id=None):
        giveaway = self.db.latest(["closed"]) if giveaway_id is None else self.db.get_giveaway_by_id(giveaway_id)
        if not giveaway or giveaway["status"] != "closed":
            self.bot.send_message(message.chat.id, "Нет закрытого розыгрыша с таким ID." if giveaway_id is not None
                                  else "Нет закрытого розыгрыша для подведения итогов. Сначала закрой набор.")
            return
        if not self.db.claim_draw(giveaway["id"], self.config.draw_delay_seconds):
            self.bot.send_message(message.chat.id, "Этот розыгрыш уже обрабатывается.")
            return
        self.db.log(message.from_user.id, "draw_started", str(giveaway["id"]))
        self.bot.send_message(message.chat.id,
            f"⏳ Розыгрыш «{html.escape(giveaway['title'])}» закрыт. Итоги будут опубликованы через "
            f"{self.config.draw_delay_seconds // 60} мин.")
        self.db.log(message.from_user.id, "draw_scheduled", str(giveaway["id"]))

    def _complete_draw(self, giveaway):
        giveaway_id = giveaway["id"]
        winner_count = giveaway["winner_count"]
        try:
            participants = self.db.participants(giveaway_id)
            if not participants:
                self.db.finish_empty(giveaway_id)
                self.db.log(0, "draw_finished_empty", str(giveaway_id))
                organizer_id = int(giveaway["organizer_id"] or self.config.developer_id)
                try:
                    self.bot.send_message(organizer_id, "В розыгрыше нет участников. Розыгрыш завершён без победителя.")
                except Exception:
                    pass
                return
            selected_count = min(winner_count, len(participants))
            total_count = min(len(participants), selected_count + 5)
            drawn = choose_winners(participants, total_count)
            selected = drawn[:selected_count]
            reserve = drawn[selected_count:]
            winner_lines = []
            for place, participant in enumerate(selected, 1):
                display = participant["username"]
                if display:
                    label = "@" + html.escape(display.lstrip("@"))
                else:
                    label = html.escape(participant["display_name"])
                winner_lines.append(
                    f"🏅 <b>{place} место</b> — <a href=\"tg://user?id={participant['telegram_id']}\">{label}</a> "
                    f"· билет <b>№{participant['entry_number']}</b>"
                )
            announcement = (
                f"🏆 <b>ИТОГИ РОЗЫГРЫША</b>\n"
                f"🎁 <b>{html.escape(giveaway['title'])}</b>\n"
                f"🆔 ID розыгрыша: <b>#{giveaway_id}</b>\n\n"
                + "\n".join(winner_lines)
                + f"\n\n👥 Участников: <b>{len(participants)}</b>"
            )
            public_channels = tuple(dict.fromkeys(
                list(getattr(self.config, "public_channel_ids", ()) or ())
                + ([self.config.public_results_chat_id] if self.config.public_results_chat_id else [])
            ))
            organizer_id = int(giveaway["organizer_id"] or self.config.developer_id)
            organizer_username = giveaway["organizer_username"]
            contact = f"https://t.me/{organizer_username}" if organizer_username else f"tg://user?id={organizer_id}"
            personal = "🎉 Поздравляем! Ты победил(а) в розыгрыше! "
            personal += f"Свяжись с организатором: {contact}\n"
            personal += f"Подтверди получение в течение {int(giveaway['confirmation_hours'] or 48)} ч. командой /confirm {giveaway_id}."
            rows = self.db.finish_with_winners(
                giveaway_id, [p["id"] for p in selected],
                public_chat_ids=public_channels,
                public_message=announcement if public_channels else None,
                winner_message=personal,
                reserve_ids=[p["id"] for p in reserve],
                confirmation_hours=int(giveaway["confirmation_hours"] or 48),
            )
            admin_notice = announcement
            admin_notice += f"\n\n⏰ Победителям нужно подтвердить выигрыш в течение {int(giveaway['confirmation_hours'] or 48)} ч. Команда: /confirm {giveaway_id}."
            if reserve:
                reserve_lines = []
                for index, person in enumerate(reserve, 1):
                    label = "@" + html.escape(person["username"]) if person["username"] else html.escape(person["display_name"])
                    reserve_lines.append(f"{index}. {label} · билет №{person['entry_number']}")
                admin_notice += "\n\n🧩 <b>Резерв:</b>\n" + "\n".join(reserve_lines)
                admin_notice += f"\nПри истечении срока можно назначить следующего: /nextwinner {giveaway_id}"
            if not public_channels:
                admin_notice += "\n\n⚠️ Каналы итогов не настроены. Добавь ID каналов в приложении."
            try:
                self.bot.send_message(organizer_id, admin_notice)
            except Exception:
                pass
            # Personal winner messages are persisted atomically with the result.
            # The scheduler delivers them and retries temporary failures after restarts.
        except Exception as exc:
            error = type(exc).__name__ + ": " + str(exc)
            self.db.log(0, "draw_error", str(giveaway_id) + ": " + error)
            try:
                self.db.schedule_draw_retry(giveaway_id, error)
            except Exception as retry_exc:
                self.db.log(0, "draw_retry_error", str(giveaway_id) + ": " + type(retry_exc).__name__)
            organizer_id = int(giveaway["organizer_id"] or self.config.developer_id)
            try:
                self.bot.send_message(organizer_id, "Не удалось завершить жеребьёвку. Событие записано в журнал; проверь базу и логи.")
            except Exception:
                pass

    def _export_latest(self, chat_id, giveaway_id=None):
        if giveaway_id is None:
            giveaway = self.db.latest(["open", "closed", "drawing", "finished"])
        else:
            giveaway = self.db.get_giveaway_by_id(giveaway_id)
        if not giveaway:
            self.bot.send_message(chat_id, "Розыгрыш с таким ID не найден." if giveaway_id is not None
                                  else "Пока нет розыгрышей для экспорта.")
            return
        rows = self.db.participants(giveaway["id"])
        stream = io.StringIO()
        writer = csv.writer(stream)
        writer.writerow(["Номер", "Telegram ID", "Username", "Имя", "Дата регистрации"])
        for row in rows:
            writer.writerow([row["entry_number"], row["telegram_id"], row["username"] or "",
                             row["display_name"], row["joined_at"]])
        data = io.BytesIO(stream.getvalue().encode("utf-8-sig"))
        data.name = f"drawlybot_giveaway_{giveaway['id']}_participants.csv"
        self.bot.send_document(chat_id, data,
            caption=f"Экспорт: {html.escape(giveaway['title'])}. Участников: {len(rows)}")

    def _begin_broadcast(self, message):
        self._broadcast_waiting[message.from_user.id] = []
        self.bot.send_message(
            message.chat.id,
            "📢 <b>Создание рассылки</b>\n"
            "Отправь текст, файл или альбом (до 10 элементов). "
            "Подпись к файлу тоже поддерживается.\n"
            "Когда закончишь, отправь /send. Для отмены — /cancel."
        )

    def _collect_broadcast_item(self, message):
        items = self._broadcast_waiting.get(message.from_user.id)
        if items is None:
            return
        if len(items) >= 10:
            self.bot.reply_to(message, "Лимит — 10 сообщений/файлов. Отправь /send или /cancel.")
            return
        items.append((message.chat.id, message.message_id))
        self.bot.reply_to(message, f"Добавлено: {len(items)}/10. Можно отправить ещё или /send.")

    def _finish_broadcast(self, message):
        items = self._broadcast_waiting.pop(message.from_user.id, None)
        if not items:
            self.bot.reply_to(message, "Рассылка пустая или уже завершена. Отправь /broadcast.")
            return
        targets = self.db.broadcast_targets()
        sent, failed = 0, 0
        self.bot.reply_to(message, f"Начинаю рассылку: {len(items)} элементов для {len(targets)} пользователей.")
        for target in targets:
            try:
                for source_chat, source_message in items:
                    self.bot.copy_message(target["telegram_id"], source_chat, source_message)
                    time.sleep(0.04)
                sent += 1
            except Exception as exc:
                failed += 1
                if self._is_permanent_delivery_error(exc):
                    self.db.set_user_blocked(target["telegram_id"])
                else:
                    self.db.log(0, "broadcast_delivery_error",
                                f"{target['telegram_id']}:{type(exc).__name__}")
        self.db.log(message.from_user.id, "broadcast_completed",
                    f"sent={sent};failed={failed};items={len(items)}")
        self.bot.send_message(message.chat.id,
            f"✅ Рассылка завершена. Доставлено: {sent}; ошибок: {failed}.")

    def _broadcast_message(self, message):
        if not self.is_admin(message.from_user.id):
            return
        body = (message.text or "").strip()
        if body.lower() == "/cancel":
            self.bot.reply_to(message, "Рассылка отменена.")
            return
        if not body or body.startswith("/"):
            self.bot.reply_to(message, "Рассылка отменена: нужен обычный текст.")
            return
        if len(body) > 4000:
            self.bot.reply_to(message, "Текст слишком длинный. Максимум — 4000 символов.")
            return
        targets = self.db.broadcast_targets()
        sent, failed = 0, 0
        self.bot.reply_to(message, f"Начинаю рассылку для {len(targets)} пользователей.")
        for target in targets:
            delivered = False
            for attempt in range(2):
                try:
                    self.bot.send_message(target["telegram_id"], html.escape(body))
                    sent += 1
                    delivered = True
                    break
                except Exception as exc:
                    retry_after = self._retry_after_seconds(exc)
                    if retry_after and attempt == 0:
                        time.sleep(retry_after + 0.25)
                        continue
                    failed += 1
                    if self._is_permanent_delivery_error(exc):
                        self.db.set_user_blocked(target["telegram_id"])
                    else:
                        self.db.log(0, "broadcast_delivery_error",
                                    f"{target['telegram_id']}:{type(exc).__name__}")
                    break
            time.sleep(0.05 if delivered else 0.1)
        self.bot.send_message(message.chat.id, f"Рассылка завершена. Отправлено: {sent}; ошибок: {failed}.")

    def _publish_pending_announcements(self):
        for item in self.db.pending_channel_messages():
            try:
                self.bot.send_message(item["chat_id"], item["message"])
            except Exception as exc:
                delay = self._retry_after_seconds(exc) or min(3600, 2 ** min(item["attempts"] + 1, 11))
                self.db.retry_channel_message(
                    item["id"], type(exc).__name__ + ": " + str(exc), delay
                )
                self.db.log(0, "channel_message_retry",
                            f"{item['giveaway_id']}:{item['event_key']}:{type(exc).__name__}")
            else:
                self.db.mark_channel_message_sent(item["id"])
                self.db.log(0, "channel_message_sent",
                            f"{item['giveaway_id']}:{item['event_key']}")
        for item in self.db.pending_channel_announcements():
            try:
                self.bot.send_message(item["chat_id"], item["message"])
            except Exception as exc:
                error = type(exc).__name__ + ": " + str(exc)
                retry_after = self._retry_after_seconds(exc)
                self.db.retry_channel_announcement(item["id"], error, delay_seconds=retry_after or None)
                self.db.log(0, "channel_announcement_retry",
                            f"{item['giveaway_id']}:{item['chat_id']}:{type(exc).__name__}")
            else:
                self.db.mark_channel_announcement_sent(item["id"])
                self.db.log(0, "channel_announcement_sent",
                            f"{item['giveaway_id']}:{item['chat_id']}")
        for item in self.db.pending_public_announcements():
            try:
                self.bot.send_message(item["chat_id"], item["message"])
            except Exception as exc:
                error = type(exc).__name__ + ": " + str(exc)
                self.db.retry_public_announcement(item["id"], error)
                self.db.log(0, "public_announcement_retry",
                            f"{item['giveaway_id']}:{type(exc).__name__}")
            else:
                self.db.mark_public_announcement_sent(item["id"])
                self.db.log(0, "public_announcement_sent", str(item["giveaway_id"]))

    def _publish_pending_winner_notifications(self):
        for item in self.db.pending_winner_notifications():
            try:
                self.bot.send_message(item["telegram_id"], item["message"])
            except Exception as exc:
                if self._is_permanent_delivery_error(exc):
                    self.db.set_user_blocked(item["telegram_id"])
                    self.db.mark_winner_notification_sent(item["id"])
                    self.db.log(0, "winner_notification_unavailable",
                                f"{item['giveaway_id']}:{item['telegram_id']}")
                else:
                    retry_after = self._retry_after_seconds(exc)
                    self.db.retry_winner_notification(
                        item["id"], type(exc).__name__ + ": " + str(exc),
                        delay_seconds=retry_after or None,
                    )
                    self.db.log(0, "winner_notification_retry",
                                f"{item['giveaway_id']}:{type(exc).__name__}")
            else:
                self.db.mark_winner_notification_sent(item["id"])
                self.db.log(0, "winner_notification_sent", str(item["giveaway_id"]))

    def _scheduled_close_tick(self):
        now = datetime.now(timezone.utc)
        reminder_marks = (60, 50, 40, 30, 20, 10, 5, 3, 1)
        channels = tuple(dict.fromkeys(
            list(getattr(self.config, "public_channel_ids", ()) or ())
            + ([self.config.public_results_chat_id] if self.config.public_results_chat_id else [])
        ))
        for giveaway in self.db.scheduled_open_giveaways():
            try:
                deadline = datetime.strptime(
                    giveaway["scheduled_close_at"], "%Y-%m-%d %H:%M:%S"
                ).replace(tzinfo=timezone.utc)
            except (ValueError, TypeError):
                self.db.log(0, "invalid_scheduled_close", str(giveaway["id"]))
                continue
            remaining = (deadline - now).total_seconds()
            if remaining <= 0:
                if self.db.close_giveaway(giveaway["id"]):
                    self.db.log(0, "scheduled_close", str(giveaway["id"]))
                    count = self.db.participant_count(giveaway["id"])
                    notice = (
                        f"🔒 <b>Набор закрыт!</b>\n🎁 <b>{html.escape(giveaway['title'])}</b>\n"
                        f"👥 Участников: <b>{count}</b>\n⏳ До итогов — 5 минут."
                    )
                    for channel in channels:
                        self.db.enqueue_channel_message(
                            giveaway["id"], channel, "closed", notice
                        )
                    for admin_id in self.config.admin_ids:
                        try:
                            self.bot.send_message(admin_id, notice)
                        except Exception:
                            pass
                    self.db.claim_draw(giveaway["id"], self.config.draw_delay_seconds)
                continue
            # Send only the nearest crossed threshold. Short schedules must not
            # dump every earlier reminder into the channel at once.
            due_mark = min((mark for mark in reminder_marks if remaining <= mark * 60), default=None)
            if due_mark is not None and self.db.mark_close_reminder_sent(giveaway["id"], due_mark):
                remaining_minutes = max(1, int((remaining + 59) // 60))
                text = (
                    f"⏰ <b>Скоро закрытие набора!</b>\n"
                    f"🎁 <b>{html.escape(giveaway['title'])}</b>\n"
                    f"До закрытия осталось примерно <b>{remaining_minutes} мин.</b>"
                )
                for channel in channels:
                    self.db.enqueue_channel_message(
                        giveaway["id"], channel, f"reminder_{due_mark}", text
                    )


    def _process_winner_claims(self):
        expired = self.db.expire_claims()
        if expired:
            self.db.log(0, "winner_claims_expired", str(expired))
        for claim in self.db.pending_claim_reminders():
            try:
                self.bot.send_message(
                    claim["telegram_id"],
                    f"⏰ Напоминание: подтверди получение выигрыша в розыгрыше "
                    f"«{html.escape(claim['title'])}». Команда: /confirm {claim['giveaway_id']}."
                )
            except Exception as exc:
                self.db.log(0, "winner_claim_reminder_error",
                            f"{claim['giveaway_id']}:{claim['telegram_id']}:{type(exc).__name__}")
            finally:
                self.db.mark_claim_reminded(claim["id"])

    def _draw_scheduler(self):
        while not self._stop_event.is_set():
            try:
                self._scheduled_close_tick()
                self._process_winner_claims()
                for giveaway in self.db.due_draws():
                    if self._stop_event.is_set():
                        break
                    self._complete_draw(giveaway)
                self._publish_pending_announcements()
                self._publish_pending_winner_notifications()
                self._stop_event.wait(2)
            except Exception as exc:
                self.db.log(0, "scheduler_error", type(exc).__name__ + ": " + str(exc))
                self._stop_event.wait(5)

    def shutdown(self):
        self._stop_event.set()
        try:
            self.bot.stop_polling()
        except Exception:
            pass

    def run(self):
        self._stop_event.clear()
        scheduler = threading.Thread(
            target=self._draw_scheduler, name="DrawlyDrawScheduler", daemon=True
        )
        scheduler.start()
        try:
            self.bot.infinity_polling(skip_pending=True, timeout=30, long_polling_timeout=30)
        finally:
            self.shutdown()
            scheduler.join(timeout=3)
