"""Encode RGB snapshots while the Kit thread reads the remaining annotations."""

from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager
import time

from PIL import Image


@contextmanager
def frame_writer(view_count):
    """Bound the number of independent CPU frames being encoded concurrently."""
    workers = min(4, view_count)
    pending = set()

    def write(writer, args):
        writer(*args)
        return time.monotonic(), time.time()

    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="rtx-encode") as pool:
        def submit(writer, *args):
            if len(pending) == workers:
                finished, _ = wait(pending, return_when=FIRST_COMPLETED)
                for future in finished:
                    future.result()
                pending.difference_update(finished)
            future = pool.submit(write, writer, args)
            pending.add(future)
            return future

        yield submit
        for future in pending:
            future.result()


def encode_png(rgb, path):
    Image.fromarray(rgb).save(path)


@contextmanager
def png_writer(view_count):
    with frame_writer(view_count) as submit:
        yield lambda rgb, path: submit(encode_png, rgb, path)
