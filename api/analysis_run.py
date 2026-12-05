"""Coordinate manual and scheduled research across processes."""
import errno
import json
import logging
import os
from pathlib import Path

from . import store

if os.name == 'nt':
    import msvcrt
else:
    import fcntl

log = logging.getLogger(__name__)
KEY = 'manual_analysis_run'


def acquire():
    path = Path(os.getenv('FINBOARD_DB', '/var/lib/finboard/board.sqlite')).resolve()
    handle = path.with_name(path.name + '.analysis.lock').open('a+b')
    try:
        if os.name == 'nt':
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        handle.close()
        if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return None
        raise
    return handle


def save(state):
    with store.session() as db:
        store.set_setting(db, KEY, store.dumps(state))


def read():
    with store.session() as db:
        return json.loads(store.setting(db, KEY, '{}'))


def interrupt_stale(state):
    if state.get('status') == 'running':
        state = {**state, 'status': 'interrupted', 'finished': store.now()}
        save(state)
    return state


def status():
    lock = acquire()
    if lock is None:
        return {'busy': True, 'run': read()}
    with lock:
        return {'busy': False, 'run': interrupt_stale(read())}


def latest_checks():
    with store.session() as db:
        return {lang: db.execute('SELECT id, stamp, status, detail, model_usage FROM checks WHERE lang=? '
                                 'ORDER BY id DESC LIMIT 1', (lang,)).fetchone() for lang in ('zh', 'en')}


def manual(lock, state):
    with lock:
        results = {lang: {'status': 'failed'} for lang in ('zh', 'en')}
        try:
            from .engine import analyse_both
            before = latest_checks()
            try:
                analyse_both(force=True)
            except Exception:
                log.exception('Manual analysis failed')
            for lang, row in latest_checks().items():
                if row and (not before[lang] or row['id'] > before[lang]['id']):
                    results[lang] = {k: row[k] for k in ('status', 'stamp', 'detail')}
        except Exception:
            log.exception('Could not read manual analysis results')
        finally:
            successes = sum(result['status'] == 'ai' for result in results.values())
            save({**state, 'status': ('failed', 'partial', 'succeeded')[successes],
                  'finished': store.now(), 'results': results})


def scheduled(force=False):
    from .engine import analyse_both

    lock = acquire()
    if lock is None:
        log.info('Analysis already running; skipping this invocation')
        return
    with lock:
        interrupt_stale(read())
        analyse_both(force)
