"""Wake local workbench tabs on changes. Never send prompts, paths or job data."""
import asyncio
from collections import OrderedDict
import secrets
import threading
import time


class Progress:
    def __init__(self):
        self._lock = threading.Lock()
        self._changes = OrderedDict()
        self._waiting = {}
        self._boot = secrets.token_hex(6)
        self._counter = 0

    def signal(self, key, *, partial=False):
        """May be called by synchronous worker threads. Coalesce streamed tokens."""
        with self._lock:
            now = time.monotonic()
            if partial and key in self._changes and now - self._changes[key][1] < .55:
                return
            self._counter += 1
            self._changes[key] = (self._counter, now)
            self._changes.move_to_end(key)
            if len(self._changes) > 512:
                self._changes.popitem(last=False)
            for event, (loop, keys) in list(self._waiting.items()):
                if key in keys:
                    try:
                        loop.call_soon_threadsafe(event.set)
                    except RuntimeError:
                        self._waiting.pop(event, None)  # Tab already disconnected.

    def _cursor(self, keys):
        return [f"{self._boot}-{self._changes.get(key, (0,))[0]}" for key in keys]

    async def wait(self, keys, after, timeout=12):
        event = asyncio.Event()
        with self._lock:
            current = self._cursor(keys)
            if current != after:
                return current
            # Subscribe under the same lock as the version check to avoid missed updates.
            if len(self._waiting) >= 64:
                return None
            self._waiting[event] = (asyncio.get_running_loop(), keys)
        try:
            await asyncio.wait_for(event.wait(), timeout)
        except asyncio.TimeoutError:
            pass
        finally:
            with self._lock:
                self._waiting.pop(event, None)
                current = self._cursor(keys)
        return current
