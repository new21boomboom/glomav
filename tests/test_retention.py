import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from api import retention, store


class RetentionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "retention.sqlite"
        self.old_db = os.environ.get("FINBOARD_DB")
        os.environ["FINBOARD_DB"] = str(self.db_path)
        store.init()

    def tearDown(self):
        if self.old_db is None:
            os.environ.pop("FINBOARD_DB", None)
        else:
            os.environ["FINBOARD_DB"] = self.old_db
        self.temp.cleanup()

    def add_event(self, kind, stamp, fingerprint):
        with store.session() as db:
            cur = db.execute(
                "INSERT INTO events(fingerprint,title,stamp,source,url,kind,topic,seen) VALUES(?,?,?,?,?,?,?,?)",
                (fingerprint, fingerprint, stamp, "test", "https://example.com", kind, "test", store.now()),
            )
            event_id = cur.lastrowid
            if kind in ("official", "media"):
                db.execute("INSERT INTO research_pages(event,checked,excerpt) VALUES(?,?,?)", (event_id, store.now(), "excerpt"))
            return event_id

    def test_prunes_only_news_older_than_seven_days_and_related_pages(self):
        old_utc = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
        old_offset = (datetime.now(timezone(timedelta(hours=8))) - timedelta(days=9)).isoformat()
        recent = (datetime.now(timezone.utc) - timedelta(days=6)).isoformat()
        old_news = self.add_event("media", old_utc, "old-media")
        old_official = self.add_event("official", old_offset, "old-official")
        recent_news = self.add_event("media", recent, "recent-media")
        old_calendar = self.add_event("calendar", old_utc, "old-calendar")

        self.assertEqual(retention.prune_old_news(), 2)
        with store.session() as db:
            remaining = {row["fingerprint"] for row in db.execute("SELECT fingerprint FROM events")}
            pages = {row["event"] for row in db.execute("SELECT event FROM research_pages")}
        self.assertEqual(remaining, {"recent-media", "old-calendar"})
        self.assertEqual(pages, {recent_news})
        self.assertIn("recent-media", remaining)
        self.assertIn("old-calendar", remaining)

    def test_uses_news_timezone_rules_and_keeps_exact_cutoff(self):
        now = datetime(2026, 11, 30, 12, tzinfo=timezone.utc)
        cutoff = now - timedelta(days=7)
        # Naive timestamps follow the application rule (UTC+8), including dates.
        old_naive = (cutoff - timedelta(hours=9)).astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None).isoformat()
        exact = cutoff.isoformat()
        old_id = self.add_event("media", old_naive, "old-naive")
        keep_id = self.add_event("official", exact, "exact-cutoff")
        self.assertEqual(retention.prune_old_news(now=now), 1)
        with store.session() as db:
            remaining = {row["id"] for row in db.execute("SELECT id FROM events")}
        self.assertNotIn(old_id, remaining)
        self.assertIn(keep_id, remaining)

    def test_days_must_be_positive_integer(self):
        for invalid in (0, -1, True, "7"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                retention.prune_old_news(invalid)


if __name__ == "__main__":
    unittest.main()

