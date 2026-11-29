"""Encode RGB snapshots while the Kit thread reads the remaining annotations."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

from PIL import Image


@contextmanager
def frame_writer(view_count):
    """Bound the number of independent CPU frames being encoded concurrently."""
    workers = min(4, view_count)
    pending = deque()
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rtx-encode") as pool:
        def submit(writer, *args):
            if len(pending) == workers:
                pending.popleft().result()
            pending.append(pool.submit(writer, *args))

        yield submit
        for future in pending:
            future.result()


def encode_png(rgb, path):
    Image.fromarray(rgb).save(path)


@contextmanager
def png_writer(view_count):
    with frame_writer(view_count) as submit:
        yield lambda rgb, path: submit(encode_png, rgb, path)
