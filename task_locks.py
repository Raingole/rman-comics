"""Cross-process task coordination for a single shared data volume."""

import fcntl
import functools
import os
import threading

_leaders = []


def _lock(name):
    path = os.path.join(os.environ.get("DATA_DIR", "/data"), ".task-" + name + ".lock")
    f = open(path, "a")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        f.close()
        return None
    except BaseException:
        f.close()
        raise
    return f


def start_singleton(name, fn):
    f = _lock(name)
    if f is None:
        return False
    _leaders.append(f)
    threading.Thread(target=fn, daemon=True, name=name).start()
    return True


def exclusive_task(name):
    def decorate(fn):
        @functools.wraps(fn)
        def wrapped(*args, **kwargs):
            f = _lock(name)
            if f is None:
                return None
            try:
                return fn(*args, **kwargs)
            finally:
                f.close()

        return wrapped

    return decorate
