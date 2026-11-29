"""Bounded walkthrough files and single byte ranges for browser playback."""

from contextlib import suppress
import os
import re
import stat


TASK_ID_RE = re.compile(r"[A-Z][A-Z0-9]*-[0-9]+\Z")
VIDEO_NAME = "walkthrough.webm"
PENDING_VIDEO = "walkthrough.pending.webm"
VIDEO_LIMIT = 12 * 1024 * 1024
VIDEO_KEEP = 30
WEBM_HEADER = b"\x1a\x45\xdf\xa3"


def open_video(directory, issue, name=VIDEO_NAME):
    if not TASK_ID_RE.fullmatch(issue):
        raise ValueError("Invalid task ID.")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    runs = os.open(directory / "runs", flags)
    try:
        task = os.open(issue, flags, dir_fd=runs)
        try:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=task)
        finally:
            os.close(task)
    finally:
        os.close(runs)
    stream = os.fdopen(fd, "rb")
    try:
        info = os.fstat(stream.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or not len(WEBM_HEADER) < info.st_size <= VIDEO_LIMIT
                or stream.read(len(WEBM_HEADER)) != WEBM_HEADER):
            raise ValueError("Expected a Playwright WebM of at most 12 MiB.")
        stream.seek(0)
        return stream, info.st_size
    except BaseException:
        stream.close()
        raise


def prune_videos(directory, *, startup=False):
    runs = directory / "runs"
    if runs.is_symlink() or not runs.is_dir():
        return
    videos = []
    for task in runs.iterdir():
        if not TASK_ID_RE.fullmatch(task.name) or task.is_symlink() or not task.is_dir():
            continue
        if startup:
            with suppress(OSError):
                (task / PENDING_VIDEO).unlink(missing_ok=True)
        path = task / VIDEO_NAME
        with suppress(OSError):
            videos.append((path.lstat().st_mtime, path))
    for _, path in sorted(videos, reverse=True)[VIDEO_KEEP:]:
        with suppress(OSError):
            path.unlink(missing_ok=True)


def byte_range(header, size):
    match = re.fullmatch(r"bytes=([0-9]{0,20})-([0-9]{0,20})", header)
    if not match or not any(match.groups()):
        raise ValueError("Invalid byte range.")
    first, last = match.groups()
    start = int(first) if first else max(0, size - int(last))
    end = min(int(last), size - 1) if first and last else size - 1
    if start > end:
        raise ValueError("Byte range outside the video.")
    return start, end
