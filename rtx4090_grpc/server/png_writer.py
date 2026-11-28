"""Encode RGB snapshots while the Kit thread reads the remaining annotations."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from PIL import Image


@contextmanager
def png_writer(view_count):
    workers = min(4, view_count)
    pending = deque()
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rtx-png") as pool:
        def save(rgb, path):
            if len(pending) == workers:
                pending.popleft().result()
            # The caller owns the CPU buffer. No renderer APIs run on these threads.
            pending.append(pool.submit(_encode, rgb, path))

        yield save
        for future in pending:
            future.result()


def _encode(rgb, path):
    Image.fromarray(rgb).save(path)
