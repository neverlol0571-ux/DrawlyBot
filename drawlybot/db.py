import sqlite3
import secrets
from contextlib import contextmanager

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS giveaways (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 token TEXT NOT NULL UNIQUE,
 title TEXT NOT NULL,
 description TEXT NOT NULL DEFAULT '',
 status TEXT NOT NULL CHECK(status IN ('open','closed','drawing','finished')),
 winner_count INTEGER NOT NULL DEFAULT 1 CHECK(winner_count > 0),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 closed_at TEXT,
 finished_at TEXT
);
CREATE TABLE IF NOT EXISTS participants (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 giveaway_id INTEGER NOT NULL REFERENCES giveaways(id),
 telegram_id INTEGER NOT NULL,
 username TEXT,
 display_name TEXT NOT NULL,
 entry_number INTEGER NOT NULL,
 joined_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(giveaway_id, telegram_id),
 UNIQUE(giveaway_id, entry_number)
);
CREATE TABLE IF NOT EXISTS winners (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 giveaway_id INTEGER NOT NULL REFERENCES giveaways(id),
 participant_id INTEGER NOT NULL REFERENCES participants(id),
 place INTEGER NOT NULL,
 selected_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(giveaway_id, participant_id),
 UNIQUE(giveaway_id, place)
);
CREATE TABLE IF NOT EXISTS audit_log (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 actor_id INTEGER NOT NULL,
 action TEXT NOT NULL,
 details TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

class Database:
    def __init__(self, path):
        self.path = path
        with self.connect() as con:
            con.executescript(SCHEMA)

    @contextmanager
    def connect(self):
        con = sqlite3.connect(self.path, timeout=15)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        try:
            yield con
            con.commit()
        except Exception:
            con.rollback()
            raise
        finally:
            con.close()

    def log(self, actor_id, action, details=""):
        with self.connect() as con:
            con.execute("INSERT INTO audit_log(actor_id,action,details) VALUES(?,?,?)",
                        (actor_id, action, details[:1000]))

    def create_giveaway(self, title, description="", winner_count=1):
        token = secrets.token_urlsafe(9)
        with self.connect() as con:
            cur = con.execute(
                "INSERT INTO giveaways(token,title,description,winner_count,status) VALUES(?,?,?,?,'open')",
                (token, title[:120], description[:1000], winner_count))
            return cur.lastrowid, token

    def get_giveaway_by_token(self, token):
        with self.connect() as con:
            return con.execute("SELECT * FROM giveaways WHERE token=?", (token,)).fetchone()

    def join(self, giveaway_id, telegram_id, username, display_name):
        with self.connect() as con:
            g = con.execute("SELECT status FROM giveaways WHERE id=?", (giveaway_id,)).fetchone()
            if not g or g["status"] != "open":
                return None, "closed"
            old = con.execute("SELECT entry_number FROM participants WHERE giveaway_id=? AND telegram_id=?",
                              (giveaway_id, telegram_id)).fetchone()
            if old:
                return old["entry_number"], "existing"
            number = con.execute("SELECT COUNT(*)+1 AS n FROM participants WHERE giveaway_id=?",
                                 (giveaway_id,)).fetchone()["n"]
            con.execute("""INSERT INTO participants
                (giveaway_id,telegram_id,username,display_name,entry_number)
                VALUES(?,?,?,?,?)""",
                (giveaway_id, telegram_id, username, display_name[:120], number))
            return number, "joined"

    def set_status(self, giveaway_id, status):
        with self.connect() as con:
            con.execute("UPDATE giveaways SET status=? WHERE id=?", (status, giveaway_id))
            if status == "closed":
                con.execute("UPDATE giveaways SET closed_at=CURRENT_TIMESTAMP WHERE id=?", (giveaway_id,))

    def participant_count(self, giveaway_id):
        with self.connect() as con:
            return con.execute("SELECT COUNT(*) n FROM participants WHERE giveaway_id=?",
                               (giveaway_id,)).fetchone()["n"]

    def participants(self, giveaway_id):
        with self.connect() as con:
            return con.execute("SELECT * FROM participants WHERE giveaway_id=? ORDER BY entry_number",
                               (giveaway_id,)).fetchall()

    def finish_with_winners(self, giveaway_id, selected_ids):
        with self.connect() as con:
            for place, participant_id in enumerate(selected_ids, 1):
                con.execute("INSERT INTO winners(giveaway_id,participant_id,place) VALUES(?,?,?)",
                            (giveaway_id, participant_id, place))
            con.execute("UPDATE giveaways SET status='finished',finished_at=CURRENT_TIMESTAMP WHERE id=?",
                        (giveaway_id,))
            return con.execute("""SELECT p.* , w.place FROM winners w
                JOIN participants p ON p.id=w.participant_id
                WHERE w.giveaway_id=? ORDER BY w.place""", (giveaway_id,)).fetchall()

    def stats(self):
        with self.connect() as con:
            return {
                "users": con.execute("SELECT COUNT(DISTINCT telegram_id) n FROM participants").fetchone()["n"],
                "entries": con.execute("SELECT COUNT(*) n FROM participants").fetchone()["n"],
                "giveaways": con.execute("SELECT COUNT(*) n FROM giveaways").fetchone()["n"],
                "open": con.execute("SELECT COUNT(*) n FROM giveaways WHERE status='open'").fetchone()["n"],
            }
