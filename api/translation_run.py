"""Coordinate scheduled and manual news-title translation."""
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
KEY = 'manual_translation_run'


def acquire():
    path = Path(os.getenv('FINBOARD_DB', '/var/lib/finboard/board.sqlite')).resolve()
    handle = path.with_name(path.name + '.translation.lock').open('a+b')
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


def status():
    lock = acquire()
    if lock is None:
        return {'busy': True, 'run': read()}
    with lock:
        state = read()
        if state.get('status') == 'running':
            state = {**state, 'status': 'interrupted', 'finished': store.now()}
            save(state)
        return {'busy': False, 'run': state}


def manual(lock, state):
    with lock:
        try:
            from .worker import translate_events
            results = translate_events(force=True)
            results = results or {}
            successes = sum(item.get('status') in ('success', 'no_work') for item in results.values())
            final = 'succeeded' if successes == 2 else 'partial' if successes or any(item.get('status') == 'partial' for item in results.values()) else 'failed'
            save({**state, 'status': final, 'finished': store.now(), 'results': results})
        except Exception as exc:
            log.exception('Manual title translation failed')
            save({**state, 'status': 'failed', 'finished': store.now(),
                  'error': f'{type(exc).__name__}: {str(exc)[:200]}'})


def scheduled():
    from .worker import translate_events

    lock = acquire()
    if lock is None:
        log.info('Title translation already running; skipping this invocation')
        return
    with lock:
        translate_events()
