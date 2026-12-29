"""One private, last known-good snapshot. No external storage or network."""

import os
import sqlite3
from contextlib import closing
from pathlib import Path


def snapshot(source, dest):
    temp = dest.with_suffix(".next")
    with (
        closing(sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)) as src,
        closing(sqlite3.connect(temp)) as dst,
    ):
        src.backup(dst, pages=128)
        dst.execute("PRAGMA journal_mode=DELETE")
        if dst.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise RuntimeError("Backup integrity check failed")
    os.chmod(temp, 0o600)
    os.replace(temp, dest)


def periodic():
    import time

    folder = Path(os.environ["STATE_DIRECTORY"])
    dest = folder / "snapshot.db"
    if not dest.exists() or time.time() - dest.stat().st_mtime > 86400:
        snapshot(folder / "life.db", dest)
