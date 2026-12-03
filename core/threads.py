"""
threads.py

How many threads the tracking may use, and the few ways it uses them. The answers are the same
whatever the number: the work is only shared out, never done differently.

- set_limit(n): the most threads to use (about: the decoder's and OpenCV's own count too).
- ahead: reads a sequence's frames in order on one thread and prepares the next few on others.
- gaussian: cv2.GaussianBlur, with a large blur shared out (OpenCV does one on a single thread).
- each: a plain parallel map.

No GUI here. Author: Isam Balghari
"""

import os
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import cv2
import numpy as np

MOST_WORKERS = 8          # More than this gives nothing: the next frame waits for the one before
SPLIT_FROM = 4_000_000    # Kernel length times pixels from which a blur is shared out (about 0.7 ms)
_ONE = np.ones((1, 1), np.float32)

_lock = threading.Lock()
_limit = os.cpu_count() or 1
_pools: dict = {}         # Name -> executor. "task" work may use "blur" work, never the other way round


def set_limit(n: int) -> None:
    """The most threads to use from now on. Call it between runs, not during one."""
    global _limit
    with _lock:
        _limit = max(1, int(n))
        old = list(_pools.values())
        _pools.clear()
    for pool in old:
        pool.shutdown(wait=False)
    cv2.setNumThreads(max(1, _limit // 4))


def limit() -> int:
    return _limit


def decoders() -> int:
    """The video decoder's share."""
    return max(1, min(8, _limit // 4))


def workers() -> int:
    """This module's share: 0 means everything runs on the calling thread."""
    return 0 if _limit == 1 else max(1, min(MOST_WORKERS, _limit - decoders() - max(1, _limit // 4)))


def _pool(name: str) -> ThreadPoolExecutor:
    with _lock:
        if name not in _pools:
            _pools[name] = ThreadPoolExecutor(max(1, workers()), thread_name_prefix=f"tracking {name}")
        return _pools[name]


def submit(work, *args):
    """Runs work(*args) beside the caller: a future. At once, on this thread, with a limit of 1."""
    if workers() == 0:
        return _Done(work(*args))
    return _pool("task").submit(work, *args)


class _Done:
    def __init__(self, value) -> None:
        self.value = value

    def result(self):
        return self.value


def each(work, items) -> list:
    """[work(item) for item in items], shared out."""
    if workers() < 2:
        return [work(item) for item in items]
    return list(_pool("task").map(work, items))


def ahead(frames, indices, work):
    """Yields (index, work(index, frame)) for each of `indices`, in order. One thread reads the frames (a video
    reader is not thread-safe), others do the work on the next few while the caller has this one. Use
    it in `with contextlib.closing(...)`: once closed, nothing reads `frames` any more."""
    indices = [int(i) for i in indices]
    count = workers()
    if count == 0:
        for i in indices:
            yield i, work(i, np.asarray(frames[i]))
        return
    reading = ThreadPoolExecutor(1, thread_name_prefix="tracking reader")
    working = ThreadPoolExecutor(count, thread_name_prefix="tracking frames")
    waiting: deque = deque()
    todo = iter(indices)

    def start() -> None:
        i = next(todo, None)
        if i is not None:
            frame = reading.submit(lambda: np.asarray(frames[i]))
            waiting.append((i, working.submit(lambda: work(i, frame.result()))))

    try:
        for _ in range(count + 2):
            start()
        while waiting:
            i, result = waiting.popleft()
            start()
            yield i, result.result()
    finally:
        # The reads not begun are cancelled after the work that waits for them, or that work would fail
        working.shutdown(wait=False, cancel_futures=True)
        reading.shutdown(wait=True)
        working.shutdown(wait=True)


def gaussian(image, sigma: float) -> np.ndarray:
    """cv2.GaussianBlur(image, (0, 0), sigma) of a float32 picture, to the last bit. A large one is shared
    out: rows blurred along in bands, then columns blurred down in bands."""
    size = int(round(sigma * 8 + 1)) | 1     # OpenCV's own choice for floats
    bands = min(4, workers())
    if bands < 2 or image.dtype != np.float32 or image.ndim != 2 or image.size * size < SPLIT_FROM:
        return cv2.GaussianBlur(image, (0, 0), sigma)
    kernel = cv2.getGaussianKernel(size, sigma, cv2.CV_32F)
    h, w = image.shape
    along, out = np.empty_like(image), np.empty_like(image)

    def rows(i: int) -> None:
        part = slice(h * i // bands, h * (i + 1) // bands)
        along[part] = cv2.sepFilter2D(image[part], -1, kernel, _ONE)

    def columns(i: int) -> None:
        part = slice(w * i // bands, w * (i + 1) // bands)
        out[:, part] = cv2.sepFilter2D(along[:, part], -1, _ONE, kernel)

    pool = _pool("blur")
    for step in (rows, columns):
        others = [pool.submit(step, i) for i in range(1, bands)]
        step(0)
        for other in others:
            other.result()
    return out
