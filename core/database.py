"""SQLite persistence. All SQL is parameterised; connections are short-lived (thread-safe)."""
from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterator, List, Optional

from .errors import AppError, DatabaseError, DuplicateSerialError, RecordNotFoundError, storage_error_from_oserror

log = logging.getLogger(__name__)

SCHEMA_VERSION = 1
COLUMNS = (
    "id", "serial_number", "video_name", "video_filename", "video_path",
    "date_added", "date_modified", "file_size", "file_format",
)
UPDATABLE = {"video_name", "video_filename", "video_path", "file_size", "file_format", "date_modified"}

# serial_number is TEXT (never an integer) and UNIQUE. NOCASE makes "ab1" and "AB1" the same
# record, which is also required because Windows folder names are case-insensitive.
SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    serial_number  TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    video_name     TEXT    NOT NULL,
    video_filename TEXT    NOT NULL,
    video_path     TEXT    NOT NULL,
    date_added     TEXT    NOT NULL,
    date_modified  TEXT    NOT NULL,
    file_size      INTEGER NOT NULL DEFAULT 0,
    file_format    TEXT    NOT NULL
);
"""


def now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


@dataclass(frozen=True)
class VideoRecord:
    id: int
    serial_number: str
    video_name: str
    video_filename: str
    video_path: str       # path relative to the library folder, '/' separated
    date_added: str
    date_modified: str
    file_size: int
    file_format: str


def _row(row: sqlite3.Row) -> VideoRecord:
    return VideoRecord(*(row[c] for c in COLUMNS))


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


class Database:
    def __init__(self, db_path):
        self.path = Path(db_path)

    # -- plumbing ---------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    @contextmanager
    def _session(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        try:
            conn = self._connect()
        except sqlite3.Error as exc:
            log.exception("Cannot open database %s", self.path)
            raise DatabaseError("The database could not be opened.", detail=repr(exc)) from exc
        try:
            yield conn
            if write:
                conn.commit()
        except sqlite3.Error as exc:
            conn.rollback()
            log.exception("Database error")
            raise DatabaseError(
                "A database error occurred. If this keeps happening, restore a backup in Settings.",
                detail=repr(exc),
            ) from exc
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    # -- lifecycle --------------------------------------------------------
    def initialize(self) -> None:
        """Create the database file and schema on first launch (idempotent)."""
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise storage_error_from_oserror(exc, "create the database folder") from exc
        with self._session(write=True) as conn:
            conn.executescript(SCHEMA)
            conn.execute(f"PRAGMA user_version = {int(SCHEMA_VERSION)}")
        log.info("Database ready at %s (%d records)", self.path, self.count())

    # -- queries ----------------------------------------------------------
    def count(self) -> int:
        with self._session() as conn:
            return conn.execute("SELECT COUNT(*) FROM videos").fetchone()[0]

    def get_by_serial(self, serial: str) -> Optional[VideoRecord]:
        with self._session() as conn:
            row = conn.execute("SELECT * FROM videos WHERE serial_number = ?", (serial,)).fetchone()
        return _row(row) if row else None

    def list_all(self) -> List[VideoRecord]:
        with self._session() as conn:
            rows = conn.execute("SELECT * FROM videos ORDER BY serial_number COLLATE NOCASE").fetchall()
        return [_row(r) for r in rows]

    def search(self, query: str) -> List[VideoRecord]:
        query = (query or "").strip()
        if not query:
            return self.list_all()
        pattern = f"%{_like_escape(query)}%"
        with self._session() as conn:
            rows = conn.execute(
                "SELECT * FROM videos WHERE serial_number LIKE ? ESCAPE '\\' "
                "OR video_name LIKE ? ESCAPE '\\' OR video_filename LIKE ? ESCAPE '\\' "
                "ORDER BY serial_number COLLATE NOCASE",
                (pattern, pattern, pattern),
            ).fetchall()
        return [_row(r) for r in rows]

    # -- writes -----------------------------------------------------------
    def insert(self, *, serial_number: str, video_name: str, video_filename: str,
               video_path: str, file_size: int, file_format: str) -> VideoRecord:
        stamp = now_iso()
        with self._session(write=True) as conn:
            try:
                conn.execute(
                    "INSERT INTO videos (serial_number, video_name, video_filename, video_path, "
                    "date_added, date_modified, file_size, file_format) VALUES (?,?,?,?,?,?,?,?)",
                    (serial_number, video_name, video_filename, video_path, stamp, stamp, int(file_size), file_format),
                )
            except sqlite3.IntegrityError as exc:
                if "UNIQUE" in str(exc).upper():
                    raise DuplicateSerialError(serial_number) from exc
                raise
        record = self.get_by_serial(serial_number)
        assert record is not None
        return record

    def update(self, serial_number: str, /, **fields) -> VideoRecord:
        unknown = set(fields) - UPDATABLE
        if unknown:
            raise ValueError(f"Cannot update column(s): {sorted(unknown)}")
        fields.setdefault("date_modified", now_iso())
        assignments = ", ".join(f"{col} = ?" for col in fields)  # column names come from the whitelist
        with self._session(write=True) as conn:
            cur = conn.execute(f"UPDATE videos SET {assignments} WHERE serial_number = ?",
                               (*fields.values(), serial_number))
            if cur.rowcount == 0:
                raise RecordNotFoundError(f"S.No {serial_number} is not registered.")
        record = self.get_by_serial(serial_number)
        assert record is not None
        return record

    def delete(self, serial_number: str) -> bool:
        with self._session(write=True) as conn:
            cur = conn.execute("DELETE FROM videos WHERE serial_number = ?", (serial_number,))
            return cur.rowcount > 0

    # -- backup / restore -------------------------------------------------
    def backup_to(self, dest) -> Path:
        dest = Path(dest)
        tmp = dest.with_name(dest.name + ".tmp")
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            src = self._connect()
            try:
                dst = sqlite3.connect(str(tmp))
                try:
                    src.backup(dst)
                finally:
                    dst.close()
            finally:
                src.close()
            os.replace(tmp, dest)
        except sqlite3.Error as exc:
            raise DatabaseError("The database backup could not be created.", detail=repr(exc)) from exc
        except OSError as exc:
            raise storage_error_from_oserror(exc, "write the backup file") from exc
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        log.info("Database backed up to %s", dest)
        return dest

    @staticmethod
    def validate_backup_file(path) -> None:
        path = Path(path)
        if not path.is_file():
            raise DatabaseError("The selected backup file was not found.")
        try:
            conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
            try:
                if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                    raise DatabaseError("The selected backup file is damaged.")
                cols = {r[1] for r in conn.execute("PRAGMA table_info(videos)")}
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise DatabaseError("The selected file is not a valid database backup.", detail=repr(exc)) from exc
        if not set(COLUMNS) <= cols:
            raise DatabaseError("The selected file is not a backup of this application's database.")

    def restore_from(self, src) -> Path:
        """Replace the live database with a backup. Returns the safety copy of the old database."""
        src = Path(src)
        self.validate_backup_file(src)
        safety = self.path.with_name(f"{self.path.stem}.before-restore-{datetime.now():%Y%m%d_%H%M%S}{self.path.suffix}")
        if self.path.exists():
            self.backup_to(safety)
        tmp = self.path.with_name(self.path.name + ".restore")
        try:
            data = src.read_bytes()
            tmp.write_bytes(data)
            os.replace(tmp, self.path)
        except OSError as exc:
            raise storage_error_from_oserror(exc, "restore the database") from exc
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        self.initialize()
        log.warning("Database restored from %s (previous copy: %s)", src, safety)
        return safety
