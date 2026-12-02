"""Bound event/news storage while retaining archived report snapshots."""

import datetime as dt
import logging
from . import store
from .news import event_time

log = logging.getLogger(__name__)


def prune_old_news(days=7, now=None, official_days=30):
    """Keep media headlines for ``days`` and official releases for ``official_days``."""
    if type(days) is not int or days < 1:
        raise ValueError("days must be a positive integer")
    if type(official_days) is not int or official_days < 1:
        raise ValueError("official_days must be a positive integer")
    now = now or dt.datetime.now(dt.timezone.utc)
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    media_cutoff = now - dt.timedelta(days=days)
    official_cutoff = now - dt.timedelta(days=official_days)
    with store.session() as db:
        # Serialize selection and deletion against collectors and other cleanup runs.
        db.execute('BEGIN IMMEDIATE')
        rows = db.execute(
            "SELECT id, stamp, kind FROM events WHERE kind IN ('official','media')"
        ).fetchall()
        ids = [row['id'] for row in rows
               if (stamp := event_time(row['stamp'])) is not None
               and stamp < (official_cutoff if row['kind'] == 'official' else media_cutoff)]
        if ids:
            db.executemany('DELETE FROM research_pages WHERE event=?', ((event_id,) for event_id in ids))
            db.executemany('DELETE FROM events WHERE id=?', ((event_id,) for event_id in ids))
    if ids:
        log.info("retention: deleted %d old events (media >%d days, official >%d days)",
                 len(ids), days, official_days)
    return len(ids)
