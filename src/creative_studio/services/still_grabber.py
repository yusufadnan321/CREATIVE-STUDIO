"""Background decoding of single preview frames (pause, scrubbing, still images).

One worker thread; only the most recent request matters (older ones are skipped), and
recent results are cached so stepping back and forth is instant.
"""

from __future__ import annotations

import logging
import threading
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

from creative_studio.media.preview import Frame

log = logging.getLogger(__name__)

STILL_CACHE_SIZE = 24


StillKey = tuple[str, float, tuple[int, int]]


class StillGrabber:
    """Decodes single frames on one background thread; only the latest request matters."""

    def __init__(self, grab: Callable[[Path, float, tuple[int, int]], Frame | None],
                 cache_size: int = STILL_CACHE_SIZE) -> None:
        self._grab = grab
        self._cache: OrderedDict[StillKey, Frame | None] = OrderedDict()
        self._cache_size = cache_size
        self._cond = threading.Condition()
        self._wanted: tuple[StillKey, Path, float, tuple[int, int]] | None = None
        self._ready: tuple[StillKey, Frame | None] | None = None
        self._busy = False
        self._closed = False
        self._thread = threading.Thread(target=self._run, name="preview-still", daemon=True)
        self._thread.start()

    @staticmethod
    def key(path: Path, time_s: float, size: tuple[int, int]) -> StillKey:
        return str(path), round(time_s, 3), size

    def request(self, path: Path, time_s: float, size: tuple[int, int]) -> tuple[bool, Frame | None]:
        """(True, frame) if cached; otherwise (False, None) and the frame is decoded."""
        key = self.key(path, time_s, size)
        with self._cond:
            if key in self._cache:
                self._cache.move_to_end(key)
                self._wanted = None
                self._ready = None
                return True, self._cache[key]
            self._wanted = (key, path, time_s, size)
            self._ready = None
            self._cond.notify()
        return False, None

    def cancel(self) -> None:
        with self._cond:
            self._wanted = None
            self._ready = None

    def poll(self) -> tuple[StillKey, Frame | None] | None:
        with self._cond:
            ready, self._ready = self._ready, None
            return ready

    @property
    def pending(self) -> bool:
        with self._cond:
            return self._wanted is not None or self._busy or self._ready is not None

    def close(self) -> None:
        with self._cond:
            self._closed = True
            self._cond.notify()
        self._thread.join(timeout=2)

    def _run(self) -> None:
        while True:
            with self._cond:
                while self._wanted is None and not self._closed:
                    self._cond.wait()
                if self._closed:
                    return
                key, path, time_s, size = self._wanted
                self._busy = True
            try:
                frame = self._grab(path, time_s, size)
            except Exception:
                log.exception("Preview frame decode failed")
                frame = None
            with self._cond:
                self._busy = False
                self._cache[key] = frame
                while len(self._cache) > self._cache_size:
                    self._cache.popitem(last=False)
                if self._wanted is not None and self._wanted[0] == key:
                    self._wanted = None
                    self._ready = (key, frame)
