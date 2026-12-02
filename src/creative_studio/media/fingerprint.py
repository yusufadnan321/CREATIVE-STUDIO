"""Cheap, stable file fingerprints for recognising media that moved or changed.

Hashing whole video files would take far too long, so the fingerprint combines the
file size with SHA-1 of the first and last 1 MiB. Renaming or moving a file keeps
its fingerprint; editing or re-encoding it changes the fingerprint.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

CHUNK = 1024 * 1024


def file_fingerprint(path: Path) -> str:
    """Raises OSError if the file cannot be read."""
    size = path.stat().st_size
    digest = hashlib.sha1(str(size).encode())
    with path.open("rb") as fh:
        digest.update(fh.read(CHUNK))
        if size > 2 * CHUNK:
            fh.seek(-CHUNK, 2)
            digest.update(fh.read(CHUNK))
        elif size > CHUNK:
            digest.update(fh.read())
    return f"{size}:{digest.hexdigest()}"
