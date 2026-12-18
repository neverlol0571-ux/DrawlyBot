import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from drawlybot.db import Database


class DatabaseTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(str(Path(self.tmp.name) / "test.sqlite3"))
        self.gid, self.token = self.db.create_giveaway("Тест")

    def tearDown(self):
        self.tmp.cleanup()

    def test_cloud_snapshot_propagates_scheduled_close_cancellation(self):
        self.db.set_scheduled_close(self.gid, "2026-12-20 16:30:00")
        remote = Database(str(Path(self.tmp.name) / "schedule_remote.sqlite3"))
        remote.merge_cloud_snapshot(self.db.export_cloud_snapshot())
        self.assertEqual(
            remote.get_giveaway_by_id(self.gid)["scheduled_close_at"],
            "2026-12-20 16:30:00",
        )
        with self.db.connect() as con:
            con.execute(
                "UPDATE giveaways SET scheduled_close_at=NULL,close_reminders_sent='' WHERE id=?",
                (self.gid,),
            )
        remote.merge_cloud_snapshot(self.db.export_cloud_snapshot())
        self.assertIsNone(remote.get_giveaway_by_id(self.gid)["scheduled_close_at"])

    def test_cloud_snapshot_merges_giveaway_participants_and_winners(self):
        self.db.remember_user(987654, "winner", "Saved Winner")
        self.db.join(self.gid, 987654, "winner", "Saved Winner")
        participant_id = self.db.participants(self.gid)[0]["id"]
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        self.db.finish_with_winners(self.gid, [participant_id])
        snapshot = self.db.export_cloud_snapshot()

        remote_path = str(Path(self.tmp.name) / "remote.sqlite3")
        remote = Database(remote_path)
        result = remote.merge_cloud_snapshot(snapshot)
        self.assertEqual(result["giveaways"], 1)
        self.assertEqual(result["participants"], 1)
        remote_giveaway = remote.get_giveaway_by_id(self.gid)
        self.assertEqual(remote_giveaway["status"], "finished")
        self.assertEqual(remote.participants(self.gid)[0]["telegram_id"], 987654)
        self.assertEqual(remote.latest(["finished"])["id"], self.gid)
        with remote.connect() as con:
            winners = con.execute("SELECT COUNT(*) n FROM winners WHERE giveaway_id=?", (self.gid,)).fetchone()["n"]
        self.assertEqual(winners, 1)

    def test_cloud_snapshot_resolves_colliding_entry_numbers_without_losing_users(self):
        self.db.join(self.gid, 1001, "first", "First")
        snapshot = self.db.export_cloud_snapshot()
        remote = Database(str(Path(self.tmp.name) / "collision_remote.sqlite3"))
        remote.merge_cloud_snapshot(snapshot)

        giveaway_payload = snapshot["giveaways"][0]["payload"]
        first = giveaway_payload["participants"][0]
        second = dict(first)
        second.update({
            "id": None,
            "telegram_id": 1002,
            "username": "second",
            "display_name": "Second",
            "entry_number": first["entry_number"],
        })
        giveaway_payload["participants"].append(second)
        snapshot["participants"].append({
            "giveaway_id": str(self.gid),
            "telegram_id": 1002,
            "username": "second",
            "display_name": "Second",
            "entry_number": first["entry_number"],
            "created_at": second.get("joined_at"),
            "payload": second,
        })

        remote.merge_cloud_snapshot(snapshot)
        # A real server assigns a unique canonical number to the colliding
        # entry before the next device downloads the snapshot.
        canonical_snapshot = remote.export_cloud_snapshot()
        remote.merge_cloud_snapshot(canonical_snapshot)
        participants = remote.participants(self.gid)
        self.assertEqual({row["telegram_id"] for row in participants}, {1001, 1002})
        self.assertEqual(sorted(row["entry_number"] for row in participants), [1, 2])

    def test_cloud_snapshot_realigns_existing_participant_to_canonical_number(self):
        self.db.join(self.gid, 2001, "first", "First")
        self.db.join(self.gid, 2002, "second", "Second")
        snapshot = self.db.export_cloud_snapshot()
        remote = Database(str(Path(self.tmp.name) / "realign_remote.sqlite3"))
        remote.merge_cloud_snapshot(snapshot)
        remote.join(self.gid, 2003, "local_only", "Local Only")

        with remote.connect() as con:
            con.execute(
                "UPDATE participants SET entry_number=99 WHERE giveaway_id=? AND telegram_id=?",
                (self.gid, 2002),
            )
            con.execute(
                "UPDATE participants SET entry_number=2 WHERE giveaway_id=? AND telegram_id=?",
                (self.gid, 2003),
            )
            con.execute(
                "UPDATE participants SET entry_number=3 WHERE giveaway_id=? AND telegram_id=?",
                (self.gid, 2002),
            )

        remote.merge_cloud_snapshot(snapshot)
        entries = {row["telegram_id"]: row["entry_number"] for row in remote.participants(self.gid)}
        self.assertEqual(entries[2002], 2)
        self.assertEqual(entries[2003], 4)

    def test_user_ban_is_persistent_and_blocks_giveaway_entry(self):
        self.db.remember_user(555001, "target_user", "Target User")
        self.assertTrue(self.db.set_user_banned(555001, True))
        self.db.remember_user(555001, "target_user", "Target User Updated")
        self.assertTrue(self.db.is_user_banned(555001))
        number, status = self.db.join(self.gid, 555001, "target_user", "Target User")
        self.assertIsNone(number)
        self.assertEqual(status, "banned")
        self.assertTrue(self.db.set_user_banned(555001, False))
        self.assertFalse(self.db.is_user_banned(555001))
        number, status = self.db.join(self.gid, 555001, "target_user", "Target User")
        self.assertEqual(status, "joined")
        self.assertEqual(number, 1)

    def test_user_bans_sync_between_devices(self):
        self.db.remember_user(555002, "sync_target", "Sync Target")
        self.db.set_user_banned(555002, True)
        remote = Database(str(Path(self.tmp.name) / "ban_remote.sqlite3"))
        remote.merge_cloud_snapshot(self.db.export_cloud_snapshot())
        self.assertTrue(remote.is_user_banned(555002))
        remote.set_user_banned(555002, False)
        self.db.merge_cloud_snapshot(remote.export_cloud_snapshot())
        self.assertFalse(self.db.is_user_banned(555002))

    def test_database_backup_and_restore_preserve_giveaways_and_participants(self):
        self.db.join(self.gid, 987654, "saved_user", "Saved User")
        backup = Path(self.tmp.name) / "backup.sqlite3"
        size = self.db.backup_to(str(backup))
        self.assertGreater(size, 0)
        self.db.create_giveaway("Temporary giveaway")
        self.db.join(self.gid, 987655, "temporary", "Temporary")
        restored_size = self.db.restore_from(str(backup))
        self.assertGreater(restored_size, 0)
        self.assertEqual(len(self.db.list_giveaways(10)), 1)
        self.assertEqual([p["telegram_id"] for p in self.db.participants(self.gid)], [987654])

    def test_create_giveaway_persists_description_and_winner_count(self):
        giveaway_id, token = self.db.create_giveaway(
            "Большой розыгрыш", description="Описание", winner_count=3
        )
        row = self.db.get_giveaway_by_id(giveaway_id)
        self.assertEqual(row["title"], "Большой розыгрыш")
        self.assertEqual(row["description"], "Описание")
        self.assertEqual(row["winner_count"], 3)
        self.assertEqual(row["status"], "open")

    def test_link_token_resolves(self):
        giveaway = self.db.get_giveaway_by_token(self.token)
        self.assertEqual(giveaway["id"], self.gid)

    def test_duplicate_user_keeps_original_number(self):
        first, status1 = self.db.join(self.gid, 123, "user", "User")
        second, status2 = self.db.join(self.gid, 123, "user", "User")
        self.assertEqual((first, status1), (1, "joined"))
        self.assertEqual((second, status2), (1, "existing"))
        self.assertEqual(self.db.participant_count(self.gid), 1)

    def test_next_user_gets_next_number(self):
        self.db.join(self.gid, 123, "a", "A")
        number, status = self.db.join(self.gid, 456, "b", "B")
        self.assertEqual(number, 2)
        self.assertEqual(status, "joined")

    def test_administrators_cannot_join_even_when_called_directly(self):
        for admin_id in (111, 222):
            number, status = self.db.join(
                self.gid, admin_id, "admin", "Admin",
                excluded_telegram_ids={111, 222},
            )
            self.assertIsNone(number)
            self.assertEqual(status, "admin_forbidden")
        self.assertEqual(self.db.participant_count(self.gid), 0)

    def test_legacy_admin_entries_are_removed_from_unfinished_giveaways(self):
        self.db.join(self.gid, 111, "admin", "Admin")
        self.db.join(self.gid, 123, "user", "User")
        removed = self.db.remove_admin_participants({111, 222})
        self.assertEqual(removed, 1)
        participants = self.db.participants(self.gid)
        self.assertEqual([row["telegram_id"] for row in participants], [123])

    def test_concurrent_duplicate_joins_keep_one_entry_number(self):
        barrier = threading.Barrier(2)
        results = []
        failures = []

        def join():
            try:
                barrier.wait(timeout=3)
                results.append(self.db.join(self.gid, 777, "same", "Same User"))
            except Exception as exc:
                failures.append(exc)

        workers = [threading.Thread(target=join) for _ in range(2)]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=5)

        self.assertFalse(any(worker.is_alive() for worker in workers))
        self.assertEqual(failures, [])
        self.assertEqual(sorted(status for _, status in results), ["existing", "joined"])
        self.assertEqual({number for number, _ in results}, {1})
        self.assertEqual(self.db.participant_count(self.gid), 1)

    def test_concurrent_distinct_joins_receive_unique_sequential_numbers(self):
        barrier = threading.Barrier(8)
        results = []
        failures = []
        result_lock = threading.Lock()

        def join(user_id):
            try:
                barrier.wait(timeout=3)
                result = self.db.join(self.gid, user_id, str(user_id), str(user_id))
                with result_lock:
                    results.append(result)
            except Exception as exc:
                with result_lock:
                    failures.append(exc)

        workers = [
            threading.Thread(target=join, args=(user_id,))
            for user_id in range(1000, 1008)
        ]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join(timeout=8)

        self.assertFalse(any(worker.is_alive() for worker in workers))
        self.assertEqual(failures, [])
        self.assertTrue(all(status == "joined" for _, status in results))
        self.assertEqual(sorted(number for number, _ in results), list(range(1, 9)))
        self.assertEqual(self.db.participant_count(self.gid), 8)

    def test_scheduled_close_is_persisted_only_for_open_giveaway(self):
        self.assertTrue(self.db.set_scheduled_close(self.gid, "2026-12-20 16:30:00"))
        saved = self.db.get_giveaway_by_id(self.gid)
        self.assertEqual(saved["scheduled_close_at"], "2026-12-20 16:30:00")
        self.assertFalse(self.db.set_scheduled_close(999999, "2026-12-20 16:30:00"))
        self.assertTrue(self.db.mark_close_reminder_sent(self.gid, 60))
        self.assertFalse(self.db.mark_close_reminder_sent(self.gid, 60))
        self.assertTrue(self.db.mark_close_reminder_sent(self.gid, 10))

    def test_cancel_scheduled_close_removes_unsent_schedule_notices(self):
        self.assertTrue(self.db.set_scheduled_close(self.gid, "2026-12-20 16:30:00"))
        self.assertTrue(self.db.enqueue_channel_message(
            self.gid, "@public", "schedule_20261220_163000", "Old schedule"
        ))
        self.assertEqual(len(self.db.pending_channel_messages()), 1)
        self.assertTrue(self.db.cancel_scheduled_close(self.gid))
        self.assertIsNone(self.db.get_giveaway_by_id(self.gid)["scheduled_close_at"])
        self.assertEqual(len(self.db.pending_channel_messages()), 0)
        self.assertFalse(self.db.cancel_scheduled_close(self.gid))

    def test_closed_giveaway_rejects_registration(self):
        self.assertTrue(self.db.close_giveaway(self.gid))
        self.assertEqual(self.db.join(self.gid, 999, "x", "X"), (None, "closed"))

    def test_draw_can_only_be_claimed_once(self):
        self.db.close_giveaway(self.gid)
        self.assertTrue(self.db.claim_draw(self.gid))
        self.assertFalse(self.db.claim_draw(self.gid))

    def test_due_draw_is_persisted_for_restart_recovery(self):
        self.db.close_giveaway(self.gid)
        self.assertTrue(self.db.claim_draw(self.gid, 0))
        due = self.db.due_draws()
        self.assertEqual([row["id"] for row in due], [self.gid])

    def test_failed_draw_retry_is_delayed_and_persisted(self):
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        self.assertEqual(len(self.db.due_draws()), 1)
        self.assertTrue(self.db.schedule_draw_retry(self.gid, "temporary failure"))
        giveaway = self.db.get_giveaway_by_token(self.token)
        self.assertEqual(giveaway["draw_attempts"], 1)
        self.assertEqual(giveaway["draw_last_error"], "temporary failure")
        self.assertEqual(len(self.db.due_draws()), 0)

    def test_winner_must_belong_to_giveaway(self):
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        with self.assertRaises(ValueError):
            self.db.finish_with_winners(self.gid, [999999])
        self.assertEqual(self.db.latest(["drawing"])["id"], self.gid)

    def test_winner_cannot_be_recorded_twice(self):
        self.db.join(self.gid, 123, "a", "A")
        participant_id = self.db.participants(self.gid)[0]["id"]
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        with self.assertRaises(ValueError):
            self.db.finish_with_winners(self.gid, [participant_id, participant_id])

    def test_winner_notifications_are_queued_atomically_with_winners(self):
        self.db.remember_user(123, "winner", "Winner")
        self.db.join(self.gid, 123, "winner", "Winner")
        participant_id = self.db.participants(self.gid)[0]["id"]
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        winners = self.db.finish_with_winners(
            self.gid, [participant_id], winner_message="You won!"
        )
        self.assertEqual(len(winners), 1)
        pending = self.db.pending_winner_notifications()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["telegram_id"], 123)
        self.assertEqual(pending[0]["message"], "You won!")
        self.assertTrue(self.db.mark_winner_notification_sent(pending[0]["id"]))
        self.assertEqual(len(self.db.pending_winner_notifications()), 0)

    def test_winner_notification_retry_is_persisted(self):
        self.db.remember_user(123, "winner", "Winner")
        self.db.join(self.gid, 123, "winner", "Winner")
        participant_id = self.db.participants(self.gid)[0]["id"]
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        self.db.finish_with_winners(
            self.gid, [participant_id], winner_message="You won!"
        )
        item = self.db.pending_winner_notifications()[0]
        self.assertTrue(self.db.retry_winner_notification(item["id"], "temporary error", 60))
        with self.db.connect() as conn:
            saved = conn.execute(
                "SELECT attempts,last_error,next_attempt_at FROM winner_notification_outbox WHERE id=?",
                (item["id"],),
            ).fetchone()
        self.assertEqual(saved["attempts"], 1)
        self.assertEqual(saved["last_error"], "temporary error")
        self.assertIsNotNone(saved["next_attempt_at"])
        self.assertEqual(len(self.db.pending_winner_notifications()), 0)

    def test_winner_announcement_is_queued_for_multiple_channels(self):
        self.db.join(self.gid, 123, "winner", "Winner")
        participant_id = self.db.participants(self.gid)[0]["id"]
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        self.db.finish_with_winners(
            self.gid, [participant_id],
            public_chat_ids=["-100111", "@drawly_results", "-100111"],
            public_message="Winner is entry 1",
        )
        pending = self.db.pending_channel_announcements()
        self.assertEqual([row["chat_id"] for row in pending], ["-100111", "@drawly_results"])
        self.assertTrue(self.db.retry_channel_announcement(pending[0]["id"], "temporary error", 60))
        self.assertTrue(self.db.mark_channel_announcement_sent(pending[1]["id"]))

    def test_scheduled_channel_messages_are_durable_and_idempotent(self):
        self.assertTrue(self.db.enqueue_channel_message(self.gid, "@drawly", "reminder_10", "10 minutes left"))
        self.assertFalse(self.db.enqueue_channel_message(self.gid, "@drawly", "reminder_10", "duplicate"))
        pending = self.db.pending_channel_messages()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["message"], "10 minutes left")
        self.assertTrue(self.db.retry_channel_message(pending[0]["id"], "temporary error", 60))
        self.assertEqual(len(self.db.pending_channel_messages()), 0)
        with self.db.connect() as con:
            con.execute("UPDATE channel_message_outbox SET next_attempt_at=datetime('now','-1 second')")
        self.assertEqual(len(self.db.pending_channel_messages()), 1)
        self.assertTrue(self.db.mark_channel_message_sent(pending[0]["id"]))
        self.assertEqual(len(self.db.pending_channel_messages()), 0)

    def test_public_announcement_is_saved_with_winner_result(self):
        self.db.join(self.gid, 123, "winner", "Winner")
        participant_id = self.db.participants(self.gid)[0]["id"]
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        self.db.finish_with_winners(
            self.gid, [participant_id],
            public_chat_id="@drawly_results",
            public_message="Winner is entry 1",
        )
        pending = self.db.pending_public_announcements()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["chat_id"], "@drawly_results")
        self.assertEqual(pending[0]["message"], "Winner is entry 1")

    def test_public_announcement_retry_and_sent_state_persist(self):
        self.db.join(self.gid, 123, "winner", "Winner")
        participant_id = self.db.participants(self.gid)[0]["id"]
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        self.db.finish_with_winners(
            self.gid, [participant_id],
            public_chat_id="@drawly_results",
            public_message="Result",
        )
        item = self.db.pending_public_announcements()[0]
        self.assertTrue(self.db.retry_public_announcement(item["id"], "temporary error"))
        with self.db.connect() as conn:
            saved = conn.execute(
                "SELECT attempts,last_error FROM public_announcement_outbox WHERE id=?",
                (item["id"],),
            ).fetchone()
            conn.execute(
                "UPDATE public_announcement_outbox SET next_attempt_at=datetime('now','-1 second') WHERE id=?",
                (item["id"],),
            )
        self.assertEqual(saved["attempts"], 1)
        self.assertEqual(saved["last_error"], "temporary error")
        self.assertEqual(len(self.db.pending_public_announcements()), 1)
        self.assertTrue(self.db.mark_public_announcement_sent(item["id"]))
        self.assertEqual(len(self.db.pending_public_announcements()), 0)

    def test_empty_draw_finishes_only_once(self):
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        self.assertTrue(self.db.finish_empty(self.gid))
        self.assertFalse(self.db.finish_empty(self.gid))
        self.assertIsNone(self.db.latest(["drawing"]))

    def test_legacy_database_is_migrated(self):
        legacy_path = str(Path(self.tmp.name) / "legacy.sqlite3")
        con = sqlite3.connect(legacy_path)
        con.execute("""CREATE TABLE giveaways (
            id INTEGER PRIMARY KEY AUTOINCREMENT, token TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL, description TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL, winner_count INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, closed_at TEXT,
            finished_at TEXT, draw_started_at TEXT, draw_due_at TEXT
        )""")
        con.execute("""INSERT INTO giveaways(token,title,status,draw_started_at)
            VALUES('legacy-token','Legacy','drawing',CURRENT_TIMESTAMP)""")
        con.commit()
        con.close()

        migrated = Database(legacy_path)
        with migrated.connect() as conn:
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(giveaways)")}
            row = conn.execute("SELECT * FROM giveaways WHERE token='legacy-token'").fetchone()
        self.assertTrue({"draw_attempts", "draw_next_attempt_at", "draw_last_error"} <= columns)
        self.assertIsNotNone(row["draw_due_at"])
        self.assertEqual(row["draw_attempts"], 0)

    def test_public_announcement_is_queued_atomically_with_winners(self):
        self.db.join(self.gid, 123, "winner", "Winner")
        participant_id = self.db.participants(self.gid)[0]["id"]
        self.db.close_giveaway(self.gid)
        self.db.claim_draw(self.gid, 0)
        winners = self.db.finish_with_winners(
            self.gid, [participant_id], public_chat_id="@results",
            public_message="Draw complete"
        )
        self.assertEqual(len(winners), 1)
        pending = self.db.pending_public_announcements()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0]["chat_id"], "@results")
        self.assertEqual(pending[0]["message"], "Draw complete")
        self.assertTrue(self.db.mark_public_announcement_sent(pending[0]["id"]))
        self.assertEqual(len(self.db.pending_public_announcements()), 0)

    def test_public_announcement_retry_is_persisted(self):
        with self.db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO public_announcement_outbox(giveaway_id,chat_id,message) VALUES(?,?,?)",
                (self.gid, "@results", "Retry me")
            )
            announcement_id = cur.lastrowid
        self.assertTrue(self.db.retry_public_announcement(announcement_id, "temporary error"))
        with self.db.connect() as conn:
            row = conn.execute(
                "SELECT attempts,last_error,next_attempt_at FROM public_announcement_outbox WHERE id=?",
                (announcement_id,)
            ).fetchone()
        self.assertEqual(row["attempts"], 1)
        self.assertEqual(row["last_error"], "temporary error")
        self.assertIsNotNone(row["next_attempt_at"])
        self.assertEqual(len(self.db.pending_public_announcements()), 0)

    def test_broadcast_targets_are_users_who_started_bot(self):
        self.db.remember_user(101, "first", "First")
        self.db.remember_user(202, "second", "Second")
        self.db.set_user_blocked(202)
        self.assertEqual([r["telegram_id"] for r in self.db.broadcast_targets()], [101])

    def test_list_giveaways_returns_recent_rows_with_participant_counts(self):
        self.db.join(self.gid, 101, "first", "First")
        self.db.create_giveaway("Second")
        rows = self.db.list_giveaways(10)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["title"], "Second")
        self.assertEqual(rows[1]["title"], "Тест")
        self.assertEqual(rows[1]["participant_count"], 1)

    def test_get_giveaway_by_id_returns_exact_giveaway(self):
        found = self.db.get_giveaway_by_id(self.gid)
        self.assertEqual(found["title"], "Тест")
        self.assertIsNone(self.db.get_giveaway_by_id(999999))

    def test_giveaway_persists_participation_rules_and_creator(self):
        gid, _ = self.db.create_giveaway(
            "С подпиской", "Описание", 2, 2, ["@channel_a", "@channel_b"], 111, "owner"
        )
        giveaway = self.db.get_giveaway_by_id(gid)
        self.assertEqual(giveaway["participation_mode"], 2)
        self.assertEqual(giveaway["required_channels_json"], '["@channel_a", "@channel_b"]')
        self.assertEqual(giveaway["organizer_id"], 111)
        self.assertEqual(giveaway["organizer_username"], "owner")

    def test_cloud_snapshot_preserves_giveaway_mode_and_organizer(self):
        gid, _ = self.db.create_giveaway(
            "Cloud rules", "", 1, 2, ["@news"], 222, "customer"
        )
        remote = Database(str(Path(self.tmp.name) / "rules_remote.sqlite3"))
        remote.merge_cloud_snapshot(self.db.export_cloud_snapshot())
        copied = remote.get_giveaway_by_id(gid)
        self.assertEqual(copied["participation_mode"], 2)
        self.assertEqual(copied["required_channels_json"], '["@news"]')
        self.assertEqual(copied["organizer_id"], 222)
        self.assertEqual(copied["organizer_username"], "customer")

    def test_stats_count_registered_users_and_activity(self):
        self.db.remember_user(101, "first", "First")
        self.db.remember_user(202, "second", "Second")
        self.db.join(self.gid, 101, "first", "First")
        stats = self.db.stats()
        self.assertEqual(stats["users"], 2)
        self.assertEqual(stats["entries"], 1)
        self.assertEqual(stats["active"], 2)


if __name__ == "__main__":
    unittest.main()
