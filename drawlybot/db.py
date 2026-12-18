import sqlite3
import secrets
import os
from contextlib import contextmanager

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS giveaways (
 id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT NOT NULL UNIQUE,
 title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL CHECK(status IN ('open','closed','drawing','finished')),
 winner_count INTEGER NOT NULL DEFAULT 1 CHECK(winner_count > 0),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, closed_at TEXT,
 finished_at TEXT, draw_started_at TEXT, draw_due_at TEXT,
 draw_attempts INTEGER NOT NULL DEFAULT 0, draw_next_attempt_at TEXT, draw_last_error TEXT,
 scheduled_close_at TEXT, close_reminders_sent TEXT NOT NULL DEFAULT '',
 participation_mode INTEGER NOT NULL DEFAULT 1,
 required_channels_json TEXT NOT NULL DEFAULT '[]',
 requirements_json TEXT NOT NULL DEFAULT '{}',
 organizer_id INTEGER, organizer_username TEXT
);
CREATE TABLE IF NOT EXISTS participants (
 id INTEGER PRIMARY KEY AUTOINCREMENT, giveaway_id INTEGER NOT NULL REFERENCES giveaways(id),
 telegram_id INTEGER NOT NULL, username TEXT, display_name TEXT NOT NULL,
 entry_number INTEGER NOT NULL, joined_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(giveaway_id, telegram_id), UNIQUE(giveaway_id, entry_number)
);
CREATE TABLE IF NOT EXISTS winners (
 id INTEGER PRIMARY KEY AUTOINCREMENT, giveaway_id INTEGER NOT NULL REFERENCES giveaways(id),
 participant_id INTEGER NOT NULL REFERENCES participants(id), place INTEGER NOT NULL,
 selected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(giveaway_id, participant_id), UNIQUE(giveaway_id, place)
);
CREATE TABLE IF NOT EXISTS users (
 telegram_id INTEGER PRIMARY KEY, username TEXT, display_name TEXT NOT NULL,
 first_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, last_seen TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 blocked INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS audit_log (
 id INTEGER PRIMARY KEY AUTOINCREMENT, actor_id INTEGER NOT NULL, action TEXT NOT NULL,
 details TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS public_announcement_outbox (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 giveaway_id INTEGER NOT NULL UNIQUE REFERENCES giveaways(id),
 chat_id TEXT NOT NULL, message TEXT NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0,
 next_attempt_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 last_error TEXT, sent_at TEXT
);
CREATE TABLE IF NOT EXISTS channel_announcement_outbox (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 giveaway_id INTEGER NOT NULL REFERENCES giveaways(id),
 chat_id TEXT NOT NULL, message TEXT NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0,
 next_attempt_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 last_error TEXT, sent_at TEXT,
 UNIQUE(giveaway_id, chat_id)
);
CREATE TABLE IF NOT EXISTS channel_message_outbox (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 giveaway_id INTEGER NOT NULL REFERENCES giveaways(id),
 chat_id TEXT NOT NULL, event_key TEXT NOT NULL, message TEXT NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0,
 next_attempt_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 last_error TEXT, sent_at TEXT,
 UNIQUE(giveaway_id, chat_id, event_key)
);
CREATE TABLE IF NOT EXISTS winner_notification_outbox (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 giveaway_id INTEGER NOT NULL REFERENCES giveaways(id),
 participant_id INTEGER NOT NULL REFERENCES participants(id),
 telegram_id INTEGER NOT NULL,
 message TEXT NOT NULL,
 attempts INTEGER NOT NULL DEFAULT 0,
 next_attempt_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 last_error TEXT, sent_at TEXT,
 UNIQUE(giveaway_id, participant_id)
);
CREATE TABLE IF NOT EXISTS backup_winners (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 giveaway_id INTEGER NOT NULL REFERENCES giveaways(id),
 participant_id INTEGER NOT NULL REFERENCES participants(id),
 reserve_place INTEGER NOT NULL,
 status TEXT NOT NULL DEFAULT 'available' CHECK(status IN ('available','promoted','skipped')),
 selected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(giveaway_id, participant_id), UNIQUE(giveaway_id, reserve_place)
);
CREATE TABLE IF NOT EXISTS winner_claims (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 giveaway_id INTEGER NOT NULL REFERENCES giveaways(id),
 participant_id INTEGER NOT NULL REFERENCES participants(id),
 deadline_at TEXT NOT NULL,
 reminder_at TEXT NOT NULL,
 reminder_sent_at TEXT,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','confirmed','expired','replaced')),
 confirmed_at TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(giveaway_id, participant_id)
);
CREATE TABLE IF NOT EXISTS giveaway_appeals (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 giveaway_id INTEGER NOT NULL REFERENCES giveaways(id),
 telegram_id INTEGER NOT NULL,
 reason TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','reviewed','rejected')),
 admin_id INTEGER,
 resolution TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 resolved_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_appeals_status ON giveaway_appeals(status, created_at);
CREATE INDEX IF NOT EXISTS idx_claims_due ON winner_claims(status, deadline_at, reminder_at);
"""

class Database:
    def __init__(self, path):
        self.path = path
        with self.connect() as con:
            con.executescript(SCHEMA)
            cols = {r["name"] for r in con.execute("PRAGMA table_info(giveaways)")}
            for column in ("draw_started_at", "draw_due_at", "draw_next_attempt_at", "draw_last_error"):
                if column not in cols:
                    con.execute(f"ALTER TABLE giveaways ADD COLUMN {column} TEXT")
            if "draw_attempts" not in cols:
                con.execute("ALTER TABLE giveaways ADD COLUMN draw_attempts INTEGER NOT NULL DEFAULT 0")
            if "scheduled_close_at" not in cols:
                con.execute("ALTER TABLE giveaways ADD COLUMN scheduled_close_at TEXT")
            if "close_reminders_sent" not in cols:
                con.execute("ALTER TABLE giveaways ADD COLUMN close_reminders_sent TEXT NOT NULL DEFAULT ''")
            for column, definition in (
                ("participation_mode", "INTEGER NOT NULL DEFAULT 1"),
                ("required_channels_json", "TEXT NOT NULL DEFAULT '[]'"),
                ("requirements_json", "TEXT NOT NULL DEFAULT '{}'"),
                ("organizer_id", "INTEGER"),
                ("organizer_username", "TEXT"),
            ):
                if column not in cols:
                    con.execute(f"ALTER TABLE giveaways ADD COLUMN {column} {definition}")
            user_cols = {r["name"] for r in con.execute("PRAGMA table_info(users)")}
            if "banned" not in user_cols:
                con.execute("ALTER TABLE users ADD COLUMN banned INTEGER NOT NULL DEFAULT 0")
            for column, definition in (
                ("confirmation_hours", "INTEGER NOT NULL DEFAULT 48"),
                ("participant_snapshot_json", "TEXT"),
                ("participant_snapshot_hash", "TEXT"),
                ("snapshot_created_at", "TEXT"),
            ):
                if column not in cols:
                    con.execute(f"ALTER TABLE giveaways ADD COLUMN {column} {definition}")
            con.execute("""UPDATE giveaways
                SET draw_due_at=datetime(COALESCE(draw_started_at,CURRENT_TIMESTAMP), '+300 seconds')
                WHERE status='drawing' AND draw_due_at IS NULL""")

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=20)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA busy_timeout=20000")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def export_cloud_snapshot(self):
        """Export giveaway state for the authenticated single-leader cloud sync."""
        giveaways_out = []
        participants_out = []
        users_out = []
        with self.connect() as con:
            users_out = [dict(row) for row in con.execute(
                "SELECT telegram_id,username,display_name,first_seen,last_seen,blocked,banned FROM users ORDER BY telegram_id"
            ).fetchall()]
            giveaways = con.execute("SELECT * FROM giveaways ORDER BY id").fetchall()
            for giveaway in giveaways:
                g = dict(giveaway)
                participants = [
                    dict(row) for row in con.execute(
                        "SELECT * FROM participants WHERE giveaway_id=? ORDER BY entry_number",
                        (g["id"],),
                    ).fetchall()
                ]
                winners = [
                    dict(row) for row in con.execute(
                        """SELECT w.place,w.selected_at,p.id AS participant_id,p.telegram_id,
                                  p.username,p.display_name,p.entry_number
                           FROM winners w JOIN participants p ON p.id=w.participant_id
                           WHERE w.giveaway_id=? ORDER BY w.place""",
                        (g["id"],),
                    ).fetchall()
                ]
                reserves = [dict(row) for row in con.execute("""SELECT b.reserve_place,b.status,b.selected_at,p.id AS participant_id,p.telegram_id,p.username,p.display_name,p.entry_number
                    FROM backup_winners b JOIN participants p ON p.id=b.participant_id WHERE b.giveaway_id=? ORDER BY b.reserve_place""", (g["id"],)).fetchall()]
                claims = [dict(row) for row in con.execute("""SELECT c.*,p.telegram_id FROM winner_claims c JOIN participants p ON p.id=c.participant_id WHERE c.giveaway_id=? ORDER BY c.id""", (g["id"],)).fetchall()]
                appeals = [dict(row) for row in con.execute("SELECT * FROM giveaway_appeals WHERE giveaway_id=? ORDER BY id", (g["id"],)).fetchall()]
                payload = {
                    "giveaway": g,
                    "participants": participants,
                    "winners": winners,
                    "backup_winners": reserves,
                    "winner_claims": claims,
                    "appeals": appeals,
                }
                giveaways_out.append({
                    "giveaway_id": str(g["id"]),
                    "title": g["title"],
                    "description": g["description"],
                    "status": g["status"],
                    "max_winners": g["winner_count"],
                    "scheduled_close_at": g["scheduled_close_at"],
                    "closed_at": g["closed_at"],
                    "drawn_at": g["finished_at"],
                    "winner_ids": [int(row["telegram_id"]) for row in winners],
                    "local_revision": 1,
                    "payload": payload,
                })
                for participant in participants:
                    participants_out.append({
                        "giveaway_id": str(g["id"]),
                        "telegram_id": int(participant["telegram_id"]),
                        "username": participant["username"],
                        "display_name": participant["display_name"],
                        "entry_number": int(participant["entry_number"]),
                        "created_at": participant["joined_at"],
                        "payload": participant,
                    })
        return {"giveaways": giveaways_out, "participants": participants_out, "users": users_out}

    def merge_cloud_snapshot(self, snapshot):
        """Merge cloud giveaway state into this device without deleting local records."""
        import json
        if isinstance(snapshot, str):
            snapshot = json.loads(snapshot or "{}")
        if not isinstance(snapshot, dict):
            raise ValueError("Некорректный облачный снимок")
        giveaways = snapshot.get("giveaways") or []
        participants = snapshot.get("participants") or []
        users = snapshot.get("users") or []
        if not isinstance(giveaways, list) or not isinstance(participants, list) or not isinstance(users, list):
            raise ValueError("Некорректный формат облачного снимка")
        merged_giveaways = 0
        merged_participants = 0
        status_rank = {"open": 0, "closed": 1, "drawing": 2, "finished": 3}
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            for user in users:
                telegram_id = int(user.get("telegram_id") or 0)
                if telegram_id <= 0:
                    continue
                con.execute("""INSERT INTO users
                    (telegram_id,username,display_name,first_seen,last_seen,blocked,banned)
                    VALUES(?,?,?,?,?,?,?)
                    ON CONFLICT(telegram_id) DO UPDATE SET
                    username=excluded.username,
                    display_name=excluded.display_name,
                    last_seen=CASE WHEN excluded.last_seen>users.last_seen THEN excluded.last_seen ELSE users.last_seen END,
                    blocked=excluded.blocked,
                    banned=excluded.banned""",
                    (telegram_id, user.get("username"), user.get("display_name") or str(telegram_id),
                     user.get("first_seen") or "CURRENT_TIMESTAMP",
                     user.get("last_seen") or "CURRENT_TIMESTAMP",
                     int(bool(user.get("blocked", 0))), int(bool(user.get("banned", 0)))))
            for item in giveaways:
                payload = item.get("payload") or {}
                row = payload.get("giveaway") or {}
                if not row:
                    continue
                giveaway_id = int(item.get("giveaway_id") or row.get("id"))
                current = con.execute(
                    "SELECT status,scheduled_close_at,close_reminders_sent FROM giveaways WHERE id=?", (giveaway_id,)
                ).fetchone()
                if current is None:
                    columns = [
                        "id", "token", "title", "description", "status", "winner_count",
                        "created_at", "closed_at", "finished_at", "draw_started_at",
                        "draw_due_at", "draw_attempts", "draw_next_attempt_at",
                        "draw_last_error", "scheduled_close_at", "close_reminders_sent",
                        "participation_mode", "required_channels_json", "requirements_json", "organizer_id", "organizer_username",
                        "confirmation_hours", "participant_snapshot_json", "participant_snapshot_hash", "snapshot_created_at",
                    ]
                    values = [row.get(column) for column in columns]
                    values[columns.index("confirmation_hours")] = int(row.get("confirmation_hours") or 48)
                    con.execute(
                        "INSERT OR IGNORE INTO giveaways(" + ",".join(columns) + ") VALUES(" +
                        ",".join("?" for _ in columns) + ")",
                        values,
                    )
                else:
                    remote_status = str(row.get("status") or "open")
                    local_status = str(current["status"])
                    chosen_status = remote_status if status_rank.get(remote_status, 0) >= status_rank.get(local_status, 0) else local_status
                    remote_is_at_least_as_advanced = status_rank.get(remote_status, 0) >= status_rank.get(local_status, 0)
                    scheduled_close = row.get("scheduled_close_at") if remote_is_at_least_as_advanced else current["scheduled_close_at"]
                    reminder_marks = row.get("close_reminders_sent") if remote_is_at_least_as_advanced else current["close_reminders_sent"]
                    con.execute("""UPDATE giveaways SET
                        title=?,description=?,status=?,
                        winner_count=?,closed_at=COALESCE(?,closed_at),
                        finished_at=COALESCE(?,finished_at),
                        draw_started_at=COALESCE(?,draw_started_at),
                        draw_due_at=COALESCE(?,draw_due_at),
                        scheduled_close_at=?,close_reminders_sent=?,participation_mode=?,required_channels_json=?,requirements_json=?,organizer_id=?,organizer_username=?,
                        confirmation_hours=?,participant_snapshot_json=COALESCE(?,participant_snapshot_json),participant_snapshot_hash=COALESCE(?,participant_snapshot_hash),snapshot_created_at=COALESCE(?,snapshot_created_at)
                        WHERE id=?""",
                        (
                            row.get("title",""), row.get("description",""), chosen_status,
                            row.get("winner_count",1), row.get("closed_at"),
                            row.get("finished_at"), row.get("draw_started_at"),
                            row.get("draw_due_at"), scheduled_close, reminder_marks or "",
                            row.get("participation_mode", 1), row.get("required_channels_json", "[]"), row.get("requirements_json", "{}"), row.get("organizer_id"), row.get("organizer_username"),
                            row.get("confirmation_hours", 48), row.get("participant_snapshot_json"), row.get("participant_snapshot_hash"), row.get("snapshot_created_at"),
                            giveaway_id,
                        ),
                    )
                merged_giveaways += 1

                for participant in payload.get("participants") or []:
                    telegram_id = int(participant["telegram_id"])
                    existing = con.execute(
                        "SELECT id FROM participants WHERE giveaway_id=? AND telegram_id=?",
                        (giveaway_id, telegram_id),
                    ).fetchone()
                    if existing:
                        canonical_entry = int(participant.get("entry_number") or 1)
                        conflict = con.execute(
                            """SELECT id FROM participants
                               WHERE giveaway_id=? AND entry_number=? AND telegram_id<>?""",
                            (giveaway_id, canonical_entry, telegram_id),
                        ).fetchone()
                        if conflict:
                            spare_entry = con.execute(
                                "SELECT COALESCE(MAX(entry_number),0)+1 n FROM participants WHERE giveaway_id=?",
                                (giveaway_id,),
                            ).fetchone()["n"]
                            con.execute(
                                "UPDATE participants SET entry_number=? WHERE id=?",
                                (spare_entry, conflict["id"]),
                            )
                        con.execute("""UPDATE participants SET username=?,display_name=?,entry_number=?
                            WHERE id=?""",
                            (participant.get("username"), participant.get("display_name") or str(telegram_id),
                             canonical_entry, existing["id"]))
                    else:
                        preferred_id = participant.get("id")
                        entry_number = int(participant.get("entry_number") or 1)
                        if con.execute(
                            "SELECT 1 FROM participants WHERE giveaway_id=? AND entry_number=?",
                            (giveaway_id, entry_number),
                        ).fetchone():
                            entry_number = con.execute(
                                "SELECT COALESCE(MAX(entry_number),0)+1 n FROM participants WHERE giveaway_id=?",
                                (giveaway_id,),
                            ).fetchone()["n"]
                        columns = ["giveaway_id","telegram_id","username","display_name","entry_number","joined_at"]
                        values = [giveaway_id, telegram_id, participant.get("username"),
                                  participant.get("display_name") or str(telegram_id),
                                  entry_number,
                                  participant.get("joined_at") or "CURRENT_TIMESTAMP"]
                        if preferred_id is not None and not con.execute(
                            "SELECT 1 FROM participants WHERE id=?", (int(preferred_id),)
                        ).fetchone():
                            columns.insert(0,"id")
                            values.insert(0,int(preferred_id))
                        con.execute(
                            "INSERT OR IGNORE INTO participants(" + ",".join(columns) + ") VALUES(" +
                            ",".join("?" for _ in columns) + ")",
                            values,
                        )
                    merged_participants += 1

                for winner in payload.get("winners") or []:
                    participant = con.execute(
                        "SELECT id FROM participants WHERE giveaway_id=? AND telegram_id=?",
                        (giveaway_id, int(winner["telegram_id"])),
                    ).fetchone()
                    if participant:
                        con.execute("""INSERT INTO winners
                            (giveaway_id,participant_id,place,selected_at) VALUES(?,?,?,?)
                            ON CONFLICT(giveaway_id,place) DO UPDATE SET participant_id=excluded.participant_id,selected_at=excluded.selected_at""",
                            (giveaway_id, participant["id"], int(winner["place"]),
                             winner.get("selected_at") or "CURRENT_TIMESTAMP"))

                for reserve in payload.get("backup_winners") or []:
                    participant = con.execute("SELECT id FROM participants WHERE giveaway_id=? AND telegram_id=?",
                                              (giveaway_id, int(reserve["telegram_id"]))).fetchone()
                    if participant:
                        con.execute("""INSERT INTO backup_winners(giveaway_id,participant_id,reserve_place,status,selected_at)
                            VALUES(?,?,?,?,?) ON CONFLICT(giveaway_id,participant_id) DO UPDATE SET
                            reserve_place=excluded.reserve_place,status=excluded.status""",
                            (giveaway_id, participant["id"], int(reserve["reserve_place"]),
                             reserve.get("status", "available"), reserve.get("selected_at") or "CURRENT_TIMESTAMP"))
                for claim in payload.get("winner_claims") or []:
                    participant = con.execute("SELECT id FROM participants WHERE giveaway_id=? AND telegram_id=?",
                                              (giveaway_id, int(claim.get("telegram_id") or 0))).fetchone()
                    if participant:
                        con.execute("""INSERT INTO winner_claims
                            (giveaway_id,participant_id,deadline_at,reminder_at,reminder_sent_at,status,confirmed_at,created_at)
                            VALUES(?,?,?,?,?,?,?,?)
                            ON CONFLICT(giveaway_id,participant_id) DO UPDATE SET deadline_at=excluded.deadline_at,
                            reminder_at=excluded.reminder_at,reminder_sent_at=excluded.reminder_sent_at,
                            status=excluded.status,confirmed_at=excluded.confirmed_at""",
                            (giveaway_id, participant["id"], claim["deadline_at"], claim["reminder_at"],
                             claim.get("reminder_sent_at"), claim.get("status", "pending"),
                             claim.get("confirmed_at"), claim.get("created_at") or "CURRENT_TIMESTAMP"))
                for appeal in payload.get("appeals") or []:
                    con.execute("""INSERT INTO giveaway_appeals
                        (id,giveaway_id,telegram_id,reason,status,admin_id,resolution,created_at,resolved_at)
                        VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,
                        admin_id=excluded.admin_id,resolution=excluded.resolution,resolved_at=excluded.resolved_at""",
                        (appeal.get("id"), giveaway_id, int(appeal["telegram_id"]), appeal["reason"],
                         appeal.get("status", "open"), appeal.get("admin_id"), appeal.get("resolution"),
                         appeal.get("created_at") or "CURRENT_TIMESTAMP", appeal.get("resolved_at")))
        return {"giveaways": merged_giveaways, "participants": merged_participants}

    def backup_to(self, destination_path):
        """Create a consistent SQLite snapshot while the bot may still be running."""
        destination_path = os.path.abspath(destination_path)
        os.makedirs(os.path.dirname(destination_path), exist_ok=True)
        source = sqlite3.connect(self.path, timeout=20)
        target = sqlite3.connect(destination_path, timeout=20)
        try:
            source.execute("PRAGMA busy_timeout=20000")
            source.backup(target)
            target.commit()
        finally:
            target.close()
            source.close()
        return os.path.getsize(destination_path)

    def restore_from(self, source_path):
        """Restore a backup atomically through SQLite's online backup API."""
        source_path = os.path.abspath(source_path)
        if not os.path.isfile(source_path):
            raise FileNotFoundError("Файл резервной копии не найден")
        source = sqlite3.connect(source_path, timeout=20)
        target = sqlite3.connect(self.path, timeout=20)
        try:
            source.execute("PRAGMA busy_timeout=20000")
            target.execute("PRAGMA busy_timeout=20000")
            source.backup(target)
            target.commit()
        finally:
            target.close()
            source.close()
        # Re-open through Database to apply any newer schema migrations.
        with self.connect() as con:
            con.execute("PRAGMA integrity_check").fetchone()
        return os.path.getsize(self.path)

    def log(self, actor_id, action, details=""):
        with self.connect() as con:
            con.execute("INSERT INTO audit_log(actor_id,action,details) VALUES(?,?,?)",
                        (actor_id, action, details[:1000]))

    def remember_user(self, telegram_id, username, display_name):
        with self.connect() as con:
            con.execute("""INSERT INTO users(telegram_id,username,display_name) VALUES(?,?,?)
                ON CONFLICT(telegram_id) DO UPDATE SET username=excluded.username,
                display_name=excluded.display_name,last_seen=CURRENT_TIMESTAMP,blocked=0""",
                (telegram_id, username, display_name[:120]))

    def find_user_by_username(self, username):
        normalized = str(username or "").strip().lstrip("@").casefold()
        if not normalized:
            return None
        with self.connect() as con:
            return con.execute(
                "SELECT * FROM users WHERE lower(username)=? ORDER BY last_seen DESC LIMIT 1",
                (normalized,),
            ).fetchone()

    def set_user_banned(self, telegram_id, banned=True):
        with self.connect() as con:
            cur = con.execute("UPDATE users SET banned=? WHERE telegram_id=?",
                              (1 if banned else 0, int(telegram_id)))
            return cur.rowcount == 1

    def is_user_banned(self, telegram_id):
        with self.connect() as con:
            row = con.execute("SELECT banned FROM users WHERE telegram_id=?", (int(telegram_id),)).fetchone()
            return bool(row and row["banned"])

    def set_user_blocked(self, telegram_id):
        with self.connect() as con:
            con.execute("UPDATE users SET blocked=1 WHERE telegram_id=?", (telegram_id,))

    def broadcast_targets(self):
        with self.connect() as con:
            return con.execute("SELECT telegram_id FROM users WHERE blocked=0 ORDER BY first_seen").fetchall()

    def create_giveaway(self, title, description="", winner_count=1, participation_mode=1, required_channels=(), organizer_id=None, organizer_username=None, requirements=None):
        import json
        token = secrets.token_urlsafe(9)
        if participation_mode not in (1, 2):
            raise ValueError("Неизвестный режим участия")
        channels_json = json.dumps(list(required_channels or []), ensure_ascii=False)
        requirements_json = json.dumps(requirements or {}, ensure_ascii=False)
        with self.connect() as con:
            cur = con.execute(
                "INSERT INTO giveaways(token,title,description,winner_count,status,participation_mode,required_channels_json,requirements_json,organizer_id,organizer_username) VALUES(?,?,?,?,'open',?,?,?,?,?)",
                (token, title[:120], description[:1000], winner_count, participation_mode, channels_json, requirements_json, organizer_id, organizer_username),
            )
            return cur.lastrowid, token

    def get_giveaway_by_token(self, token):
        with self.connect() as con:
            return con.execute("SELECT * FROM giveaways WHERE token=?", (token,)).fetchone()

    def get_giveaway_by_id(self, giveaway_id):
        with self.connect() as con:
            return con.execute("SELECT * FROM giveaways WHERE id=?", (giveaway_id,)).fetchone()

    def latest(self, statuses):
        if not statuses:
            return None
        marks = ",".join("?" for _ in statuses)
        with self.connect() as con:
            return con.execute(f"SELECT * FROM giveaways WHERE status IN ({marks}) ORDER BY id DESC LIMIT 1",
                               tuple(statuses)).fetchone()

    def list_giveaways(self, limit=10):
        with self.connect() as con:
            return con.execute("""
                SELECT g.*, COUNT(p.id) AS participant_count
                FROM giveaways g
                LEFT JOIN participants p ON p.giveaway_id=g.id
                GROUP BY g.id
                ORDER BY g.id DESC
                LIMIT ?
            """, (max(1, min(int(limit), 50)),)).fetchall()

    def join(self, giveaway_id, telegram_id, username, display_name, excluded_telegram_ids=()):
        # Enforce role exclusions in the database transaction, not only in the UI.
        if int(telegram_id) in {int(value) for value in excluded_telegram_ids}:
            return None, "admin_forbidden"
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            user = con.execute("SELECT banned FROM users WHERE telegram_id=?", (int(telegram_id),)).fetchone()
            if user and user["banned"]:
                return None, "banned"
            g = con.execute("SELECT status FROM giveaways WHERE id=?", (giveaway_id,)).fetchone()
            if not g or g["status"] != "open":
                return None, "closed"
            old = con.execute("SELECT entry_number FROM participants WHERE giveaway_id=? AND telegram_id=?",
                              (giveaway_id, telegram_id)).fetchone()
            if old:
                return old["entry_number"], "existing"
            number = con.execute("SELECT COALESCE(MAX(entry_number),0)+1 n FROM participants WHERE giveaway_id=?",
                                 (giveaway_id,)).fetchone()["n"]
            con.execute("INSERT INTO participants(giveaway_id,telegram_id,username,display_name,entry_number) VALUES(?,?,?,?,?)",
                        (giveaway_id, telegram_id, username, display_name[:120], number))
            return number, "joined"

    def set_scheduled_close(self, giveaway_id, utc_datetime):
        """Persist a UTC close deadline for an open giveaway."""
        with self.connect() as con:
            cur = con.execute(
                """UPDATE giveaways SET scheduled_close_at=?, close_reminders_sent=''
                   WHERE id=? AND status='open'""",
                (utc_datetime, giveaway_id),
            )
            return cur.rowcount == 1

    def cancel_scheduled_close(self, giveaway_id):
        """Cancel an open giveaway deadline and discard unsent notices for that deadline."""
        with self.connect() as con:
            cur = con.execute(
                """UPDATE giveaways SET scheduled_close_at=NULL, close_reminders_sent=''
                   WHERE id=? AND status='open' AND scheduled_close_at IS NOT NULL""",
                (giveaway_id,),
            )
            if cur.rowcount != 1:
                return False
            con.execute(
                """DELETE FROM channel_message_outbox
                   WHERE giveaway_id=? AND event_key LIKE 'schedule_%' AND sent_at IS NULL""",
                (giveaway_id,),
            )
            return True

    def scheduled_open_giveaways(self):
        with self.connect() as con:
            return con.execute(
                """SELECT * FROM giveaways
                   WHERE status='open' AND scheduled_close_at IS NOT NULL
                   ORDER BY scheduled_close_at"""
            ).fetchall()

    def mark_close_reminder_sent(self, giveaway_id, minute_mark):
        mark = f"|{int(minute_mark)}|"
        with self.connect() as con:
            row = con.execute(
                "SELECT close_reminders_sent FROM giveaways WHERE id=? AND status='open'",
                (giveaway_id,),
            ).fetchone()
            if not row:
                return False
            sent = row["close_reminders_sent"] or ""
            if mark in sent:
                return False
            cur = con.execute(
                "UPDATE giveaways SET close_reminders_sent=? WHERE id=? AND status='open'",
                (sent + mark, giveaway_id),
            )
            return cur.rowcount == 1

    def close_giveaway(self, giveaway_id):
        """Atomically close registration and freeze the eligible participant set."""
        import hashlib, json
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            giveaway = con.execute("SELECT status FROM giveaways WHERE id=?", (giveaway_id,)).fetchone()
            if not giveaway or giveaway["status"] != "open":
                return False
            rows = [dict(row) for row in con.execute("""SELECT p.* FROM participants p
                LEFT JOIN users u ON u.telegram_id=p.telegram_id
                WHERE p.giveaway_id=? AND COALESCE(u.banned,0)=0
                ORDER BY p.entry_number""", (giveaway_id,)).fetchall()]
            snapshot = json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            digest = hashlib.sha256(snapshot.encode("utf-8")).hexdigest()
            cur = con.execute("""UPDATE giveaways SET status='closed',closed_at=CURRENT_TIMESTAMP,
                participant_snapshot_json=?,participant_snapshot_hash=?,snapshot_created_at=CURRENT_TIMESTAMP
                WHERE id=? AND status='open'""", (snapshot, digest, giveaway_id))
            return cur.rowcount == 1

    def claim_draw(self, giveaway_id, delay_seconds=300):
        with self.connect() as con:
            cur = con.execute("""UPDATE giveaways SET status='drawing',
                draw_started_at=CURRENT_TIMESTAMP,
                draw_due_at=datetime('now', '+' || ? || ' seconds'),
                draw_next_attempt_at=datetime('now', '+' || ? || ' seconds'),
                draw_attempts=0, draw_last_error=NULL
                WHERE id=? AND status='closed'""", (max(0, int(delay_seconds)), max(0, int(delay_seconds)), giveaway_id))
            return cur.rowcount == 1

    def due_draws(self):
        with self.connect() as con:
            return con.execute("""SELECT * FROM giveaways WHERE status='drawing'
                AND COALESCE(draw_next_attempt_at,draw_due_at)<=CURRENT_TIMESTAMP
                ORDER BY id""").fetchall()

    def schedule_draw_retry(self, giveaway_id, error):
        with self.connect() as con:
            row = con.execute("SELECT draw_attempts FROM giveaways WHERE id=? AND status='drawing'",
                              (giveaway_id,)).fetchone()
            if not row:
                return False
            attempts = row["draw_attempts"] + 1
            delay = min(300, 2 ** min(attempts, 8))
            cur = con.execute("""UPDATE giveaways SET draw_attempts=?,
                draw_last_error=?, draw_next_attempt_at=datetime('now', '+' || ? || ' seconds')
                WHERE id=? AND status='drawing'""",
                (attempts, str(error)[:1000], delay, giveaway_id))
            return cur.rowcount == 1

    def finish_empty(self, giveaway_id):
        with self.connect() as con:
            cur = con.execute("UPDATE giveaways SET status='finished',finished_at=CURRENT_TIMESTAMP WHERE id=? AND status='drawing'",
                              (giveaway_id,))
            return cur.rowcount == 1

    def participant_count(self, giveaway_id):
        giveaway = self.get_giveaway_by_id(giveaway_id)
        if giveaway and giveaway["participant_snapshot_json"] is not None:
            return len(self.participants(giveaway_id))
        with self.connect() as con:
            return con.execute("""SELECT COUNT(*) n FROM participants p
                LEFT JOIN users u ON u.telegram_id=p.telegram_id
                WHERE p.giveaway_id=? AND COALESCE(u.banned,0)=0""", (giveaway_id,)).fetchone()["n"]

    def remove_admin_participants(self, admin_ids):
        ids = sorted({int(value) for value in admin_ids})
        if not ids:
            return 0
        marks = ",".join("?" for _ in ids)
        with self.connect() as con:
            cur = con.execute(
                f"""DELETE FROM participants
                    WHERE telegram_id IN ({marks})
                    AND giveaway_id IN (
                        SELECT id FROM giveaways WHERE status='open' OR (status IN ('closed','drawing') AND participant_snapshot_json IS NULL)
                    )""",
                tuple(ids),
            )
            return cur.rowcount

    def participants(self, giveaway_id):
        import json
        with self.connect() as con:
            giveaway = con.execute("SELECT participant_snapshot_json FROM giveaways WHERE id=?", (giveaway_id,)).fetchone()
            if giveaway and giveaway["participant_snapshot_json"] is not None:
                return [dict(row) for row in json.loads(giveaway["participant_snapshot_json"] or "[]")]
            return con.execute("""SELECT p.* FROM participants p
                LEFT JOIN users u ON u.telegram_id=p.telegram_id
                WHERE p.giveaway_id=? AND COALESCE(u.banned,0)=0
                ORDER BY p.entry_number""", (giveaway_id,)).fetchall()

    def finish_with_winners(self, giveaway_id, selected_ids, public_chat_id=None, public_message=None, winner_message=None, public_chat_ids=None, reserve_ids=(), confirmation_hours=48):
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            current = con.execute("SELECT status,winner_count,confirmation_hours FROM giveaways WHERE id=?", (giveaway_id,)).fetchone()
            if not current or current["status"] != "drawing":
                raise RuntimeError("Розыгрыш уже обработан или не находится в статусе drawing")
            reserve_ids = list(reserve_ids or [])
            all_ids = list(selected_ids) + reserve_ids
            if (not selected_ids or len(selected_ids) > current["winner_count"] or
                    len(set(all_ids)) != len(all_ids) or len(reserve_ids) > 10):
                raise ValueError("Некорректный список победителей или резервных кандидатов")
            valid = con.execute(
                f"SELECT COUNT(*) n FROM participants p WHERE p.giveaway_id=? AND p.id IN ({','.join('?' for _ in all_ids)})",
                (giveaway_id, *all_ids)).fetchone()["n"]
            if valid != len(all_ids):
                raise ValueError("Победитель или резервный кандидат не зарегистрирован в снимке розыгрыша")
            hours = max(1, min(720, int(confirmation_hours or current["confirmation_hours"] or 48)))
            for place, participant_id in enumerate(selected_ids, 1):
                con.execute("INSERT INTO winners(giveaway_id,participant_id,place) VALUES(?,?,?)",
                            (giveaway_id, participant_id, place))
                con.execute("""INSERT INTO winner_claims
                    (giveaway_id,participant_id,deadline_at,reminder_at)
                    VALUES(?,?,datetime('now','+' || ? || ' hours'),datetime('now','+' || ? || ' hours'))""",
                    (giveaway_id, participant_id, hours, max(1, hours // 2)))
            for reserve_place, participant_id in enumerate(reserve_ids, 1):
                con.execute("INSERT INTO backup_winners(giveaway_id,participant_id,reserve_place) VALUES(?,?,?)",
                            (giveaway_id, participant_id, reserve_place))
            con.execute("UPDATE giveaways SET status='finished',finished_at=CURRENT_TIMESTAMP WHERE id=? AND status='drawing'",
                        (giveaway_id,))
            if public_message and public_chat_ids:
                channels = list(dict.fromkeys(str(value) for value in public_chat_ids if str(value).strip()))
                con.executemany("""INSERT OR IGNORE INTO channel_announcement_outbox
                    (giveaway_id,chat_id,message) VALUES(?,?,?)""",
                    [(giveaway_id, chat_id, public_message) for chat_id in channels])
            elif public_message and public_chat_id:
                # Preserve the original single-channel outbox contract for older callers.
                con.execute("""INSERT OR IGNORE INTO public_announcement_outbox(giveaway_id,chat_id,message)
                    VALUES(?,?,?)""", (giveaway_id, str(public_chat_id), public_message))
            if winner_message:
                con.executemany("""INSERT INTO winner_notification_outbox
                    (giveaway_id,participant_id,telegram_id,message) VALUES(?,?,?,?)""",
                    [(giveaway_id, row["participant_id"], row["telegram_id"], winner_message)
                     for row in con.execute("""SELECT p.id AS participant_id,p.telegram_id
                         FROM winners w JOIN participants p ON p.id=w.participant_id
                         WHERE w.giveaway_id=? ORDER BY w.place""", (giveaway_id,))])
            return con.execute("""SELECT p.*, w.place FROM winners w JOIN participants p ON p.id=w.participant_id
                WHERE w.giveaway_id=? ORDER BY w.place""", (giveaway_id,)).fetchall()

    def snapshot_info(self, giveaway_id):
        with self.connect() as con:
            row = con.execute("SELECT participant_snapshot_hash,snapshot_created_at,confirmation_hours FROM giveaways WHERE id=?", (giveaway_id,)).fetchone()
            return dict(row) if row else None

    def claims_for_giveaway(self, giveaway_id):
        with self.connect() as con:
            return con.execute("""SELECT c.status,c.deadline_at,c.confirmed_at,p.telegram_id,p.username,p.display_name,p.entry_number,w.place
                FROM winner_claims c JOIN participants p ON p.id=c.participant_id
                LEFT JOIN winners w ON w.giveaway_id=c.giveaway_id AND w.participant_id=c.participant_id
                WHERE c.giveaway_id=? ORDER BY w.place,c.id""", (giveaway_id,)).fetchall()

    def backup_winner_rows(self, giveaway_id):
        with self.connect() as con:
            return con.execute("""SELECT b.reserve_place,b.status,p.telegram_id,p.username,p.display_name,p.entry_number
                FROM backup_winners b JOIN participants p ON p.id=b.participant_id
                WHERE b.giveaway_id=? ORDER BY b.reserve_place""", (giveaway_id,)).fetchall()

    def set_confirmation_hours(self, giveaway_id, hours):
        hours = max(1, min(720, int(hours)))
        with self.connect() as con:
            cur = con.execute("UPDATE giveaways SET confirmation_hours=? WHERE id=? AND status IN ('open','closed','drawing','finished')", (hours, giveaway_id))
            if cur.rowcount:
                con.execute("""UPDATE winner_claims SET deadline_at=datetime('now','+' || ? || ' hours'),
                    reminder_at=datetime('now','+' || ? || ' hours'),reminder_sent_at=NULL
                    WHERE giveaway_id=? AND status='pending'""", (hours, max(1, hours // 2), giveaway_id))
            return cur.rowcount == 1

    def confirm_winner(self, giveaway_id, telegram_id):
        with self.connect() as con:
            cur = con.execute("""UPDATE winner_claims SET status='confirmed',confirmed_at=CURRENT_TIMESTAMP
                WHERE giveaway_id=? AND participant_id IN
                (SELECT id FROM participants WHERE giveaway_id=? AND telegram_id=?)
                AND status='pending' AND deadline_at>CURRENT_TIMESTAMP""",
                (giveaway_id, giveaway_id, telegram_id))
            return cur.rowcount == 1

    def pending_claim_reminders(self):
        with self.connect() as con:
            return con.execute("""SELECT c.*,p.telegram_id,g.title,g.id AS gid
                FROM winner_claims c JOIN participants p ON p.id=c.participant_id
                JOIN giveaways g ON g.id=c.giveaway_id
                WHERE c.status='pending' AND c.reminder_sent_at IS NULL
                AND c.reminder_at<=CURRENT_TIMESTAMP""").fetchall()

    def mark_claim_reminded(self, claim_id):
        with self.connect() as con:
            cur = con.execute("UPDATE winner_claims SET reminder_sent_at=CURRENT_TIMESTAMP WHERE id=? AND status='pending' AND reminder_sent_at IS NULL", (claim_id,))
            return cur.rowcount == 1

    def expire_claims(self):
        with self.connect() as con:
            cur = con.execute("""UPDATE winner_claims SET status='expired'
                WHERE status='pending' AND deadline_at<=CURRENT_TIMESTAMP""")
            return cur.rowcount

    def promote_backup_winner(self, giveaway_id, actor_id, reason="Срок подтверждения истёк"):
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            expired = con.execute("""SELECT w.place,w.participant_id,c.id AS claim_id
                FROM winners w JOIN winner_claims c ON c.giveaway_id=w.giveaway_id AND c.participant_id=w.participant_id
                WHERE w.giveaway_id=? AND c.status='expired' ORDER BY w.place LIMIT 1""", (giveaway_id,)).fetchone()
            if not expired:
                return None, "no_expired_claim"
            reserve = con.execute("""SELECT id,participant_id,reserve_place FROM backup_winners
                WHERE giveaway_id=? AND status='available' ORDER BY reserve_place LIMIT 1""", (giveaway_id,)).fetchone()
            if not reserve:
                return None, "no_reserve"
            old_id, new_id = int(expired["participant_id"]), int(reserve["participant_id"])
            con.execute("UPDATE winner_claims SET status='replaced' WHERE id=?", (expired["claim_id"],))
            con.execute("UPDATE winners SET participant_id=?,selected_at=CURRENT_TIMESTAMP WHERE giveaway_id=? AND place=?",
                        (new_id, giveaway_id, expired["place"]))
            con.execute("UPDATE backup_winners SET status='promoted' WHERE id=?", (reserve["id"],))
            con.execute("""INSERT INTO winner_claims(giveaway_id,participant_id,deadline_at,reminder_at)
                SELECT ?,?,datetime('now','+' || confirmation_hours || ' hours'),
                       datetime('now','+' || MAX(1,confirmation_hours/2) || ' hours')
                FROM giveaways WHERE id=?""", (giveaway_id, new_id, giveaway_id))
            con.execute("INSERT INTO audit_log(actor_id,action,details) VALUES(?,?,?)",
                        (int(actor_id), "backup_winner_promoted",
                         f"giveaway={giveaway_id};place={expired['place']};old={old_id};new={new_id};reason={reason[:200]}"))
            winner = con.execute("SELECT * FROM participants WHERE id=?", (new_id,)).fetchone()
            return (dict(winner) | {"place": int(expired["place"])}, "promoted")

    def add_appeal(self, giveaway_id, telegram_id, reason):
        reason = str(reason or "").strip()
        if not reason or len(reason) > 1500:
            raise ValueError("Причина должна содержать от 1 до 1500 символов")
        with self.connect() as con:
            g = con.execute("SELECT id FROM giveaways WHERE id=?", (giveaway_id,)).fetchone()
            participant = con.execute("SELECT id FROM participants WHERE giveaway_id=? AND telegram_id=?", (giveaway_id, telegram_id)).fetchone()
            if not g or not participant:
                return None, "not_participant"
            existing = con.execute("SELECT id FROM giveaway_appeals WHERE giveaway_id=? AND telegram_id=? AND status='open' ORDER BY id DESC LIMIT 1", (giveaway_id, telegram_id)).fetchone()
            if existing:
                return int(existing["id"]), "already_open"
            appeal_id = secrets.randbits(62) + 1
            con.execute("INSERT INTO giveaway_appeals(id,giveaway_id,telegram_id,reason) VALUES(?,?,?,?)",
                        (appeal_id, giveaway_id, telegram_id, reason))
            return appeal_id, "created"

    def list_appeals(self, status="open", limit=30):
        with self.connect() as con:
            return con.execute("""SELECT a.*,u.username,u.display_name FROM giveaway_appeals a
                LEFT JOIN users u ON u.telegram_id=a.telegram_id
                WHERE a.status=? ORDER BY a.created_at LIMIT ?""", (status, max(1,min(100,int(limit))))).fetchall()

    def resolve_appeal(self, appeal_id, admin_id, resolution, rejected=False):
        resolution = str(resolution or "").strip()
        if not resolution or len(resolution) > 1000:
            raise ValueError("Комментарий решения должен содержать от 1 до 1000 символов")
        status = "rejected" if rejected else "reviewed"
        with self.connect() as con:
            cur = con.execute("""UPDATE giveaway_appeals SET status=?,admin_id=?,resolution=?,resolved_at=CURRENT_TIMESTAMP
                WHERE id=? AND status='open'""", (status, admin_id, resolution, appeal_id))
            if cur.rowcount:
                con.execute("INSERT INTO audit_log(actor_id,action,details) VALUES(?,?,?)",
                            (admin_id, "appeal_resolved", f"appeal={appeal_id};status={status}"))
                return con.execute("SELECT * FROM giveaway_appeals WHERE id=?", (appeal_id,)).fetchone()
            return None

    def enqueue_channel_message(self, giveaway_id, chat_id, event_key, message):
        with self.connect() as con:
            cur = con.execute("""INSERT OR IGNORE INTO channel_message_outbox
                (giveaway_id,chat_id,event_key,message) VALUES(?,?,?,?)""",
                (int(giveaway_id), str(chat_id), str(event_key), str(message)))
            return cur.rowcount == 1

    def pending_channel_messages(self):
        with self.connect() as con:
            return con.execute("""SELECT * FROM channel_message_outbox
                WHERE sent_at IS NULL AND next_attempt_at<=CURRENT_TIMESTAMP ORDER BY id""").fetchall()

    def mark_channel_message_sent(self, message_id):
        with self.connect() as con:
            cur = con.execute("""UPDATE channel_message_outbox SET sent_at=CURRENT_TIMESTAMP,
                last_error=NULL WHERE id=? AND sent_at IS NULL""", (message_id,))
            return cur.rowcount == 1

    def retry_channel_message(self, message_id, error, delay_seconds=10):
        with self.connect() as con:
            row = con.execute("""SELECT attempts FROM channel_message_outbox
                WHERE id=? AND sent_at IS NULL""", (message_id,)).fetchone()
            if not row:
                return False
            attempts = row["attempts"] + 1
            delay = max(1, min(3600, int(delay_seconds or min(3600, 2 ** min(attempts, 11)))))
            cur = con.execute("""UPDATE channel_message_outbox SET attempts=?,last_error=?,
                next_attempt_at=datetime('now', '+' || ? || ' seconds')
                WHERE id=? AND sent_at IS NULL""",
                (attempts, str(error)[:1000], delay, message_id))
            return cur.rowcount == 1

    def pending_channel_announcements(self):
        with self.connect() as con:
            return con.execute("""SELECT * FROM channel_announcement_outbox
                WHERE sent_at IS NULL AND next_attempt_at<=CURRENT_TIMESTAMP ORDER BY id""").fetchall()

    def mark_channel_announcement_sent(self, announcement_id):
        with self.connect() as con:
            cur = con.execute("""UPDATE channel_announcement_outbox SET sent_at=CURRENT_TIMESTAMP,
                last_error=NULL WHERE id=? AND sent_at IS NULL""", (announcement_id,))
            return cur.rowcount == 1

    def retry_channel_announcement(self, announcement_id, error, delay_seconds=None):
        with self.connect() as con:
            row = con.execute("""SELECT attempts FROM channel_announcement_outbox
                WHERE id=? AND sent_at IS NULL""", (announcement_id,)).fetchone()
            if not row:
                return False
            attempts = row["attempts"] + 1
            backoff = min(3600, 2 ** min(attempts, 11))
            delay = backoff if delay_seconds is None else max(1, min(3600, int(delay_seconds)))
            cur = con.execute("""UPDATE channel_announcement_outbox SET attempts=?,
                last_error=?, next_attempt_at=datetime('now', '+' || ? || ' seconds')
                WHERE id=? AND sent_at IS NULL""",
                (attempts, str(error)[:1000], delay, announcement_id))
            return cur.rowcount == 1

    def pending_winner_notifications(self):
        with self.connect() as con:
            return con.execute("""SELECT * FROM winner_notification_outbox
                WHERE sent_at IS NULL AND next_attempt_at<=CURRENT_TIMESTAMP ORDER BY id""").fetchall()

    def mark_winner_notification_sent(self, notification_id):
        with self.connect() as con:
            cur = con.execute("""UPDATE winner_notification_outbox SET sent_at=CURRENT_TIMESTAMP,
                last_error=NULL WHERE id=? AND sent_at IS NULL""", (notification_id,))
            return cur.rowcount == 1

    def retry_winner_notification(self, notification_id, error, delay_seconds=None):
        with self.connect() as con:
            row = con.execute("""SELECT attempts FROM winner_notification_outbox
                WHERE id=? AND sent_at IS NULL""", (notification_id,)).fetchone()
            if not row:
                return False
            attempts = row["attempts"] + 1
            backoff = min(3600, 2 ** min(attempts, 11))
            delay = backoff if delay_seconds is None else max(1, min(3600, int(delay_seconds)))
            cur = con.execute("""UPDATE winner_notification_outbox SET attempts=?,
                last_error=?, next_attempt_at=datetime('now', '+' || ? || ' seconds')
                WHERE id=? AND sent_at IS NULL""",
                (attempts, str(error)[:1000], delay, notification_id))
            return cur.rowcount == 1

    def pending_public_announcements(self):
        with self.connect() as con:
            return con.execute("""SELECT * FROM public_announcement_outbox
                WHERE sent_at IS NULL AND next_attempt_at<=CURRENT_TIMESTAMP ORDER BY id""").fetchall()

    def mark_public_announcement_sent(self, announcement_id):
        with self.connect() as con:
            cur = con.execute("""UPDATE public_announcement_outbox SET sent_at=CURRENT_TIMESTAMP,
                last_error=NULL WHERE id=? AND sent_at IS NULL""", (announcement_id,))
            return cur.rowcount == 1

    def retry_public_announcement(self, announcement_id, error):
        with self.connect() as con:
            row = con.execute("""SELECT attempts FROM public_announcement_outbox
                WHERE id=? AND sent_at IS NULL""", (announcement_id,)).fetchone()
            if not row:
                return False
            attempts = row["attempts"] + 1
            delay = min(3600, 2 ** min(attempts, 11))
            cur = con.execute("""UPDATE public_announcement_outbox SET attempts=?,
                last_error=?, next_attempt_at=datetime('now', '+' || ? || ' seconds')
                WHERE id=? AND sent_at IS NULL""",
                (attempts, str(error)[:1000], delay, announcement_id))
            return cur.rowcount == 1

    def stats(self):
        with self.connect() as con:
            return {
                "users": con.execute("SELECT COUNT(*) n FROM users").fetchone()["n"],
                "entries": con.execute("SELECT COUNT(*) n FROM participants").fetchone()["n"],
                "giveaways": con.execute("SELECT COUNT(*) n FROM giveaways").fetchone()["n"],
                "open": con.execute("SELECT COUNT(*) n FROM giveaways WHERE status='open'").fetchone()["n"],
                "active": con.execute("SELECT COUNT(*) n FROM users WHERE last_seen >= datetime('now','-7 days')").fetchone()["n"],
            }
